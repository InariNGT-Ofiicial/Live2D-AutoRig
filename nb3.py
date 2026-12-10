"""Prepare or run the 11 Nano Banana 3 requests for the RGBA assembly preset."""

import base64
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from PIL import Image, ImageOps

from assemble_rgba import EYE_RECT, MOUTH_RECT, S, main as assemble

MODEL = "Nano-Banana-3"
# The numbering follows the existing file contract of assemble_rgba.py.
JOBS = [
    ("01_back_hair", "full", "Back hair only. Complete the hair behind the head, neck and shoulders as one continuous curtain."),
    ("02_topwear_body", "full", "Upper outfit and sleeves only. Restore fabric under the hair. Exclude skin, hair and separate neck accessories."),
    ("03_neck_shoulders", "full", "Neck and visible shoulders only. Extend the neck behind the chin and fill gaps under hair. Exclude face, clothing and jewelry."),
    ("05_face_clean", "full", "Blank face base only. Retain the jaw, temples, shading and blush. Complete the forehead under hair. Remove eyes, brows, nose, mouth, ears and hair."),
    ("06_front_hair", "full", "Front hair only, including crown, fringe and cheek locks. Restore strands under accessories. Exclude ears, hair ornaments and back hair."),
    ("07_ears_pins_tie", "full", "Only existing ears, hairpins with hanging ribbons and the separate neck tie or pendant. Keep each at its own position. Exclude hair, clothing and skin."),
    ("08_eyewhite_v2", "eyes", "Both white sclera shapes only. Fill the areas under irises and eyelids to form two solid white masks. Exclude lashes and outlines."),
    ("09_irides", "eyes", "Both irises only, including pupils and highlights. Complete their oval shapes behind eyelids. Exclude whites and lashes."),
    ("10_eyelashes", "eyes", "Only the upper and lower lash lines and eye corners of both eyes. Keep upper and lower contours separate."),
    ("11_eyebrows", "eyes", "Both eyebrows only. Complete any areas hidden by the fringe."),
    ("12_mouth_open", "mouth", "An open A-vowel mouth only, centered on the original mouth. Include lip outline, upper teeth and tongue. Remove all surrounding skin."),
]


def plan(image: Path, work: Path):
    with Image.open(image) as original:
        portrait = ImageOps.exif_transpose(original).convert("RGBA")
    if portrait.width != portrait.height:
        raise ValueError("Use a square, aligned bust portrait for the 1280 x 1280 preset")
    portrait = portrait.resize((S, S), Image.Resampling.LANCZOS)
    portrait.info.clear()
    jobs = []
    for name, view, detail in JOBS:
        aspect = "1:1" if view == "full" else "3:2"
        prompt = (
            f"Extract one Live2D layer from this {aspect} reference. {detail} "
            "Preserve the exact framing, position, scale, colors and line style. "
            "Return one PNG with real transparent alpha outside the requested part, "
            "no checkerboard, labels, border or background. Do not recenter or zoom."
        )
        jobs.append({"input": f"{view}.png", "output": f"nb3_{name}.png", "prompt": prompt})

    spec = {
        "model": MODEL,
        "rgba_sha256": hashlib.sha256(portrait.tobytes()).hexdigest(),
        "canvas": S,
        "eyes": list(EYE_RECT),
        "mouth": list(MOUTH_RECT),
        "jobs": jobs,
    }
    manifest = work / "plan.json"
    if manifest.is_file():
        if json.loads(manifest.read_text("utf-8")) != spec:
            raise ValueError("Portrait or request plan changed. Choose a fresh --out directory.")
    else:
        if work.exists() and any(work.iterdir()):
            raise ValueError("Unrecognized parts directory. Choose a fresh --out directory.")
        work.mkdir(parents=True, exist_ok=True)
        manifest.write_text(json.dumps(spec, indent=2), encoding="utf-8")
    (work / "parts").mkdir(exist_ok=True)
    portrait.save(work / "full.png")
    portrait.crop(EYE_RECT).save(work / "eyes.png")
    portrait.crop(MOUTH_RECT).save(work / "mouth.png")
    print(f"Prepared {len(jobs)} requests in {manifest}", flush=True)
    return jobs


def validate(data, job):
    with Image.open(BytesIO(data)) as part:
        if part.format != "PNG" or "A" not in part.getbands():
            raise ValueError("Expected a transparent PNG with an alpha channel")
        ratio = 1.0 if job["input"] == "full.png" else 1.5
        if abs(part.width / part.height - ratio) > 0.02:
            raise ValueError(f"Expected aspect ratio {ratio:g}, got {part.size}")
        low, high = part.getchannel("A").getextrema()
        if low > 16 or high < 64:
            raise ValueError("Expected both visible foreground and transparent background")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def request_layer(endpoint, key, job, source):
    image = base64.b64encode(source.read_bytes()).decode("ascii")
    content = [
        {"type": "text", "text": job["prompt"]},
        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{image}"}},
    ]
    body = {"model": MODEL, "messages": [{"role": "user", "content": content}]}
    req = Request(endpoint, data=json.dumps(body).encode(), headers={
        "Content-Type": "application/json", "Authorization": f"Bearer {key}",
    })
    try:
        with build_opener(NoRedirect).open(req, timeout=180) as response:
            message = json.load(response)["choices"][0]["message"]
    except HTTPError as exc:
        raise RuntimeError(f"NB3 HTTP {exc.code}. Check endpoint, access and quota.") from None
    except (URLError, TimeoutError, OSError, ValueError, KeyError, IndexError, TypeError):
        raise RuntimeError("NB3 request failed or returned an invalid response. Check the service before retrying.") from None
    # Accept inline images in Markdown, multimodal content parts and message.images.
    if not isinstance(message, dict):
        raise ValueError("Missing NB3 message")
    fields = [message.get("content"), message.get("images")]
    urls = re.findall(r"data:image/png;base64,([a-zA-Z0-9+/=]+)", json.dumps(fields), re.I)
    if len(set(urls)) != 1:
        raise ValueError("Expected one inline PNG data URL. Remote image links are not fetched.")
    return base64.b64decode(urls[0], validate=True)


def fill_parts(work, jobs, online):
    missing = []
    for job in jobs:
        dest = work / "parts" / job["output"]
        if dest.is_file():
            try:
                validate(dest.read_bytes(), job)
            except (OSError, ValueError) as exc:
                raise ValueError(f"Invalid cached part {dest}: {exc}. Move it out before retrying.") from None
        else:
            missing.append(job)
    if not missing:
        return
    if not online:
        raise ValueError(f"{len(missing)} missing parts in {work / 'parts'}. Supply them or enable --nb3.")
    base = os.environ.get("NB3_BASE_URL", "").strip().rstrip("/")
    key = os.environ.get("NB3_API_KEY", "").strip()
    if not base or not key:
        raise ValueError("--nb3 requires NB3_BASE_URL (including /v1) and NB3_API_KEY")
    url = urlsplit(base)
    local = url.hostname in {"127.0.0.1", "::1", "localhost"} and url.scheme == "http"
    if not url.hostname or (url.scheme != "https" and not local) or url.username is not None or url.query or url.fragment:
        raise ValueError("Use an HTTPS base URL without credentials, query or fragment. HTTP is for localhost only.")
    for i, job in enumerate(missing, 1):
        dest = work / "parts" / job["output"]
        print(f"NB3 {i}/{len(missing)}: {dest.name}", flush=True)
        try:
            data = request_layer(base + "/chat/completions", key, job, work / job["input"])
            validate(data, job)
        except (OSError, RuntimeError, ValueError) as exc:
            raise ValueError(f"{dest.name}: {str(exc).rstrip('.')}. Completed parts are saved. No automatic retry.") from None
        with dest.open("xb") as file:
            file.write(data)


def prepare_psd(image, out, online, plan_only):
    work = out / "nb3"
    if out.exists() and any(p != work for p in out.iterdir()):
        raise ValueError("Use a fresh --out or a directory containing only a matching nb3/ plan")
    jobs = plan(image, work)
    if plan_only:
        return None
    fill_parts(work, jobs, online)
    layers = out / "layers"
    assemble(["--ref", str(work / "full.png"), "--layers", str(work / "parts"), "--out", str(layers)])
    return layers / "portrait.psd"
