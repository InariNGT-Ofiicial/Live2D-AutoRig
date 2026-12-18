"""Contact sheets and alpha coverage for neutral rough layers."""
import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageOps

from qa import SWAP_ONLY_LAYERS


def pixels(box, size):
    return tuple(round(v * side / 1000) for v, side in zip(box, size * 2))


def detail_box(raw, job, focus):
    """Return a box on the PADDED crop. Morphology only selects a zoom, never edits pixels."""
    if focus:
        x, y, r, b = job["rect"]
        dx, dy = job["offset"]
        l, t, u, v = focus
        if min(r, u) > max(l, x) and min(b, v) > max(t, y):
            local = [max(l, x)-x+dx, max(t, y)-y+dy, min(r, u)-x+dx, min(b, v)-y+dy]
            return [round(val*1000/n) for val, n in zip(local, job["size"] * 2)]
    mask = (np.asarray(raw.getchannel("A")) > 32).astype(np.uint8)
    opened = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
    edges, _ = cv2.findContours(mask-opened, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not edges:
        return [0, 0, 1000, 1000]
    x, y, w, h = cv2.boundingRect(max(edges, key=lambda c: cv2.arcLength(c, True)))
    radius = max(48, min(240, max(w, h)))
    mid = [x+w/2, y+h/2]
    return [max(0, min(1000, round(1000*(p+d)/side)))
            for p, d, side in zip(mid * 2, [-radius]*2+[radius]*2, raw.size * 2)]


def composite(work, jobs):
    with Image.open(work / "portrait.png") as source:
        rest = Image.new("RGBA", source.size)
    names = {j["name"] for j in jobs}
    for job in jobs:
        if job["name"] in SWAP_ONLY_LAYERS or (job["name"] == "mouth" and "lip_closed" in names):
            continue
        x, y, r, b = job["rect"]
        dx, dy = job["offset"]
        with Image.open(work / "parts" / job["output"]) as im:
            crop = im.convert("RGBA").resize(job["size"], Image.Resampling.LANCZOS)
        rest.alpha_composite(crop.crop((dx, dy, dx+r-x, dy+b-y)), (x, y))
    return rest


def board(work, job, rest, folder, focus, box=None, filename=None):
    name = job["name"]
    with Image.open(work / "parts" / job["output"]) as im:
        raw = im.convert("RGBA")
    with Image.open(work / job["input"]) as im:
        source = im.convert("RGBA")
    box = box or detail_box(raw, job, focus)
    x, y, r, b = job["rect"]
    placed = Image.new("RGBA", source.size)
    placed.paste(rest.crop((x, y, r, b)), tuple(job["offset"]))
    sheet = Image.new("RGB", (1200, 848), "#edf1f7")
    draw = ImageDraw.Draw(sheet)
    for i, (im, label) in enumerate(zip(
            [source, raw, raw, source, raw, placed],
            ["Source", "Isolated / dark", "Isolated / light", "Source detail", "Layer detail", "Rest detail"])):
        if i >= 3:
            l, t, u, v = pixels(box, im.size)
            im = im.crop((l, t, max(l+1, u), max(t+1, v)))
        thumb = ImageOps.contain(im, (398, 398), Image.Resampling.LANCZOS)
        color = {2: "#fcfaf6", 5: "#56d9b2"}.get(i, "#223044")
        bg = Image.new("RGBA", (400, 400), color)
        bg.alpha_composite(thumb, ((400-thumb.width)//2, (400-thumb.height)//2))
        left, top = i%3*400, i//3*424
        sheet.paste(bg, (left, top+24))
        draw.text((left+7, top+5), f"{label} / {name}", fill="#183252")
    folder.mkdir(exist_ok=True)
    sheet.save(folder / (filename or job["output"]))
    return box


def coverage(source, rest, focus=None):
    """Report discrepancies in canvas pixels. A planned reveal or offset may be intentional."""
    left, top, right, bottom = focus or (0, 0, *source.size)
    if right <= left or bottom <= top:
        raise ValueError("Focus is smaller than one source pixel")
    bounds = (left, top, right, bottom)
    if focus:
        source, rest = source.crop(bounds), rest.crop(bounds)
    before = np.asarray(source.getchannel("A"))
    after = np.asarray(rest.getchannel("A"))

    def regions(mask):
        _, labels, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
        del labels
        stats = stats[1:]
        largest = stats[np.argsort(-stats[:, 4])[:16]]
        items = [{"box_px": [left+x, top+y, left+x+w, top+y+h], "pixels": n}
                 for x, y, w, h, n in largest.tolist()]
        return {"pixels": int(mask.sum()), "regions": items}

    # Ink on opaque clothing may change colour with no change in alpha.
    contrast = np.zeros_like(before)
    for key in "RGB":
        diff = cv2.absdiff(np.asarray(source.getchannel(key)), np.asarray(rest.getchannel(key)))
        np.maximum(contrast, diff, out=contrast)
    return {"bounds_px": bounds, "missing": regions((before >= 240) & (after <= 15)),
            "extra": regions((before <= 15) & (after >= 28)),
            "contrast": regions((before >= 240) & (after >= 240) & (contrast >= 64))}


def layer_hints(report, job):
    """Map overlapping canvas findings to the same padded coordinates the reviewer sees."""
    x, y, r, b = job["rect"]
    dx, dy = job["offset"]
    hints = {}
    for kind in ("missing", "extra", "contrast"):
        boxes = []
        for entry in report[kind]["regions"]:
            l, t, u, v = entry["box_px"]
            if l < r and u > x and t < b and v > y:
                rect = [max(l, x)-x+dx, max(t, y)-y+dy, min(u, r)-x+dx, min(v, b)-y+dy]
                boxes.append([round(z*1000/n, 2) for z, n in zip(rect, job["size"] * 2)])
        hints[kind] = boxes[:3]
    return hints
