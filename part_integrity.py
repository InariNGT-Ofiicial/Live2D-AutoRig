"""Check isolated material in original canvas coordinates, including occluded continuations."""
from hashlib import sha256
import json

import cv2
import numpy as np
from PIL import Image

EDGES = ("left", "top", "right", "bottom")
PROMPT = """
For every semantic part, plan its physical extent before isolation. Trace the
attachment, material behind any occluder, and genuine terminal. Use full canvas
0..1000 coordinates, never fractions of the returned layer's own bounds.
Include an integrity object with anchors mapping descriptive names to [x,y]
on required paint, connected (true only for a single continuous piece), and
allow_edges (left/top/right/bottom only for intended crop seams or frame exits).
Use interior samples on both ends and across hidden overlaps. Separate patches
and disjoint islands can use connected=false. State intentional junctions or
uncertainty in reason. Omit unsupported anchors instead of inventing geometry.
"""


def validate(rule, name, box=(0, 0, 1000, 1000)):
    if not isinstance(rule, dict) or set(rule) - {"anchors", "connected", "allow_edges", "tolerance"}:
        raise ValueError(f"{name}: invalid integrity fields")
    points = rule.get("anchors", {})
    if not isinstance(points, dict):
        raise ValueError(f"{name}: integrity anchors must be named [x,y] points")
    for label, point in points.items():
        if (not isinstance(label, str) or not label.strip() or not isinstance(point, list)
                or len(point) != 2 or not all(type(p) in (float, int) and lo <= p <= hi
                                              for p, lo, hi in zip(point, box[:2], box[2:]))):
            raise ValueError(f"{name}: integrity anchor {label!r} must lie within the planned canvas box")
    distinct = len({tuple(p) for p in points.values()})
    if type(rule.get("connected", False)) is not bool or (rule.get("connected") and distinct < 2):
        raise ValueError(f"{name}: connected requires at least two distinct integrity anchors")
    tol = rule.get("tolerance", 2)
    if type(tol) not in (int, float) or not 0 <= tol <= 25:
        raise ValueError(f"{name}: integrity tolerance must be in [0,25] canvas units")
    edges = rule.get("allow_edges", [])
    if not isinstance(edges, list) or any(e not in EDGES for e in edges):
        raise ValueError(f"{name}: invalid allow_edges")


def raw_window(job, size):
    """A padded model output can be a different resolution to the requested crop."""
    x, y, r, b = job["rect"]
    dx, dy = job["offset"]
    return tuple(round(v * n / a) for v, n, a in zip(
        (dx, dy, dx + r - x, dy + b - y), size * 2, tuple(job["size"]) * 2))


def _padding(raw, window):
    """Find paint crossing the unpadding cut. Ignore detached dirt and one-pixel fringes."""
    x, y, r, b = window
    bands = (raw[y:b, :x+1][:, ::-1], raw[:y+1, x:r][::-1].T,
             raw[y:b, r-1:], raw[b-1:, x:r].T)
    return {edge: int(n) for edge, a in zip(EDGES, bands) if a.shape[1] >= 4
            and (n := np.count_nonzero(np.all(a[:, :4] > 24, axis=1)))}


def _flat_edges(mask, box):
    x, y, w, h = box
    if min(w, h) < 4:
        return []
    piece = mask[y:y+h, x:x+w]
    edges = []
    for edge, row in zip(EDGES, (piece[:, 0], piece[0], piece[:, -1], piece[-1])):
        delta = np.diff(row.astype(np.int16), prepend=0, append=0)
        lengths = np.flatnonzero(delta < 0) - np.flatnonzero(delta > 0)
        if lengths.size and lengths.max() >= max(4, .45 * len(row)):
            edges.append(edge)
    return edges


def inspect(name, alpha, canvas, rect, rule=None, *, window=None, expected=None):
    """Inspect one independent alpha plane. rect is its unpadded placement, never a guessed bbox."""
    rule = {} if rule is None else rule
    validate(rule, name)
    errors, hints = [], []
    allowed = set(rule.get("allow_edges", []))
    cross = {}
    if window is not None:
        x, y, r, b = window
        cross = _padding(alpha, window)
        alpha = alpha[y:b, x:r]
        frame = {edge for edge, v, limit in zip(EDGES, rect, (0, 0, *canvas)) if v == limit}
        if cross.keys() - allowed - frame:
            errors.append("unpadding_cuts_paint")
    mask = (alpha > 24).astype(np.uint8)
    box = cv2.boundingRect(mask) if mask.size else (0, 0, 0, 0)
    l, t, right, bottom = rect
    x, y, w, h = box
    points = rule.get("anchors", {})
    row = dict(name=name, errors=errors, review=hints, anchors={}, crossing=cross,
               rect=list(rect), allowed_edges=sorted(allowed),
               points={k: [round(a*canvas[0]/1000, 3), round(b*canvas[1]/1000, 3)]
                       for k, (a, b) in points.items()})
    if not w or not h:
        errors.append("no_material")
        row.update(status="failed", pixels=0)
        return row
    sx, sy = (right-l)/mask.shape[1], (bottom-t)/mask.shape[0]
    bounds = [l+x*sx, t+y*sy, l+(x+w)*sx, t+(y+h)*sy]
    support = dict(box=[round(n, 3) for n in bounds],
                   sha256=sha256(np.packbits(mask[y:y+h, x:x+w])).hexdigest())
    row.update(support=support, pixels=int(mask.sum()))
    if expected is not None and support != expected:
        errors.append("assembled_support_changed")
    outside = {e for e, a, b in zip(EDGES, bounds, (0, 0, *canvas))
               if (a < b if e in ("top", "left") else a > b)}
    if outside - allowed:
        errors.append("outside_canvas")
    edge = [e for e, v, limit in zip(EDGES, bounds, (0, 0, *canvas)) if abs(v-limit) < .5]
    row["canvas_edges"] = edge
    if set(edge) - allowed:
        hints.append("frame_contact")
    if window is not None:
        cut = [e for e, a, b in zip(EDGES, bounds, rect) if abs(a-b) < .5 and e not in edge]
        row["crop_edges"] = cut
        if set(cut) - allowed:
            hints.append("internal_crop_contact")
    flat = _flat_edges(mask, box)
    row["flat_edges"] = flat
    if set(flat) - allowed:
        hints.append("flat_end")
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    areas = stats[1:, cv2.CC_STAT_AREA]
    major = int(np.count_nonzero(areas >= max(4, .012 * row["pixels"])))
    row.update(components=count-1, substantial_components=major)
    row["debris"] = int(np.count_nonzero(areas < 25)) if row["pixels"] > 500 else 0
    if major > 1 and rule.get("connected") is not False:
        hints.append("separate_islands")
    tol = rule.get("tolerance", 2)
    windows = {}
    for label, (u, v) in points.items():
        # Inclusive tolerance in full-image units, anchored independently of the returned ink.
        # The inclusive value 1000 designates the final canvas pixel. An anchor
        # outside an inset tile must still miss, even if that tile has a flat end.
        cx, cy = (u*canvas[0]/1000-l)/sx, (v*canvas[1]/1000-t)/sy
        if u == 1000 and right == canvas[0]:
            cx = mask.shape[1]-1
        if v == 1000 and bottom == canvas[1]:
            cy = mask.shape[0]-1
        rx, ry = tol*canvas[0]/(1000*sx), tol*canvas[1]/(1000*sy)
        x0, y0 = max(0, int(np.floor(cx-rx))), max(0, int(np.floor(cy-ry)))
        x1, y1 = int(np.floor(cx+rx))+1, int(np.floor(cy+ry))+1
        windows[label] = np.s_[y0:max(y0,y1), x0:max(x0,x1)]

    def islands(components):
        return {k: set(np.unique(components[w])) - {0} for k, w in windows.items()}

    strong = islands(labels)
    del labels
    row["anchors"] = {k: bool(v) for k, v in strong.items()}
    disconnected = rule.get("connected") and not set.intersection(*strong.values())
    if disconnected or not all(strong.values()):
        # The PSD assembly keeps alpha >7. A strand surviving only at that level
        # deserves review, but its antialiased tip is not a definite break.
        faint = (alpha > 7).astype(np.uint8)
        weak = islands(cv2.connectedComponents(faint, connectivity=8)[1])
        for k in points:
            if not weak[k]:
                errors.append(f"missing_anchor:{k}")
            elif not strong[k]:
                hints.append(f"faint_anchor:{k}")
        if disconnected and all(weak.values()):
            if set.intersection(*weak.values()):
                hints.append("weak_continuation")
            else:
                errors.append("broken_continuation")
        if disconnected:
            gap_mask = faint if "broken_continuation" in errors else mask
            gaps = {}
            for axis, label, origin, scale in ((0, "x", l, sx), (1, "y", t, sy)):
                v = np.flatnonzero(np.any(gap_mask, axis=axis))
                cuts = np.flatnonzero(np.diff(v) > 1)
                gaps[label] = [[round(origin+(int(v[j])+1)*scale, 3), round(origin+int(v[j+1])*scale, 3)]
                               for j in cuts[:10]]
            row["gaps_xy_half_open"] = gaps
            for axis, key, origin, scale in ((1, "y", t, sy), (0, "x", l, sx)):
                if gaps[key]:
                    p0, p1 = gaps[key][0]
                    # Center the viewer on the strand immediately preceding the gap.
                    j = round((p0-origin)/scale)-1
                    band = gap_mask[j] if axis == 1 else gap_mask[:,j]
                    center = float(np.median(np.flatnonzero(band))) + .5
                    row["focus"] = ([l+center*sx, (p0+p1)/2] if axis==1 else [(p0+p1)/2, t+center*sy])
                    break
    if len({tuple(p) for p in points.values()}) < 2:
        hints.append("extent_unverified")
    row.update(status="failed" if errors else "review" if hints else "checked")
    return row


def report(rows, path, stage, *, block=False):
    failed = [row["name"] for row in rows if row["status"] == "failed"]
    review = [row["name"] for row in rows if row["status"] == "review"]
    summary = dict(stage=stage, total=len(rows), checked=sum(r["status"] == "checked" for r in rows),
                   failed=failed, review=review, pending=[r["name"] for r in rows if r["status"] == "pending"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(dict(summary, layers=rows), indent=2, ensure_ascii=False), "utf-8")
    print(f"Part integrity ({stage}): {len(rows)} parts, {len(failed)} failed, {len(review)} for review. {path}")
    if block and (failed or summary["pending"]):
        raise ValueError(f"Part integrity: {', '.join(failed+summary['pending'])}. See {path}")
    return summary


def inspect_returns(work, spec, jobs, stage, *, block=False):
    with Image.open(work / "portrait.png") as im:
        size = im.size
    rows = []
    for item, job in zip(spec["layers"], jobs, strict=True):
        name = job["name"]
        if name != item["name"]:
            raise ValueError(f"{name}: integrity plan and return order differ")
        file = work / "parts" / job["output"]
        if not file.is_file():
            rows.append(dict(name=name, status="pending"))
            continue
        with Image.open(file) as part:
            rows.append(inspect(name, np.asarray(part.getchannel("A")), size, job["rect"],
                                item.get("integrity"), window=raw_window(job, part.size)))
    report(rows, work / "integrity" / (stage+".json"), stage, block=block)
    return rows


def check_inventory(names, imported, drawables, path):
    """Correlate editor and CDI names. A name match is not a texture or pose test."""
    exported = None if drawables is None else {d["Name"] for d in drawables if "Name" in d}
    rows = []
    for name in names:
        missing = []
        if name not in imported:
            missing.append("missing_editor_mesh")
        if exported is not None and name not in exported:
            missing.append("missing_exported_drawable")
        rows.append(dict(name=name, errors=missing,
                         status="failed" if missing else "review" if exported is None else "checked",
                         imported=name in imported, exported=None if exported is None else name in exported))
    return report(rows, path, "inventory", block=True)
