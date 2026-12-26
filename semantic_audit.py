"""Strict material audit of every layer, including hidden and disconnected parts."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
from PIL import Image

from part_integrity import inspect, validate
import semantic_overlap


def read(path):
    return json.loads(path.read_text("utf-8-sig"))


def bundle(psd):
    from psd_tools import PSDImage
    doc = PSDImage.open(psd)
    return doc.size, [x for x in doc.descendants() if not x.is_group()]


def template(psd):
    size, layers = bundle(psd)
    return dict(canvas=list(size), pairs=[], layers=[
        dict(name=x.name, rect=list(x.bbox), kind="", edge="", owns=[], integrity=dict(anchors={}),
             links=[], hidden=not x.is_visible()) for x in layers])


def render(layer):
    # Masks, groups and effect stacks require an explicit isolated render.
    if layer.kind == "pixel" and not (layer.has_mask() or layer.has_vector_mask()
                                       or layer.has_effects() or layer.clipping):
        return layer.topil()
    return layer.composite(layer_filter=lambda x: x is layer or x.is_visible())


def tile(folder, row):
    name = row.get("file", row["name"]+".png")
    path = (folder/name).resolve()
    if path.parent != folder.resolve() or path.suffix.lower() != ".png":
        raise ValueError("Use one isolated PNG per layer in a dedicated directory")
    if not path.is_file():
        return None
    with Image.open(path) as image:
        return image.copy()


def finish(result, policy, digest):
    # Review only soft observations. The applicant cannot waive a missing part or a broken root.
    code = sha256(json.dumps([digest, {k:v for k,v in policy.items() if k != "review"}],
                             sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    result["evidence"] = code
    grant = policy.get("review", {})
    if (result["review"] and grant.get("evidence") == code and grant.get("basis", "").strip()
            and sorted(grant.get("items", [])) == sorted(result["review"])):
        result["reviewed"] = dict(items=result["review"], basis=grant["basis"])
        result["review"] = []
    result["status"] = "failed" if result["errors"] else "review" if result["review"] else "checked"


def audit(spec, *, psd=None, parts=None, cdi=None, viewer=None):
    if (psd is None) == (parts is None):
        raise ValueError("Supply either a layered PSD or a directory of isolated cropped PNGs")
    size = spec["canvas"]
    if len(size) != 2 or any(type(d) is not int or d <= 0 for d in size):
        raise ValueError("canvas needs the original positive integer width and height")
    rows = spec["layers"]
    names = [r["name"] for r in rows]
    if not names or any(not n.strip() for n in names) or len(set(names)) != len(names):
        raise ValueError("Every planned part needs a unique nonempty name")
    events, results, material, owners = [], {}, {}, {}
    planes = {}
    def inventory(wanted, found, source):
        for n, count in (Counter(wanted)-Counter(found)).items():
            events.append(f"{source}:missing:{n}:{count}")
        for n, count in (Counter(found)-Counter(wanted)).items():
            events.append(f"{source}:extra_or_duplicate:{n}:{count}")
    if psd:
        actual, layers = bundle(psd)
        if tuple(size) != tuple(actual):
            raise ValueError("PSD and policy canvas dimensions differ")
        inventory(names, [x.name for x in layers], "psd")
        by_name = {x.name:x for x in layers}
        stack = {x.name:i for i,x in enumerate(layers)}
    else:
        wanted = [r.get("file", r["name"]+".png") for r in rows]
        if len(set(wanted)) != len(wanted):
            raise ValueError("Two semantic layers cannot share the same return file")
        inventory(wanted, [p.name for p in parts.iterdir() if p.suffix.lower()==".png"], "parts")
    if cdi:
        inventory(names, [x["Name"] for x in read(cdi)["Drawables"]], "export")

    for role in rows:
        name = role["name"]
        errors = []
        if role.get("kind") not in ("strand", "sheet", "insert", "islands"):
            errors.append("missing_material_kind")
        if role.get("edge") not in ("internal","silhouette","mixed","detail"):
            errors.append("missing_edge_role")
        owned = role.get("owns", [])
        if not isinstance(owned, list) or any(not isinstance(s, str) or not s.strip() for s in owned):
            raise ValueError(f"{name}: owns must list named contour segments")
        if bool(owned) != (role.get("edge") in ("silhouette","mixed")):
            errors.append("contour_ownership_mismatch")
        for label in owned:
            if label in owners:
                errors.append(f"duplicate_contour:{label}:{owners[label]}")
            owners[label] = name
        rule = role.get("integrity", {})
        validate(rule, name)
        pts = rule.get("anchors", {})
        if len({tuple(x) for x in pts.values()}) < 2:
            errors.append("unverified_extent")
        if role.get("kind") in ("strand","sheet","insert") and rule.get("connected") is not True:
            errors.append("continuity_unspecified")
        if role.get("kind") == "islands" and rule.get("connected") is not False:
            errors.append("islands_not_declared")
        if role.get("kind") == "strand":
            if not {"root","tip","behind"} <= pts.keys() or len({tuple(pts[k]) for k in ("root","tip","behind")}) < 3:
                errors.append("need_root_hidden_tip")
            if not any(link.get("at")=="root" and link.get("type")=="attach" for link in role.get("links", [])):
                errors.append("missing_root_attachment")
        if role.get("kind") == "insert" and not any(x.get("type")=="backing" for x in role.get("links", [])):
            errors.append("insert_without_backing")
        r = dict(name=name, errors=errors, review=[])
        results[name] = r
        if psd:
            layer = by_name.get(name)
            if layer is None:
                errors.append("missing_layer")
                continue
            rect = list(layer.bbox)
            if role.get("rect", rect) != rect:
                errors.append("placement_changed")
            im = render(layer)
            r["hidden"] = not layer.is_visible()
            r["stack"] = stack[name]
            if layer.opacity == 0:
                errors.append("zero_layer_opacity")
        else:
            im = tile(parts, role)
            rect = role["rect"]
        if im is None or "A" not in im.getbands():
            errors.append("no_alpha_material")
            continue
        x, y, right, bottom = rect
        if not all(type(a) is int for a in rect) or right<=x or bottom<=y:
            raise ValueError(f"{name}: invalid unpadded placement")
        im = im.convert("RGBA")
        rgba = np.asarray(im)
        raw = inspect(name, rgba[:,:,3], size, rect, rule)
        raw["errors"].extend(errors)
        r.update(raw)
        r["rgba_sha256"] = sha256(rgba.tobytes()).hexdigest()
        if im.size != (right-x,bottom-y):
            r["errors"].append("non_native_placement")
        else:
            planes[name] = semantic_overlap.plane(rect,rgba)
        material[name] = (x,y,im.size,r["rgba_sha256"])
        if role.get("edge") == "internal" and not role.get("ink_basis","").strip():
            r["errors"].append("internal_seam_needs_ink_review")
    for role in rows:
        name = role["name"]
        r = results[name]
        for link in role.get("links", []):
            at, dest, other = link["at"], link["to"], link["point"]
            mode = link["type"]
            if mode not in ("attach","backing") or name == dest or dest not in results:
                r["errors"].append(f"invalid_link:{dest}")
                continue
            partner = results[dest]
            if not r.get("anchors", {}).get(at) or not partner.get("anchors", {}).get(other):
                r["errors"].append(f"missing_{mode}:{dest}:{other}")
                continue
            delta = float(np.linalg.norm(np.subtract(r["points"][at], partner["points"][other])))
            tol = link.get("max_px", 2.)
            if type(tol) not in (int,float) or not np.isfinite(tol) or tol < 0:
                raise ValueError(f"{name}: invalid link tolerance")
            if delta > tol:
                r["errors"].append(f"detached_{mode}:{dest}:{delta:.2f}px")
            if mode == "backing":
                if material[name] == material[dest]:
                    r["errors"].append(f"identical_backing:{dest}")
                if not link.get("reveal_basis","").strip():
                    r["errors"].append(f"unreviewed_reveal:{dest}")
        finish(r, role, [size, r.get("rect"), r.get("rgba_sha256"),r.get("hidden"),r.get("stack")])
    overlap = semantic_overlap.check(spec, planes, results)
    if viewer is not None:
        relevant = {n for issue in overlap["alerts"] for n in issue["layers"]}
        images = {}
        for index,row in enumerate(rows):
            n = row["name"]
            if n in relevant:
                image = render(by_name[n]) if psd else tile(parts,row)
                images[n] = dict(url=f"layer-{index}.png",rect=results[n]["rect"],stack=results[n].get("stack"))
                image.save(viewer/images[n]["url"])
        content = Path(__file__).with_name("semantic_view.html").read_text("utf8")
        data = json.dumps(dict(images=images,alerts=overlap["alerts"]), ensure_ascii=False).replace("<","\\u003c")
        (viewer/"overlap.html").write_text(content.replace("/*DATA*/",data),"utf8")
    return dict(passed=not events and not overlap["alerts"] and all(r["status"]=="checked" for r in results.values()),
                overlap=overlap,
                inventory=events, layers=list(results.values()), total=len(rows),
                failed=[n for n,r in results.items() if r["errors"]],
                review=[n for n,r in results.items() if r["review"]])


def gate(path, psd, out):
    report = audit(read(path), psd=psd)
    out.mkdir(parents=True, exist_ok=True)
    dst = out/"semantic-audit.json"
    dst.write_text(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False), "utf8")
    if not report["passed"]:
        raise ValueError(f"Strict semantic audit stopped binding. Inspect {dst}")
