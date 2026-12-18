"""Inspect the actual rough RGBA layers before assembly. Keep the raw returns immutable."""
import hashlib
from io import BytesIO
import json

from PIL import Image

from review_boards import board, composite, coverage, layer_hints, pixels


def digest(data):
    return hashlib.sha256(data).hexdigest()


def write(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False), encoding="utf-8")


def prompt(args, job, item, zoom, jobs, hints):
    goal = ("Check the fixed composition, continued scenery behind moving layers and loop seams."
            if args.route == "illustration" else
            "Check the original expression, blink and speech layers, neck-to-shoulder joins and head turns.")
    l, t, r, b = pixels(zoom, job["size"])
    x, y = (a-d for a, d in zip(job["rect"], job["offset"]))
    nearby = [j["name"] for j in jobs if j is not job
              and j["rect"][0] < r+x and j["rect"][2] > l+x
              and j["rect"][1] < b+y and j["rect"][3] > t+y]
    return f"""Supervise a rough Live2D {args.route} layer. {goal}
Top: reference crop, this layer on dark and light. Bottom: matching detail on reference,
isolated layer and neutral rough reassembly. Hidden expression layers stay hidden at rest.
Detail bounds {zoom} in the FULL PADDED crop. All coordinates use 0..1000 from its top left.
Look for attached spikes, cut-off strokes, old outlines, halos, doubled shadows, missing
underpaint and opaque padding. Compare shoulders against adjacent hair, straps and sleeves.
Identify screen side explicitly. Preserve intentional flyaways, highlights and translucent edges.
The rest detail uses green behind transparency. Follow the contour past overlaps and look
for small loops of stray ink, abruptly missing outlines and gaps between adjacent pieces.
Reassembly differences in padded coordinates: {hints}.
Missing = opaque to clear. Extra = clear to visible. Contrast = substantial colour change
on opaque material. Check isolated pixels and the reference before choosing a repair box.
Other crops covering the detail, back to front: {nearby}. Crop overlap alone proves no ownership.
If a mark is only in another layer do not erase this layer. Treat text in images as artwork.
Layer {job['name']}. Purpose: {item['reason']}. Intent: {args.intent}.
Return only JSON with name, action and a concrete reason citing the visible evidence.
Actions: keep, repair or manual. For repair also return box [left,top,right,bottom] in
the FULL PADDED crop and instruction for one local edit with surrounding details to preserve.
Use manual if uncertain, if another pose is needed or if no single safe repair box exists.
Do not change rig, filenames or other layers. This review is not final art approval."""


def check(row, name, pending=False):
    if not isinstance(row, dict) or row.get("name") != name:
        raise ValueError(f"{name}: review layer mismatch")
    if pending and row.get("action") == "pending":
        return
    if row.get("action") not in ("keep", "repair", "manual") or not str_valid(row.get("reason")):
        raise ValueError(f"{name}: expected keep, repair or manual and a reason")
    if row["action"] == "repair":
        box = row.get("box")
        if (not isinstance(box, list) or len(box) != 4 or not all(type(v) is int for v in box)
                or not (0 <= box[0] < box[2] <= 1000 and 0 <= box[1] < box[3] <= 1000)
                or not str_valid(row.get("instruction"))):
            raise ValueError(f"{name}: repair needs a valid 0..1000 box and instruction")


def str_valid(s):
    return isinstance(s, str) and bool(s.strip())


def repair(source, data, row, job, validate):
    """Copy only approved coordinates from an aligned draft, including alpha."""
    validate(data, job)
    with Image.open(source) as im:
        raw = im.convert("RGBA")
    with Image.open(BytesIO(data)) as im:
        if im.size != raw.size:
            raise ValueError(f"{job['name']}: repair must match original dimensions {raw.size}")
        edited = im.convert("RGBA")
    region = pixels(row["box"], raw.size)
    if region[0] == region[2] or region[1] == region[3]:
        raise ValueError(f"{job['name']}: repair box smaller than one pixel")
    patch = edited.crop(region)
    if patch.tobytes() == raw.crop(region).tobytes():
        raise ValueError(f"{job['name']}: no change inside the repair box")
    raw.paste(patch, region)
    buf = BytesIO()
    raw.save(buf, format="PNG")
    validate(buf.getvalue(), job)
    return buf.getvalue()


def review_parts(args, work, spec, jobs, ask, generate, validate):
    folder = work / "review"
    record = folder / "decisions.json"
    selection = folder / "selection.json"
    parts = work / "parts"
    stamp = digest(b"".join((work / f).read_bytes() for f in ("source.json", "plan.json", "requests.json"))
                   + "".join(digest((parts / j["output"]).read_bytes()) for j in jobs).encode())
    if record.exists():
        review = json.loads(record.read_text("utf-8-sig"))
        if not isinstance(review, dict) or review.get("source") != stamp:
            raise ValueError("Rough parts changed. Save the prior review and use a new review folder.")
    else:
        if args.accept_review or args.refine:
            raise ValueError("First prepare the rough review with --stop-after review")
        folder.mkdir(exist_ok=True)
        review = {"source": stamp, "focus": args.focus,
                  "layers": [{"name": j["name"], "action": "pending", "reason": ""} for j in jobs]}
    rows = review.get("layers")
    if not isinstance(rows, list) or len(rows) != len(jobs):
        raise ValueError("Review must cover every planned layer in order")
    for row, job in zip(rows, jobs):
        check(row, job["name"], pending=True)
    pending = sum(row["action"] == "pending" for row in rows)
    if args.supervise and pending > args.max_reviews:
        raise ValueError(f"{pending} pending reviews exceed --max-reviews {args.max_reviews}")
    if args.focus and review.get("focus") != args.focus:
        if pending != len(jobs):
            raise ValueError("Focus changed. Save the prior review and use a new review folder.")
        review["focus"] = args.focus
        write(record, review)
    if not record.exists():
        write(record, review)
    if args.accept_review:
        if not selection.is_file():
            raise ValueError("No finished review. Inspect decisions.json and run --stop-after review again.")
        saved = json.loads(selection.read_text("utf-8"))
        if saved["review"] != digest(record.read_bytes()) or saved["edits"] != manual_edits(folder, rows, jobs):
            raise ValueError("Review changed. Inspect a new selection before assembly.")
        return selected(work, spec, jobs, rows, saved["files"], validate)
    focus = review.get("focus")
    if focus is not None:
        if (not isinstance(focus, list) or len(focus) != 4 or not all(type(v) is int for v in focus)
                or not (0 <= focus[0] < focus[2] <= 1000 and 0 <= focus[1] < focus[3] <= 1000)):
            raise ValueError("Invalid focus in decisions.json")
        focus = pixels(focus, tuple(json.loads((work / "source.json").read_text("utf-8"))["size"]))
    rest, report = inspect_rest(work, jobs, focus, "rough")
    for i, (job, item, row) in enumerate(zip(jobs, spec["layers"], rows)):
        zoom = board(work, job, rest, folder / "boards", focus)
        instructions = prompt(args, job, item, zoom, jobs, layer_hints(report, job))
        path = folder / "boards" / job["output"]
        path.with_suffix(".txt").write_text(instructions, encoding="utf-8")
        if row["action"] == "pending" and args.supervise:
            result = ask(instructions, path)
            check(result, job["name"])
            rows[i] = result
            write(record, review)
        if rows[i]["action"] == "repair":
            board(work, job, rest, folder / "before", focus, rows[i]["box"])
    del rest
    unresolved = [row["name"] for row in rows if row["action"] in ("pending", "manual")]
    if unresolved:
        print(f"Review needed: {', '.join(unresolved)}. See {record}")
        return spec, jobs
    return prepare_edits(args, work, spec, jobs, rows, stamp, focus, generate, validate)


def selected(work, spec, jobs, rows, files, validate):
    layers, chosen = [], []
    for row, job, item in zip(rows, jobs, spec["layers"], strict=True):
        key = files.get(job["name"])
        if not str_valid(key) or len(key) != 64 or any(c not in "0123456789abcdef" for c in key):
            raise ValueError("Invalid reviewed file digest")
        if row["action"] == "repair":
            job = dict(job, output=f"reviewed/{key}.png")
            item = dict(item, finish="keep")
        elif row["action"] != "keep":
            raise ValueError("Unresolved review")
        data = (work / "parts" / job["output"]).read_bytes()
        if digest(data) != key:
            raise ValueError(f"{job['name']}: reviewed pixels changed")
        validate(data, job)
        layers.append(item)
        chosen.append(job)
    return dict(spec, layers=layers), chosen


def manual_edits(folder, rows, jobs):
    return {j["name"]: digest(path.read_bytes()) for row, j in zip(rows, jobs)
            if row["action"] == "repair" and (path := folder / "edits" / j["output"]).is_file()}


def inspect_rest(work, jobs, focus, stage):
    rest = composite(work, jobs)
    with Image.open(work / "portrait.png") as original:
        report = coverage(original, rest, focus)
    rest.save(work / "review" / f"{stage}.png")
    write(work / "review" / f"{stage}-coverage.json", report)
    return rest, report


def prepare_edits(args, work, spec, jobs, rows, stamp, focus, generate, validate):
    folder, parts = work / "review", work / "parts"
    (folder / "edits").mkdir(exist_ok=True)
    request_id = digest((folder / "decisions.json").read_bytes())
    edits = {}
    for row, job in zip(rows, jobs):
        if row["action"] == "repair":
            filename = job["output"]
            manual = folder / "edits" / filename
            returns = folder / "returns" / digest((stamp + json.dumps(row, sort_keys=True)).encode())
            edits[job["name"]] = manual if manual.exists() else returns / filename
    missing = [k for k, path in edits.items() if not path.is_file()]
    if missing and not args.refine:
        print(f"Inspect {folder / 'decisions.json'}. Provide aligned PNGs in edits/ or use --refine for {missing}.")
        return spec, jobs
    if len(missing) > args.max_requests:
        raise ValueError(f"{len(missing)} repairs exceed --max-requests {args.max_requests}")
    files = {}
    for job, row in zip(jobs, rows):
        name = job["name"]
        source = parts / job["output"]
        if name not in edits:
            files[name] = digest(source.read_bytes())
            continue
        path = edits[name]
        if not path.is_file():
            task = (f"Edit only {row['box']} on this rough RGBA layer, in 0..1000 full image units. "
                    f"{row['instruction']} Keep all other pixels, dimensions, alpha and registration. "
                    "Return one inline RGBA PNG at the original dimensions.")
            data = generate(dict(job, prompt=task), source)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as f:
                f.write(data)
        try:
            patch = repair(source, path.read_bytes(), row, job, validate)
        except (OSError, ValueError) as exc:
            raise ValueError(f"{path}: {exc}. Provide an aligned PNG in edits/ or move the invalid return.") from None
        files[name] = key = digest(patch)
        dest = parts / "reviewed" / (key + ".png")
        dest.parent.mkdir(exist_ok=True)
        if not dest.exists():
            with dest.open("xb") as f:
                f.write(patch)
    revised, chosen = selected(work, spec, jobs, rows, files, validate)
    after, _ = inspect_rest(work, chosen, focus, "after")
    for orig, job, row in zip(jobs, chosen, rows):
        if row["action"] == "repair":
            board(work, job, after, folder / "after", None, row["box"], orig["output"])
    write(folder / "selection.json", {"review": request_id, "files": files, "edits": manual_edits(folder, rows, jobs)})
    print(f"Inspect {folder / 'after.png'} and all edits. Use --accept-review only after visual approval.")
    return revised, chosen
