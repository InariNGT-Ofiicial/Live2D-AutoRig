"""Apply validated per-character rig decisions on top of the editor's semantic defaults."""

import json

from planner import validate_rig

PARENTS = {"head": "DeformHeadContainer", "body": "DeformBodyZBreath"}


def load_rig_plan(psd, qa_layers):
    metadata = json.loads(psd.with_suffix(".psd.json").read_text("utf-8-sig"))
    if "rig_plan" not in metadata:
        return {}
    rig = metadata["rig_plan"]
    if not isinstance(rig, dict) or set(rig) != {item["name"] for item in qa_layers}:
        raise ValueError("The rig plan must describe exactly the layers in the PSD")
    for settings in rig.values():
        validate_rig(settings)
    return rig


def apply_parents(rig, meshes, targets, edits):
    result = {}
    for name, item in rig.items():
        if name not in meshes:
            raise ValueError(f"Editor did not import planned mesh {name!r}. Check names and transparency.")
        if item["parent"] == "auto":
            continue
        parent = PARENTS[item["parent"]]
        if f"warp:{parent}" not in targets:
            raise ValueError(f"{name} needs missing parent {parent}. Review the plan against the imported PSD.")
        mid = meshes[name]
        edits[:] = [edit for edit in edits if edit["id"] != mid]
        edits.append(dict(action="bind", kind="mesh", id=mid, parent_id=parent, space="canvas"))
        result[name] = parent
    return result


def apply_physics(rig, boxes, pivots, candidates, config):
    """Keep default behavior only for auto. Swing/strand also work on arbitrary named meshes."""
    explicit = {name for name, item in rig.items() if item["physics"] != "auto"}
    if not explicit:
        return {}
    candidates[:] = [
        ([n for n in names if n not in explicit], joint, param, key, inputs)
        for names, joint, param, key, inputs in candidates if key not in explicit
    ]
    result = {}
    for i, (name, item) in enumerate(rig.items(), 1):
        kind = item["physics"]
        if kind not in ("swing", "strand"):
            continue
        x0, y0, x1, y1 = boxes[name]
        u, v = item["pivot"]
        joint = f"JointPlanned{i}"
        param = f"ParamPlanned{i}"
        key = f"planned_{i}"
        pivots[joint] = [round(x0 + (x1 - x0) * u, 1), round(y0 + (y1 - y0) * v, 1)]
        template = "ribbon_l" if kind == "swing" else "side_hair_l"
        config[key] = {**config[template], "max_deg": item["max_deg"]}
        body = item["parent"] == "body"
        inputs = [
            {"parameter": "ParamBodyAngleX" if body else "ParamAngleX", "weight": 55, "type": "x"},
            {"parameter": "ParamBodyAngleZ" if body else "ParamAngleZ", "weight": 45, "type": "angle"},
        ]
        if body:
            config[key]["body_only_gravity"] = True
        candidates.append(([name], joint, param, key, inputs))
        result[name] = {"joint": joint, "parameter": param, "type": kind, "pivot": pivots[joint]}
    return result
