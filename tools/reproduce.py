"""Run with Python 3.12 and PSD2LIVE_EXE. Both network services are local test doubles.

Generate three distinct layouts from geometry. The mocks test the integration
contract, not the judgment of a real vision model or the quality of generated art.
"""

import base64
import argparse
from contextlib import contextmanager
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Thread
from unittest.mock import patch

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def fixture(folder, detailed):
    size = (800, 800) if detailed else (640, 800)
    avatar = Image.new("RGBA", size)
    plan, parts = [], {}
    ink = "#294256"

    def add(name, box, color, parent="auto", physics="auto", mesh="auto"):
        x, y, r, b = [round(t * s / 1000) for t, s in zip(box, size * 2)]
        layer = Image.new("RGBA", size)
        ImageDraw.Draw(layer).ellipse((x, y, r, b), fill=color)
        if name == "braid_left":
            # Distinctive marks make the displacement observable in both axes.
            for row in range(y + 23, b - 18, 13):
                ImageDraw.Draw(layer).line((x + 14, row, r - 14, row + 5), "#24394d", width=4)
        avatar.alpha_composite(layer)
        parts[name] = layer
        item = {"name": name, "box": [x0 + pad for x0, pad in zip(box, (-8, -8, 8, 8))],
                "prompt": f"Isolate {name} precisely.", "parent": parent, "mesh": mesh,
                "physics": physics, "reason": f"Separate {name} for the synthetic motion test."}
        if physics in ("swing", "strand"):
            item.update(pivot=[0.35, 0.08], max_deg=6.5)
        if name == "braid_left":
            item["finish"] = "align"
        if name == "scarf_tip":
            item["finish"] = "restore"
        plan.append(item)

    add("back hair", [182, 112, 818, 928], ink)
    add("neck", [398, 548, 602, 862], "#dca976")
    add("topwear", [160, 710, 840, 980], "#29786a")
    add("face", [268, 180, 732, 674], "#fadcb2", mesh="dense" if detailed else "auto")
    for x, side in ((400, "r"), (600, "l")):
        if detailed:
            add(f"eyewhite-{side}", [x - 54, 405, x + 54, 483], "white")
            add(f"irides-{side}", [x - 25, 411, x + 25, 477], "#217f7e")
            add(f"eyebrow-{side}", [x - 62, 360, x + 62, 374], ink)
        add(f"eyelash-{side}", [x - 60, 400, x + 60, 418], ink)
    add("mouth", [467, 564, 533, 589], "#af413c")
    add("front hair", [237, 104, 763, 322], "#476a82")
    if detailed:
        add("scarf_tip", [620, 730, 687, 958], "#ab3322", "body", "swing")
        add("braid_left", [188, 380, 257, 825], "#7293aa", "head", "strand")
        # Both meshes share the turn warp but end up under different physics joints.
        add("ribbon_l", [750, 335, 775, 487], "#a83326")
        add("bow_l", [708, 278, 820, 358], "#edb551")
        # Independently named meshes also exercise paged editor inspection.
        for i in range(27):
            x = 224 + (i % 15) * 37
            y = 818 + (i // 15) * 55
            add(f"panel_{i}", [x, y, x + 30, y + 35], "#efcd68", "body", "fixed")
    avatar.save(folder / "portrait.png")
    if detailed:
        s = size[0]
        grid = Image.new("RGB", (s * 3, s * 3), "white")
        head, body = avatar.crop((0, 0, s, 550)), avatar.crop((0, 550, s, s))
        for y in range(3):
            for x in range(3):
                grid.paste(body, (x * s, y * s + 550), body)
                grid.paste(head, (x * s + 15 * (x - 1), y * s + 8 * (y - 1)), head)
        grid.save(folder / "poses.png")
    return avatar, {"rationale": "Separate only the shapes present in this fixture.", "layers": plan}, parts


@contextmanager
def mock_services(avatar, plan, parts):
    """Use separate dummy credentials. Check exact source pixels and inverse crop placement."""
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            text, image = body["messages"][0]["content"]
            data = base64.b64decode(image["image_url"]["url"].split(",", 1)[1])
            source = Image.open(BytesIO(data)).convert("RGBA")
            if body["model"] == "synthetic-vision":
                if source != avatar or "fixture goal" not in text["text"] or received:
                    return self.send_error(400)
                expected_key = "planner"
                answer = json.dumps(plan)
                received.append("plan")
            else:
                expected_key = "layers"
                if body["model"] != "Nano-Banana-3" or not 1 <= len(received) <= len(parts):
                    return self.send_error(400)
                item = plan["layers"][len(received) - 1]
                if item["prompt"] not in text["text"]:
                    return self.send_error(400)
                box = [round(t * side / 1000) for t, side in zip(item["box"], avatar.size * 2)]
                crop = avatar.crop(box)
                offset = ((source.width - crop.width) // 2, (source.height - crop.height) // 2)
                expected = Image.new("RGBA", source.size)
                expected.paste(crop, offset)
                if expected != source:
                    return self.send_error(400)
                result = Image.new("RGBA", source.size)
                result.paste(parts[item["name"]].crop(box), offset)
                if item["name"] == "braid_left":
                    original = result
                    result = Image.new("RGBA", source.size)
                    result.paste(original, (3, -2))
                if item["name"] == "scarf_tip":
                    cx, cy = result.width // 2, result.height // 4
                    ImageDraw.Draw(result).rectangle((cx - 4, cy - 6, cx + 4, cy + 6), fill="#b63e2d")
                buf = BytesIO()
                result.save(buf, format="PNG")
                answer = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
                received.append(item["name"])
            if self.path != f"/{expected_key}/v1/chat/completions" or self.headers["Authorization"] != "Bearer " + expected_key:
                return self.send_error(403)
            payload = json.dumps({"choices": [{"message": {"content": answer}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        url = f"http://127.0.0.1:{server.server_port}"
        try:
            with patch.dict(os.environ, PLANNER_MODEL="synthetic-vision", PLANNER_BASE_URL=url + "/planner/v1",
                            PLANNER_API_KEY="planner", NB3_BASE_URL=url + "/layers/v1",
                            NB3_API_KEY="layers", NO_PROXY="127.0.0.1"):
                yield
        finally:
            server.shutdown()
            thread.join()
    if received != ["plan", *parts]:
        raise ValueError("Generated requests do not follow the vision plan")


def run(script, *args):
    subprocess.run([sys.executable, "-X", "utf8", ROOT / script, *args], cwd=ROOT, check=True)


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def verify_tail_fit(project, layer_name, ancestors=()):
    """A tail warp must contain its mesh after reparenting and saving."""
    from editor import inspect_all, isolated_editor, perform, tool

    with isolated_editor() as rpc:
        perform(rpc, "project_open", path=str(project.resolve()))
        objects = inspect_all(rpc, "objects")
        mesh = next(o for o in objects if o["name"] == layer_name and o["target"].startswith("mesh:"))
        parent = "warp:" + (mesh.get("parentId") or "")
        box = tool(rpc, "mesh_get_topology", target=mesh["target"], limit=1)["data"]["bounds"]
        if (not parent.startswith("warp:WarpTail_") or not any(o["target"] == parent for o in objects)
                or not (0 <= box[0] < box[2] <= 1 and 0 <= box[1] < box[3] <= 1)):
            raise ValueError(f"{layer_name} is outside its tail warp after binding: {box}")
        by_id = {o["target"].split(":", 1)[1]: o for o in objects if ":" in o["target"]}
        chain = []
        node = mesh
        while node.get("parentId") and node["parentId"] not in chain:
            chain.append(node["parentId"])
            node = by_id.get(chain[-1], {})
        for prefix in ancestors:
            if not any(n.startswith(prefix) for n in chain):
                raise ValueError(f"{layer_name} missing {prefix} in {chain}")
            chain = chain[next(i for i,n in enumerate(chain) if n.startswith(prefix)) + 1:]


def verify_brow_fit(project):
    """Reopen the synthetic portrait and check local bounds, independent axes and corner motion."""
    from editor import inspect_all, isolated_editor, perform, tool

    with isolated_editor() as rpc:
        perform(rpc, "project_open", path=str(project.resolve()))
        meshes = {o["name"]: o for o in inspect_all(rpc, "objects") if o["target"].startswith("mesh:")}
        for side in ("L", "R"):
            mesh = meshes[f"eyebrow-{side.lower()}"]
            name = f"WarpVBBrow{side}"
            target = f"warp:{name}"
            form = f"ParamBrow{side}Form"
            box = tool(rpc, "mesh_get_topology", target=mesh["target"], limit=1)["data"]["bounds"]
            if mesh["parentId"] != name or not (0 <= box[0] < box[2] <= 1 and 0 <= box[1] < box[3] <= 1):
                raise ValueError(f"{mesh['name']} outside {name} after saving: {box}")
            for obj, axis in ((mesh["target"], f"ParamBrow{side}Y"), (target, form)):
                axes = tool(rpc, "workspace_inspect", scope="objects", target=obj)["data"]["axes"]
                if axes != {axis: [-1, 0, 1]}:
                    raise ValueError(f"Incorrect brow axis on {obj}: {axes}")

            def heights(value):
                data = tool(rpc, "warp_get_controls", target=target, coordinate={form: value},
                            detail="points", limit=9)["data"]
                return {(p["row"], p["column"]): p["y"] for p in data["controls"]}

            rest = heights(0)
            inner, outer = (0, 2) if side == "L" else (2, 0)
            for key in (-1, 1):
                pose = heights(key)
                for row in range(3):
                    if not (key * (pose[row, inner] - rest[row, inner]) > 0
                            and key * (pose[row, outer] - rest[row, outer]) < 0
                            and abs(pose[row, 1] - rest[row, 1]) < 1e-5):
                        raise ValueError(f"Incorrect tilt on {name}, key {key}, row {row}")


def directional_fixture(folder):
    """A wide mechanical mascot, with no standard hair, ribbon, eyes or mouth layers."""
    size = (768, 512)
    avatar = Image.new("RGBA", size)
    parts, layers = {}, []
    for name, box, color, spec in [
        ("topwear", [320, 630, 680, 960], "#476278", dict(parent="body", physics="fixed")),
        ("face", [300, 270, 700, 710], "#a7bfac", dict(parent="auto", physics="fixed")),
        ("visor", [360, 390, 640, 510], "#283846", dict(parent="head", physics="fixed")),
        ("signal_vane", [72, 355, 323, 435], "#d5764d", dict(parent="head", physics="strand",
             pivot=[1, 0.5], tip=[0, 0.5], max_deg=6, cylindrical_turn="project")),
        ("crest", [530, 55, 610, 300], "#cfa94a", dict(parent="head", physics="strand",
             pivot=[0.5, 1], max_deg=7, cylindrical_turn="inherit")),
        ("pendant", [470, 753, 540, 885], "#cb6354", dict(parent="body", physics="swing",
             pivot=[0.5, 0], max_deg=4)),
    ]:
        x, y, r, b = [round(t*s/1000) for t,s in zip(box, size * 2)]
        layer = Image.new("RGBA", size)
        ImageDraw.Draw(layer).rounded_rectangle((x,y,r-1,b-1), radius=8, fill=color)
        avatar.alpha_composite(layer)
        parts[name] = layer
        layers.append(dict(name=name, box=box, mesh="dense" if spec["physics"]=="strand" else "auto",
                           reason="Mechanical mascot regression.", prompt="Isolate " + name, **spec))
    avatar.save(folder / "portrait.png")
    # No legacy per-layer settings are available, even for the head accessories.
    settings = read(ROOT / "rig.json")
    settings["physics"] = {}
    override = folder / "overrides.json"
    override.write_text(json.dumps(settings), encoding="utf-8")
    plan = dict(rationale="Bind only the movable parts of this mascot.", layers=layers)
    with mock_services(avatar, plan, parts):
        run("autorig.py", "--image", folder / "portrait.png", "--intent", "fixture goal",
            "--llm", "--nb3", "--ref", folder / "portrait.png", "--head-mode", "cylindrical-x",
            "--overrides", override, "--out", folder / "export")
    verify(folder, parts, False)
    out = folder / "export"
    report = read(out / "summary.json")
    diag = report["diagnostics"]
    assigned = diag["planned_physics"]
    if (set(assigned) != {"signal_vane", "crest", "pendant"}
            or assigned["crest"]["tip_uv"] != [0.5,0] or assigned["crest"]["tip_source"] != "inferred"
            or assigned["signal_vane"]["tip_uv"] != [0,0.5] or assigned["signal_vane"]["tip_source"] != "plan"):
        raise ValueError("Unexpected per-part decisions")
    runtime = out / "runtime_4k"
    refs = read(runtime / report["audit"]["manifest"])["FileReferences"]
    groups = read(runtime / refs["Physics"])["PhysicsSettings"]
    ids = {o["Destination"]["Id"] for g in groups for o in g["Output"]}
    for name, item in assigned.items():
        pid = item["parameter"]
        if pid not in ids or ((pid + "Tail") in ids) != (item["type"] == "strand"):
            raise ValueError(f"Wrong physics outputs for {name}")
    verify_tail_fit(out / "portrait.psd2live", "signal_vane", ("WarpTail_", "JointPlanned_", "WarpXPlanned_"))
    verify_tail_fit(out / "portrait.psd2live", "crest", ("WarpTail_", "JointPlanned_"))
    if sum(n.startswith("WarpXPlanned_") for n in diag["cylindrical_x_modules"]) != 1:
        raise ValueError("Only the vane requested a projected head turn")
    print("PASS: independent horizontal vane, upward crest and body pendant on a 768 x 512 mascot.")


def verify(folder, parts, detailed):
    export = folder / "export"
    qa = read(export / "qa_gate/QA_gate_report.json")
    report = read(export / "summary.json")
    runtime = export / "runtime_4k"
    audit, diag = report["audit"], report["diagnostics"]
    refs = read(runtime / audit["manifest"])["FileReferences"]
    checks = read(export / "SHA256SUMS.json")
    if not qa["gate_passed"] or [p["name"] for p in qa["layers"]] != list(parts):
        raise ValueError("Assembled PSD differs from the plan")
    with Image.open(folder / "portrait.png") as source, Image.open(export / "layers/rest.png") as rest:
        exact = source.tobytes() == rest.tobytes() and source.size == rest.size
    if not exact or qa["diff_metrics"]["global_mae"] != 0:
        raise ValueError("Synthetic layers did not reconstruct the exact rest pose")
    if not (export / "portrait.psd2live").stat().st_size or (runtime / refs["Moc"]).read_bytes()[:4] != b"MOC3":
        raise ValueError("Invalid project or MOC3")
    if not audit["vts_files_present"] or not checks or refs["Moc"] not in checks:
        raise ValueError("Incomplete runtime manifest")
    if detailed:
        fit = read(export / "layers/layer_fit.json")
        if fit["braid_left"]["shift"] != [-3, 2] or fit["scarf_tip"]["restored_pixels"] != 117:
            raise ValueError("Displaced braid or discolored scarf was not repaired")
        print("PASS: displaced braid corrected by (-3, +2) px and 117 discolored scarf pixels restored.")
        flow = read(folder / "fit/flow.json")
        if len(flow["fields"]) != 9 or not diag.get("head_flow_applied") or max(p["peak_px"] for p in flow["stats"].values()) < 1:
            raise ValueError("Missing nine-pose deformation")
        if diag["planned_parents"].get("scarf_tip") != "DeformBodyZBreath" or "face" not in diag["mesh_structure_refined"]:
            raise ValueError("Missing parent or mesh decision")
        settings = read(runtime / refs["Physics"])["PhysicsSettings"]
        outputs = {out["Destination"]["Id"] for group in settings for out in group["Output"]}
        scarf = diag["planned_physics"]["scarf_tip"]["parameter"]
        braid = diag["planned_physics"]["braid_left"]["parameter"]
        if not {scarf, braid, braid + "Tail"} <= outputs or scarf + "Tail" in outputs:
            raise ValueError("Exported physics does not match the swing and strand decisions")
        verify_tail_fit(export / "portrait.psd2live", "braid_left")
    for name, item in checks.items():
        data = (runtime / name).read_bytes()
        if len(data) != item["bytes"] or hashlib.sha256(data).hexdigest() != item["sha256"]:
            raise ValueError(f"Checksum mismatch: {name}")
    message = (
        f"PASS: {qa['canvas_size']}, mock vision plan, {len(parts)} mock NB3 responses, "
        f"{qa['layer_count']} PSD layers, MAE {qa['diff_metrics']['global_mae']}, real project and MOC3, "
        f"{audit['physics_setting_count']} physics groups, {len(checks)} verified runtime files."
    )
    print(message)
    if os.environ.get("GITHUB_ACTIONS") == "true":
        with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf8") as output:
            print("- " + message, file=output)


def verify_head_mode(folder, mode):
    target = folder / mode
    run("autorig.py", "--psd", folder / "export/layers/portrait.psd", "--head-mode", mode,
        "--ref", folder / "portrait.png", "--out", target)
    report = read(target / "summary.json")
    diag = report["diagnostics"]
    runtime = target / "runtime_4k"
    refs = read(runtime / report["audit"]["manifest"])["FileReferences"]
    if diag["head_mode"] != mode or diag.get("head_flow_applied") or diag.get("side60_err"):
        raise ValueError(f"Conflicting head motion in {mode}")
    layers = {layer["name"] for layer in read(target / "qa_gate/QA_gate_report.json")["layers"]}
    brows = [(s, inp) for s, inp in (("L", "BrowLeftY"), ("R", "BrowRightY"))
             if f"eyebrow-{s.lower()}" in layers]
    for suffix in ("gentle_sad", "pout_puff", "smile_crescent"):
        entry = next(x for x in refs["Expressions"] if x["File"].endswith(f".{suffix}.exp3.json"))
        params = read(runtime / entry["File"])["Parameters"]
        if not params or any(p["Blend"] != "Add" for p in params):
            raise ValueError(f"Non-additive {suffix}")
        if suffix in ("gentle_sad", "pout_puff"):
            expected = -1 if suffix == "gentle_sad" else 1
            forms = {p["Id"]: p["Value"] for p in params if p["Id"].startswith("ParamBrow")}
            if forms != {f"ParamBrow{s}Form": expected for s, _ in brows}:
                raise ValueError(f"Incorrect brow expression in {suffix}")
    mapping = read(runtime / report["audit"]["vtube_json"])["ParameterSettings"]
    tracking = sorted((m["Input"], m["OutputLive2D"]) for m in mapping if m["Input"].startswith("Brow"))
    if tracking != [(inp, f"ParamBrow{s}Y") for s, inp in brows]:
        raise ValueError(f"Incorrect brow tracking in {mode}: {tracking}")
    outputs = {m["OutputLive2D"] for m in mapping}
    turns, side = diag["parallax_9axis_modules"], diag["side60_modules"]
    if mode == "planar":
        if turns or side or outputs.intersection({"ParamAngleX", "ParamAngleY", "ParamAngleX2"}):
            raise ValueError("Planar inspection still drives head XY")
    elif mode == "cylindrical-x":
        required = {"WarpXFace", "WarpXEyes", "WarpX_bow_l", "WarpX_ribbon_l"}
        if turns or side or not required <= set(diag["cylindrical_x_modules"]):
            raise ValueError("Missing or conflicting cylindrical X warps")
        if "ParamAngleX" not in outputs or {"ParamAngleY", "ParamAngleX2"} & outputs:
            raise ValueError("Cylindrical mode needs isolated X control")
    elif mode == "spherical-xy":
        verify_brow_fit(target / "portrait.psd2live")
        required = {"WarpXYFace(4x6)", "WarpXYEyes(2x6)", "WarpXY_bow_l", "WarpXY_back_hair"}
        if turns or side or not required <= set(diag["spherical_xy_modules"]):
            raise ValueError("Missing or conflicting XY projection")
        if not {"ParamAngleX", "ParamAngleY"} <= outputs or "ParamAngleX2" in outputs:
            raise ValueError("Combined XY needs the two native head channels")
        if diag["segmented_gravity"].get("back hair") != "bound":
            raise ValueError("Back hair gravity missing")
    else:
        if not {"Warp9AxFaceJaw", "Warp9AxEyes", "Warp9Ax_bow_l"} <= set(turns):
            raise ValueError("Missing face, eye or ornament turn")
        if "WarpX2_bow_l" not in side or "ParamAngleX2" not in outputs or len(diag["brow_opacity"]) != 2:
            raise ValueError("Incomplete extra turn or missing brow keys")
    count = len(turns) + len(diag.get("cylindrical_x_modules", []))
    count += len(diag.get("spherical_xy_modules", []))
    print(f"PASS: {mode}, {count} turn warps, additive expressions and VTS mapping.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    keep = parser.add_mutually_exclusive_group()
    keep.add_argument("--mascot-out", type=Path, help="Only build the six-layer fixture and keep it in a fresh directory")
    keep.add_argument("--portrait-out", type=Path, help="Build and keep a 45-layer spherical XY test portrait")
    options = parser.parse_args()
    if options.portrait_out:
        folder = options.portrait_out.resolve()
        folder.mkdir(parents=True, exist_ok=False)
        avatar, plan, parts = fixture(folder, True)
        with mock_services(avatar, plan, parts):
            run("autorig.py", "--image", folder / "portrait.png", "--intent", "fixture goal", "--llm",
                "--nb3", "--ref", folder / "portrait.png", "--stop-after", "psd", "--out", folder / "export")
        verify_head_mode(folder, "spherical-xy")
        sys.exit(0)
    if options.mascot_out:
        options.mascot_out.mkdir(parents=True, exist_ok=False)
        directional_fixture(options.mascot_out.resolve())
        sys.exit(0)
    with tempfile.TemporaryDirectory(prefix="autorig-mechanical-") as tmp:
        directional_fixture(Path(tmp))
    for detailed in (False, True):
        with tempfile.TemporaryDirectory(prefix="autorig-check-") as tmp:
            folder = Path(tmp)
            avatar, plan, parts = fixture(folder, detailed)
            extra = []
            if detailed:
                run("fit_grid.py", "--grid", folder / "poses.png", "--size", str(avatar.width), "--out", folder / "fit")
                extra = ["--flow", folder / "fit/flow.json"]
            with mock_services(avatar, plan, parts):
                run("autorig.py", "--image", folder / "portrait.png", "--intent", "fixture goal", "--llm",
                    "--nb3", "--ref", folder / "portrait.png", "--out", folder / "export", *extra)
            verify(folder, parts, detailed)
            verify_head_mode(folder, "parallax" if detailed else "planar")
            if detailed:
                verify_head_mode(folder, "cylindrical-x")
                verify_head_mode(folder, "spherical-xy")
