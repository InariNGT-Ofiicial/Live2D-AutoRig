"""Explicit network clients for the visual planner and Nano Banana 3."""

import base64
from io import BytesIO
import json
import os
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from PIL import Image

import planner
from planned_layers import assemble, make_jobs

MODEL = "Nano-Banana-3"


def validate(data, job):
    with Image.open(BytesIO(data)) as part:
        if part.format != "PNG" or "A" not in part.getbands():
            raise ValueError("Expected a transparent PNG with an alpha channel")
        w, h = job["size"]
        if abs(part.width * h / (part.height * w) - 1) > 0.02:
            raise ValueError(f"Expected aspect ratio {w}:{h}, got {part.size}")
        low, high = part.getchannel("A").getextrema()
        if (low > 16 and not job.get("background")) or high < 64:
            raise ValueError("Expected both visible foreground and transparent background")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def connection(prefix):
    base = os.environ.get(f"{prefix}_BASE_URL", "").strip().rstrip("/")
    key = os.environ.get(f"{prefix}_API_KEY", "").strip()
    if not base or not key:
        raise ValueError(f"Set {prefix}_BASE_URL (including /v1) and {prefix}_API_KEY")
    url = urlsplit(base)
    local = url.hostname in {"127.0.0.1", "::1", "localhost"} and url.scheme == "http"
    if not url.hostname or (url.scheme != "https" and not local) or url.username is not None or url.query or url.fragment:
        raise ValueError("Use HTTPS without inline credentials, query or fragment. HTTP is for localhost only.")
    return base + "/chat/completions", key


def chat(prefix, model, prompt, source):
    endpoint, key = connection(prefix)
    image = base64.b64encode(source.read_bytes()).decode("ascii")
    content = [
        {"type": "text", "text": prompt},
        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{image}"}},
    ]
    body = {"model": model, "messages": [{"role": "user", "content": content}]}
    req = Request(endpoint, data=json.dumps(body).encode(), headers={
        "Content-Type": "application/json", "Authorization": f"Bearer {key}",
    })
    try:
        with build_opener(NoRedirect).open(req, timeout=180) as response:
            message = json.load(response)["choices"][0]["message"]
    except HTTPError as exc:
        raise RuntimeError(f"{prefix} HTTP {exc.code}. Check endpoint, access and quota.") from None
    except (URLError, TimeoutError, OSError, ValueError, KeyError, IndexError, TypeError):
        raise RuntimeError(f"{prefix} request failed or returned invalid data. Check the service before retrying.") from None
    if not isinstance(message, dict):
        raise ValueError(f"Missing {prefix} response message")
    return message


def ask_planner(instructions, source):
    model = os.environ.get("PLANNER_MODEL", "").strip()
    if not model:
        raise ValueError("Set PLANNER_MODEL to the vision-enabled LLM you want to use")
    message = chat("PLANNER", model, instructions, source)
    text = message.get("content")
    if isinstance(text, list):
        text = "".join(p.get("text", "") for p in text if isinstance(p, dict))
    if not isinstance(text, str):
        raise ValueError("Planner must return JSON text")
    text = re.sub(r"^```(?:json)?\s*", "", text.strip(), flags=re.I)
    return json.loads(text.removesuffix("```"))


def request_layer(job, source):
    message = chat("NB3", MODEL, job["prompt"], source)
    fields = [message.get("content"), message.get("images")]
    urls = re.findall(r"data:image/png;base64,([a-zA-Z0-9+/=]+)", json.dumps(fields), re.I)
    if len(set(urls)) != 1:
        raise ValueError("Expected one inline PNG data URL. Remote image links are not fetched.")
    return base64.b64decode(urls[0], validate=True)


def fill_parts(work, jobs, online, budget):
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
    if len(missing) > budget:
        raise ValueError(f"{len(missing)} pending requests exceed --max-requests {budget}. No NB3 calls made.")
    for i, job in enumerate(missing, 1):
        dest = work / "parts" / job["output"]
        print(f"NB3 {i}/{len(missing)}: {dest.name}", flush=True)
        try:
            data = request_layer(job, work / job["input"])
            validate(data, job)
        except (OSError, RuntimeError, ValueError) as exc:
            raise ValueError(f"{dest.name}: {str(exc).rstrip('.')}. Completed parts saved. No automatic retry.") from None
        with dest.open("xb") as file:
            file.write(data)


def reuse_parts(previous, work, jobs):
    """Reuse exact generation requests across revisions, even if the layer order changed."""
    def read(folder, name):
        return json.loads((folder / name).read_text("utf-8-sig"))

    old, new = read(previous, "source.json"), read(work, "source.json")
    if old.get("route", "character") != new.get("route", "character"):
        raise ValueError("Cannot reuse parts across routes")
    if any(old.get(key) != new[key] for key in ("size", "rgba_sha256")):
        raise ValueError("Cannot reuse parts from a different portrait")
    saved = read(previous, "requests.json")
    if not isinstance(saved, list) or not all(isinstance(job, dict) for job in saved):
        raise ValueError("Invalid prior requests.json")
    by_name = {item["name"]: (i, item) for i, item in enumerate(saved, 1) if isinstance(item.get("name"), str)}
    count = 0
    for job in jobs:
        name = job["name"]
        dest = work / "parts" / job["output"]
        if name not in by_name or dest.exists():
            continue
        index, prior = by_name[name]
        # Rebuild filenames from the new validated name, never follow paths from a saved plan.
        filename = f"{index:03d}_{name.replace(' ', '_')}.png"
        path = previous / "parts" / filename
        if prior != dict(job, input=f"crops/{filename}", output=filename) or not path.is_file():
            continue
        data = path.read_bytes()
        validate(data, job)
        with dest.open("xb") as file:
            file.write(data)
        count += 1
    print(f"Reused {count} unchanged parts from the previous plan.")


def prepare_psd(args):
    work = args.out / "nb3"
    if args.out.exists() and any(p != work for p in args.out.iterdir()):
        raise ValueError("Use a fresh --out or a directory containing only a matching nb3/ plan")
    spec = planner.prepare(args.image, work, args.intent, args.plan, ask_planner if args.llm else None,
                           args.route)
    if spec is None:
        print(f"Give {work / 'instructions.txt'} and portrait.png to your vision LLM, then use --plan FILE.")
        if args.stop_after == "plan":
            return None
        raise ValueError("No visual plan. Specify --llm or --plan FILE.")
    jobs = make_jobs(spec, work)
    if args.reuse_parts:
        reuse_parts(args.reuse_parts, work, jobs)
    print(f"Planned {len(jobs)} layers. Inspect {work / 'plan.json'} and requests.json before rendering.")
    if args.stop_after == "plan":
        return None
    if args.supervise and args.nb3 and not (work / "review/decisions.json").exists() and len(jobs) > args.max_reviews:
        raise ValueError(f"{len(jobs)} reviews exceed --max-reviews {args.max_reviews}. No NB3 calls made.")
    fill_parts(work, jobs, args.nb3, args.max_requests)
    if args.route:
        from supervision import review_parts
        spec, jobs = review_parts(args, work, spec, jobs, ask_planner, request_layer, validate)
        if args.stop_after == "review":
            return None
    return assemble(spec, work, jobs, args.out / "layers")
