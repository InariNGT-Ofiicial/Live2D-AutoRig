"""Retune existing AutoRig hair chains, preserving the source and all other outputs."""

import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from editor import isolated_editor, perform

# Inputs: yaw, roll, body yaw, pitch, body roll. Each segment is
# (length, mobility, delay, acceleration) in the editor's native units.
PROFILES = {
    "side": ((33, 51, 5, 11, 0), (1.86, 1.45), [(17, 0.855, 0.92, 1.47), (19, 0.88, 0.83, 1.27)]),
    "bang": ((37, 41, 8, 10, 0), (0.81, 0.64), [(11, 0.77, 1.16, 1.68), (13, 0.79, 1.05, 1.55)]),
    "outer": ((15, 59, 6, 15, 5), (1.2, 0.97), [(21, 0.86, 0.95, 1.48), (25, 0.875, 0.86, 1.29)]),
    "inner": ((15, 59, 6, 15, 5), (1.38, 1.37), [(21, 0.86, 0.95, 1.48), (25, 0.875, 0.86, 1.29)]),
    "sheet": ((14, 69, 9, 0, 8), (1.58,), [(22, 0.87, 0.96, 1.43)]),
    "rear": ((16, 61, 11, 0, 10), (1.15,), [(19, 0.83, 0.98, 1.45)]),
    "front": ((31, 36, 8, 0, 5), (0.79,), [(10, 0.77, 1.13, 1.7)]),
}
AXES = ("ParamAngleX", "ParamAngleZ", "ParamBodyAngleX", "ParamAngleY", "ParamBodyAngleZ")
ROLES = {
    "ParamBackHairSwing": "sheet",
    "ParamHairBack": "rear",
    "ParamHairFront": "front",
    "ParamBangC": "bang",
}
for stem, role in [("SideHair", "side"), ("Bang", "bang"), ("Twintail", "outer"), ("BackStrand", "inner")]:
    for side in "LR":
        ROLES["Param" + stem + side] = role + "_" + side.lower()


def tune(source, roles=None):
    """An explicit mapping is an allowlist keyed by root output parameter."""
    roles = ROLES if roles is None else roles
    if not isinstance(roles, dict):
        raise ValueError("Expected an object mapping output IDs to roles")
    phy = deepcopy(source)
    changed = {}
    settings = phy["PhysicsSettings"]
    if phy["Meta"].get("Fps") != 60:
        raise ValueError("The inertia profile requires a 60 Hz physics file")
    for chain in settings:
        outputs = chain["Output"]
        if not outputs:
            continue
        pid = outputs[0]["Destination"]["Id"]
        role = roles.get(pid)
        if role is None:
            continue
        kind, _, side = role.partition("_")
        if kind not in PROFILES or side not in ("", "l", "r"):
            raise ValueError(f"Unknown hair role {role} for {pid}")
        weights, scales, segments = PROFILES[kind]
        if len(outputs) > len(scales) or any(
            o["Type"] != "Angle" or o["Reflect"] or o["Weight"] != 100 for o in outputs
        ):
            raise ValueError(f"Unsupported output layout on {pid}")
        if len(outputs) == 2 and outputs[1]["Destination"]["Id"] != pid + "Tail":
            raise ValueError(f"Expected a paired tail on {pid}")
        if pid in changed:
            raise ValueError(f"Ambiguous physics output {pid}")
        # Use lateral acceleration. Static hanging is handled by the rig's roll keys.
        chain["Input"] = [
            dict(
                Source=dict(Target="Parameter", Id=axis),
                Weight=float(weight),
                Type="X",
                Reflect=axis != "ParamAngleY" or side == "l",
            )
            for axis, weight in zip(AXES, weights)
            if weight and (axis != "ParamAngleY" or side)
        ]
        for i, output in enumerate(outputs):
            output.update(Scale=scales[i], VertexIndex=i + 1)
        nodes = chain["Vertices"][:1]
        y = 0
        for length, mobility, delay, accel in segments[: len(outputs)]:
            y += length
            nodes.append(
                dict(Position=dict(X=0, Y=y), Radius=length, Mobility=mobility, Delay=delay, Acceleration=accel)
            )
        chain["Vertices"] = nodes
        changed[pid] = role
    if not changed or (roles is not ROLES and changed.keys() != roles.keys()):
        raise ValueError(f"No matching hair chains or missing outputs: {sorted(roles.keys() - changed.keys())}")
    for key, field in [
        ("TotalInputCount", "Input"),
        ("TotalOutputCount", "Output"),
        ("VertexCount", "Vertices"),
    ]:
        phy["Meta"][key] = sum(len(chain[field]) for chain in settings)
    return phy, changed


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def update_project(project, folder, phy, changed):
    names = {x["Id"]: x["Name"] for x in phy["Meta"]["PhysicsDictionary"]}
    with TemporaryDirectory() as tmp, isolated_editor() as rpc:
        src = shutil.copyfile(project, Path(tmp) / project.name)
        perform(rpc, "project_open", path=str(src))
        for s in phy["PhysicsSettings"]:
            if not s["Output"] or s["Output"][0]["Destination"]["Id"] not in changed:
                continue
            perform(
                rpc,
                "physics_put",
                id=s["Id"],
                name=names[s["Id"]],
                enabled=True,
                inputs=[
                    dict(
                        parameter=q["Source"]["Id"],
                        weight=q["Weight"],
                        type=q["Type"].lower(),
                        reflect=q["Reflect"],
                    )
                    for q in s["Input"]
                ],
                outputs=[
                    dict(
                        parameter=q["Destination"]["Id"],
                        vertex=q["VertexIndex"],
                        weight=q["Weight"],
                        scale=q["Scale"],
                    )
                    for q in s["Output"]
                ],
                segments=[
                    dict(
                        length=q["Radius"],
                        mobility=q["Mobility"],
                        delay=q["Delay"],
                        acceleration=q["Acceleration"],
                    )
                    for q in s["Vertices"][1:]
                ],
            )
        perform(rpc, "project_save_as", path=str(folder / project.name))
        exported = folder / "editor"
        exported.mkdir()
        perform(rpc, "project_export_model", output_directory=str(exported))
    return exported


def run(model, out, project=None, roles=None):
    model, out = model.resolve(), out.resolve()
    if out.is_relative_to(model.parent) or out.exists():
        raise ValueError("Choose a new output directory outside the runtime")
    refs = read(model)["FileReferences"]
    filename = refs["Physics"]
    src = (model.parent / filename).resolve()
    if not src.is_relative_to(model.parent) or not src.name.endswith(".physics3.json"):
        raise ValueError("Invalid physics reference")
    phy, changed = tune(read(src), roles)
    out.mkdir(parents=True)
    native = None
    if project:
        exported = update_project(project.resolve(), out, phy, changed)
        other = read(next(exported.glob("*.model3.json")))["FileReferences"]
        native = exported / other["Physics"]
        if read(native) != phy or digest(exported / other["Moc"]) != digest(model.parent / refs["Moc"]):
            raise ValueError("Project and runtime do not match, or physics did not round-trip")
        if [digest(exported / f) for f in other["Textures"]] != [
            digest(model.parent / f) for f in refs["Textures"]
        ]:
            raise ValueError("Texture mismatch")
    runtime = out / "runtime"
    shutil.copytree(model.parent, runtime)
    if native:
        shutil.copyfile(native, runtime / filename)
    else:
        (runtime / filename).write_text(json.dumps(phy, ensure_ascii=False, indent=2), encoding="utf8")
    vt = runtime / model.name.removesuffix(".model3.json")
    config = vt.with_name(vt.name + ".vtube.json")
    if config.exists():
        v = read(config)
        v["Name"] = out.name
        v["ModelID"] = hashlib.sha256(
            (digest(runtime / refs["Moc"]) + digest(runtime / filename)).encode()
        ).hexdigest()[:32]
        config.write_text(json.dumps(v, ensure_ascii=False, indent=2), encoding="utf8")
    report = dict(chains=changed, physics_sha256=digest(runtime / filename), project_checked=bool(native))
    (out / "hair-report.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    return report


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--model", type=Path, required=True, help="Model manifest in a dedicated runtime directory")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--project", type=Path, help="Also update and verify a matching PSD2Live project")
    ap.add_argument("--roles", type=Path, help="JSON allowlist of root output IDs and hair roles")
    a = ap.parse_args()
    print(run(a.model, a.out, a.project, read(a.roles) if a.roles else None))
