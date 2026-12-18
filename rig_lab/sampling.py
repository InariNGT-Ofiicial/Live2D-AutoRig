"""Measure per-part sampling density and optionally map raw returns to output tiles."""
import json
from math import ceil, floor
from pathlib import Path

from PIL import Image


def pair(size):
    if len(size) != 2 or any(type(n) is not int or n < 1 for n in size):
        raise ValueError("Expected a positive integer width and height")
    return tuple(size)


def measure(available, wanted):
    ratio = min(a / b for a, b in zip(available, wanted))
    return {"available": list(available), "target": list(wanted),
            "ratio": ratio, "upscaled": ratio < 1 - 1e-9}


def plan(job, raw, source, target, features):
    x, y, right, bottom = job["rect"]
    dx, dy = job["offset"]
    cw, ch = pair(job["size"])
    if (not all(type(n) is int for n in (x, y, right, bottom, dx, dy))
            or not (0 <= x < right <= source[0] and 0 <= y < bottom <= source[1])
            or min(dx, dy) < 0 or dx + right - x > cw or dy + bottom - y > ch):
        raise ValueError(f"{job['name']}: check rect, offset and padded size")
    # Round shared boundaries once. Unpad in raw coordinates, preserving fractional edges.
    rect = [round(v * out / src) for v, out, src in zip(job["rect"], target * 2, source * 2)]
    wanted = pair((rect[2] - rect[0], rect[3] - rect[1]))
    box = [dx * raw[0] / cw, dy * raw[1] / ch,
           (dx + right - x) * raw[0] / cw, (dy + bottom - y) * raw[1] / ch]
    available = [box[2] - box[0], box[3] - box[1]]
    result = {"rect": rect, "raw_box": box, "raw_size": list(raw), **measure(available, wanted)}
    measured = {}
    for name, spans in features.items():
        w, h = pair(spans["source"])
        if w > right - x or h > bottom - y:
            raise ValueError(f"{name}: feature exceeds source crop")
        goal = [w * target[0] / source[0], h * target[1] / source[1]]
        if "raw" not in spans:
            measured[name] = {"target": goal, "ratio": None, "upscaled": None}
            continue
        span = pair(spans["raw"])
        if any(n > a + 1e-6 for n, a in zip(span, available)):
            raise ValueError(f"{name}: feature exceeds unpadded return")
        measured[name] = measure(span, goal)
    result["features"] = measured
    return result


def unpad(image, box, target):
    # Lanczos reads beyond the resize box. Exclude whole padding pixels first,
    # then keep the fractional boundaries for the single resampling step.
    left, top, right, bottom = box
    x, y = floor(left), floor(top)
    tile = image.crop((x, y, ceil(right), ceil(bottom)))
    if tile.mode != "RGBA":
        tile = tile.convert("RGBA")
    local = (left - x, top - y, right - x, bottom - y)
    if local == (0, 0, *target):
        return tile
    return tile.resize(tuple(target), Image.Resampling.LANCZOS, box=local)


def sampling(config, folder, tiles=None):
    folder = Path(folder)
    jobs = config["jobs"]
    if isinstance(jobs, str):
        jobs = json.loads((folder / jobs).read_text("utf-8-sig"))
    source = pair(config["source_size"])
    edges = config["long_edges"]
    if (not edges or any(type(n) is not int or n < 1 for n in edges)
            or len(set(edges)) != len(edges)):
        raise ValueError("Expected distinct positive integer long edges")
    features = config.get("features", {})
    names = {job["name"] for job in jobs}
    if not jobs or len(names) != len(jobs) or set(features) - names:
        raise ValueError("Check job names and feature references")
    if tiles and "parts" not in config:
        raise ValueError("--tiles requires a parts directory with original RGBA returns")
    reports = []
    for edge in edges:
        size = pair([round(n * edge / max(source)) for n in source])
        layers = {}
        for i, job in enumerate(jobs, 1):
            name = job["name"]
            if "parts" in config:
                path = folder / config["parts"] / job["output"]
                with Image.open(path) as im:
                    if "A" not in im.getbands():
                        raise ValueError(f"{name}: expected an alpha channel")
                    raw = im.size
            else:
                raw = pair(job["raw_size"])
            row = plan(job, raw, source, size, features.get(name, {}))
            if tiles:
                filename = f"tiles/{edge}/{i:04d}.png"
                output = Path(tiles) / filename
                output.parent.mkdir(parents=True, exist_ok=True)
                with Image.open(path) as im:
                    tile = unpad(im, row["raw_box"], row["target"])
                    if not tile.getchannel("A").getbbox():
                        raise ValueError(f"{name}: empty tile after unpadding")
                    with output.open("xb") as stream:
                        tile.save(stream, format="PNG")
                row["tile"] = filename
            layers[name] = row
        reports.append({"size": list(size), "layers": layers,
                        "needs_enlargement": [n for n, v in layers.items() if v["upscaled"]]})
    return {"source_size": list(source), "canvases": reports}
