"""Convert a vision plan into aligned NB3 crops and a variable-depth PSD."""

import json
import math

from PIL import Image
from psd_tools import PSDImage
from psd_tools.api.layers import PixelLayer
from psd_tools.constants import Compression

from layer_fit import LayerFit
from qa import SWAP_ONLY_LAYERS


def make_jobs(spec, work):
    with Image.open(work / "portrait.png") as source:
        width, height = source.size
        jobs = []
        for idx, layer in enumerate(spec["layers"], 1):
            name = layer["name"]
            x0, y0, x1, y1 = [round(n * side / 1000) for n, side in zip(layer["box"], (width, height) * 2)]
            w, h = x1 - x0, y1 - y0
            if min(w, h) < 2:
                raise ValueError(f"{name}: empty or subpixel crop after rounding")
            # Pad to a supported ratio, without stretching a single source pixel.
            a, b = min(((1, 1), (3, 2), (2, 3)), key=lambda p: abs(math.log(w * p[1] / (h * p[0]))))
            unit = max(math.ceil(w / a), math.ceil(h / b))
            cw, ch = unit * a, unit * b
            dx, dy = (cw - w) // 2, (ch - h) // 2
            stem = f"{idx:03d}_{name.replace(' ', '_')}"
            backdrop = spec.get("route") == "illustration" and name == "background"
            result = "RGBA PNG with the complete background" if backdrop else "transparent RGBA PNG"
            avoid = "" if backdrop else "new background, "
            jobs.append({
                "name": name, "input": f"crops/{stem}.png", "output": f"{stem}.png",
                "rect": [x0, y0, x1, y1], "offset": [dx, dy], "size": [cw, ch],
                "prompt": (
                    f"Live2D layer '{name}' on this {a}:{b} crop. {layer['prompt']} "
                    f"Return exactly one {result}. Preserve the original pixel positions, "
                    f"scale, style and blank margins. No labels, {avoid}zoom or recentering."
                ),
            })
            if backdrop:
                jobs[-1]["background"] = True
        record = work / "requests.json"
        if record.exists() and json.loads(record.read_text("utf-8")) != jobs:
            raise ValueError("Layer requests changed. Use a fresh --out to avoid mixing results.")
        (work / "parts").mkdir(exist_ok=True)
        (work / "crops").mkdir(exist_ok=True)
        for job in jobs:
            canvas = Image.new("RGBA", job["size"])
            canvas.paste(source.crop(job["rect"]), tuple(job["offset"]))
            canvas.save(work / job["input"])
        record.write_text(json.dumps(jobs, indent=2, ensure_ascii=False), encoding="utf-8")
    return jobs


def assemble(spec, work, jobs, folder):
    with Image.open(work / "portrait.png") as source:
        size = source.size
        fit = LayerFit(source)
    doc = PSDImage.new("RGBA", size)
    rest = Image.new("RGBA", size)
    parts, rig = {}, {}
    names = {j["name"] for j in jobs}
    placed = []
    for item, job in zip(reversed(spec["layers"]), reversed(jobs), strict=True):
        name = job["name"]
        x0, y0, x1, y1 = job["rect"]
        dx, dy = job["offset"]
        with Image.open(work / "parts" / job["output"]) as image:
            padded = image.convert("RGBA").resize(job["size"], Image.Resampling.LANCZOS)
        piece = padded.crop((dx, dy, dx + x1 - x0, dy + y1 - y0))
        bounds = piece.getchannel("A").point(lambda a: 255 if a > 7 else 0).getbbox()
        if not bounds:
            raise ValueError(f"{name}: no visible pixels inside the planned crop")
        left, top = x0 + bounds[0], y0 + bounds[1]
        visible = name not in SWAP_ONLY_LAYERS and not (name == "mouth" and "lip_closed" in names)
        tile, left, top = fit.place(name, item.get("finish", "keep"), piece.crop(bounds),
                                    job["rect"], left, top, visible)
        placed.append((item, tile, left, top, visible))
    for idx, (item, tile, left, top, visible) in enumerate(reversed(placed)):
        name = item["name"]
        # frompil inserts the layer. In psd-tools 1.14.2 it also copies the
        # RGBA transparency channel into a mask, which would square the alpha.
        layer = PixelLayer.frompil(tile, doc, name, left=left, top=top, compression=Compression.RLE)
        if layer.has_mask():
            layer.remove_mask()
        if visible:
            rest.alpha_composite(tile, (left, top))
        parts[name] = {"tag": name, "xyxy": [left, top, left + tile.width, top + tile.height],
                       "depth_median": round(1 - (idx + 1) / (len(jobs) + 1), 6)}
        rig[name] = {k: item[k] for k in ("parent", "mesh", "physics", "pivot", "tip",
                                         "max_deg", "cylindrical_turn") if k in item}
    folder.mkdir()
    path = folder / "portrait.psd"
    doc.save(path)
    rest.save(folder / "rest.png")
    (folder / "layer_fit.json").write_text(json.dumps(fit.report, indent=2), encoding="utf-8")
    meta = {"frame_size": list(size), "parts": parts, "rig_plan": rig}
    if spec.get("route"):
        meta["route"] = spec["route"]
    if spec.get("route") == "illustration":
        meta["motion"] = {p["name"]: p["motion"] for p in spec["layers"] if "motion" in p}
    path.with_suffix(".psd.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    print(f"Assembled {len(parts)} planned layers on a {size[0]} x {size[1]} canvas.")
    return path
