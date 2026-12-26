"""Build a layered illustration loop or a Live2D character rig from an image or PSD."""

from itertools import product
from pathlib import Path
import argparse
import hashlib
import json
import os

import numpy as np
from PIL import Image

from editor import editor_path, inspect_all, isolated_editor, perform, tool
from head_motion import Parallax, neutral_keys, select_mode
from cylindrical_x_rig import apply_cylindrical_x_rig
from spherical_xy_rig import apply_spherical_xy_rig, merge_settings
import hair_gravity
from strand_rig import infer_tip, tail_operations, vertical_tail_operations
import rig_plan
from qa import run_qa_gate

HERE = Path(__file__).resolve().parent
X, Y, Z = "ParamAngleX", "ParamAngleY", "ParamAngleZ"
BX, BZ = "ParamBodyAngleX", "ParamBodyAngleZ"
OPEN, FORM = "ParamMouthOpenY", "ParamMouthForm"


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def get_mesh_bounds(r, mesh_id: str) -> tuple[float, float, float, float]:
    """Read [left, top, right, bottom] in mesh rest space, relative to its current parent."""
    topo = tool(r, "mesh_get_topology", target=f"mesh:{mesh_id}", limit=64)["data"]
    l, t, rr, b = topo["bounds"]
    return float(l), float(t), float(rr), float(b)


def solve_auto_pivots(qa_layers: list[dict], canvas_w: float, canvas_h: float) -> dict[str, list[float]]:
    """Character-agnostic anatomical pivot solver derived strictly from exact PSD canvas-pixel bboxes."""
    bounds: dict[str, tuple[float, float, float, float]] = {}
    for item in qa_layers:
        nm = item["name"]
        l, t, rr, b = item["bbox"]
        bounds[nm] = (float(l), float(t), float(rr), float(b))

    pivots: dict[str, list[float]] = {}

    # 1. Spine pivot: bottom-center of topwear (or bottom-center of canvas)
    if "topwear" in bounds:
        l, t, rr, b = bounds["topwear"]
        pivots["JointSpine"] = [round((l + rr) * 0.5, 1), round(b, 1)]
    else:
        pivots["JointSpine"] = [round(canvas_w * 0.5, 1), round(canvas_h * 0.95, 1)]

    # 2. Neck pivot: bottom-center of neckwear (or neck)
    if "neckwear" in bounds:
        l, t, rr, b = bounds["neckwear"]
        pivots["JointNeck"] = [round((l + rr) * 0.5, 1), round(b, 1)]
    elif "neck" in bounds:
        l, t, rr, b = bounds["neck"]
        pivots["JointNeck"] = [round((l + rr) * 0.5, 1), round(t + (b - t) * 0.72, 1)]

    # 3. Shoulders: inner-top seam of jacket_l / jacket_r
    if "jacket_l" in bounds:
        l, t, rr, b = bounds["jacket_l"]
        pivots["JointShoulderL"] = [round(rr - (rr - l) * 0.15, 1), round(t + (b - t) * 0.18, 1)]
    if "jacket_r" in bounds:
        l, t, rr, b = bounds["jacket_r"]
        pivots["JointShoulderR"] = [round(l + (rr - l) * 0.15, 1), round(t + (b - t) * 0.18, 1)]

    # 4. Tie knot: top-center of tie
    if "tie" in bounds:
        l, t, rr, b = bounds["tie"]
        pivots["JointTie"] = [round((l + rr) * 0.5, 1), round(t + (b - t) * 0.18, 1)]

    # 5. Ahoge root: bottom-center of ahoge
    if "ahoge" in bounds:
        l, t, rr, b = bounds["ahoge"]
        pivots["JointAhoge"] = [round(l + (rr - l) * 0.35, 1), round(b - (b - t) * 0.08, 1)]

    # 6. Wing bows: inner edge center (facing head)
    if "bow_l" in bounds:
        l, t, rr, b = bounds["bow_l"]
        pivots["JointBowL"] = [round(rr - (rr - l) * 0.12, 1), round(t + (b - t) * 0.35, 1)]
    if "bow_r" in bounds:
        l, t, rr, b = bounds["bow_r"]
        pivots["JointBowR"] = [round(l + (rr - l) * 0.12, 1), round(t + (b - t) * 0.35, 1)]

    # 7. Ribbons: top-center anchor
    for side, nm, jid in [("L", "ribbon_l", "JointRibbonL"), ("R", "ribbon_r", "JointRibbonR")]:
        if nm in bounds:
            l, t, rr, b = bounds[nm]
            pivots[jid] = [round((l + rr) * 0.5, 1), round(t + (b - t) * 0.06, 1)]

    # 8. Twintails: top-inner hair tie root
    if "twintail_l" in bounds:
        l, t, rr, b = bounds["twintail_l"]
        pivots["JointTwintailL"] = [round(rr - (rr - l) * 0.08, 1), round(t + (b - t) * 0.05, 1)]
    if "twintail_r" in bounds:
        l, t, rr, b = bounds["twintail_r"]
        pivots["JointTwintailR"] = [round(l + (rr - l) * 0.08, 1), round(t + (b - t) * 0.05, 1)]

    # 9. Generic Back Hair + Multi-Strand Hair Sheets (side locks, bangs, inner back strands)
    if "back hair" in bounds:
        l, t, rr, b = bounds["back hair"]
        pivots["JointBackHair"] = [round((l + rr) * 0.5, 1), round(t + (b - t) * 0.12, 1)]
    for nm, jid in [
        ("side_hair_l", "JointSideHairL"),
        ("side_hair_r", "JointSideHairR"),
        ("bang_l", "JointBangL"),
        ("bang_c", "JointBangC"),
        ("bang_r", "JointBangR"),
        ("back_strand_l", "JointBackStrandL"),
        ("back_strand_r", "JointBackStrandR"),
    ]:
        if nm in bounds:
            l, t, rr, b = bounds[nm]
            pivots[jid] = [round((l + rr) * 0.5, 1), round(t + (b - t) * 0.06, 1)]

    # 10. Generic Ears (auto-detects top-of-head animal ears like fox/cat ears vs human side ears)
    face_cy = ((bounds["face"][1] + bounds["face"][3]) * 0.5) if "face" in bounds else canvas_h * 0.5
    if "ears-l" in bounds:
        l, t, rr, b = bounds["ears-l"]
        if (t + b) * 0.5 < face_cy - (b - t) * 0.25:
            pivots["JointEarL"] = [round((l + rr) * 0.5, 1), round(b - (b - t) * 0.12, 1)]
        else:
            pivots["JointEarL"] = [round(l + (rr - l) * 0.15, 1), round((t + b) * 0.5, 1)]
    if "ears-r" in bounds:
        l, t, rr, b = bounds["ears-r"]
        if (t + b) * 0.5 < face_cy - (b - t) * 0.25:
            pivots["JointEarR"] = [round((l + rr) * 0.5, 1), round(b - (b - t) * 0.12, 1)]
        else:
            pivots["JointEarR"] = [round(rr - (rr - l) * 0.15, 1), round((t + b) * 0.5, 1)]

    return pivots


def build_segments(cfg: dict) -> list[dict]:
    segs = []
    for ln, mob, dly, acc in zip(cfg["length"], cfg["mobility"], cfg["delay"], cfg["accel"]):
        segs.append({"length": ln, "mobility": mob, "delay": dly, "acceleration": acc})
    return segs


def apply_flow_warp_keys(
    r, warp_id: str, flow_data: dict, canvas_w: float, canvas_h: float, scale: float = 1.0
) -> bool:
    """Dynamically apply all flow.json keys (supports both legacy Y=±20 and full Y=±30 grids)."""
    target = "warp:" + warp_id
    entries = []
    for entry in flow_data.get("fields", {}).values():
        k = {ax: float(val) for ax, val in entry["key"].items()}
        entries.append((k, np.array(entry["displacement_px"], dtype=float)))
    perform(r, "keyform_apply", changes=[dict(op="seed", target=target, key=k) for k, _ in entries])
    safe_all = True
    for k, grid in entries:
        if not any(abs(v) > 1e-6 for v in k.values()):
            continue
        g = grid * scale
        ops = []
        idx = 0
        for row in range(g.shape[0]):
            for col in range(g.shape[1]):
                dx, dy = float(g[row, col, 0]) / canvas_w, float(g[row, col, 1]) / canvas_h
                if abs(dx) + abs(dy) > 1e-5:
                    ops.append(dict(type="translate", delta=[dx, dy], selection={"indices": [idx]}))
                idx += 1
        for j in range(0, len(ops), 16):
            res = perform(r, "rig_deform", changes=[dict(target=target, key=k, operations=ops[j : j + 16])])
            diag = res.get("data", {}).get("geometry_diagnostics", {})
            if diag and not diag.get("safe", True):
                safe_all = False
    return safe_all


def union_bbox(qa_bboxes: dict, names: list[str], pad: float = 28.0) -> dict | None:
    boxes = [qa_bboxes[n] for n in names if n in qa_bboxes]
    if not boxes:
        return None
    l = min(b[0] for b in boxes) - pad
    t = min(b[1] for b in boxes) - pad
    rr = max(b[2] for b in boxes) + pad
    bb = max(b[3] for b in boxes) + pad
    return dict(x=round(l, 1), y=round(t, 1), w=round(max(24.0, rr - l), 1), h=round(max(24.0, bb - t), 1))


def apply_2x2_9axis_warp(
    r,
    warp_id: str,
    deformer_id: str | None,
    bounds: dict,
    fn_params,
    meshes: list[str] | None = None,
    need_rot_anchor: bool = True,
    extra_turn: bool = False,
    frame: str = "legacy",
) -> bool:
    """Build a 2x2 warp and report the editor's geometry diagnostics."""
    if frame == "local":
        # The new rotation parent has its own local coordinates. A canvas-space
        # offset here turns foreshortening into a one-sided translation.
        bounds = dict(bounds, x=-bounds["w"] / 2, y=-bounds["h"] / 2)
    if need_rot_anchor:
        aid = f"Anchor_{warp_id}"
        origin = [0.0, 0.0] if frame != "legacy" else [
            round(bounds["x"] + bounds["w"] * 0.5, 1), round(bounds["y"] + bounds["h"] * 0.5, 1)
        ]
        if meshes:
            perform(
                r,
                "canvas_rotation",
                id=aid,
                name=aid,
                meshes=meshes,
                add_to="parent_of_selected",
                origin=origin,
                angle=0.0,
            )
        else:
            perform(
                r,
                "canvas_rotation",
                id=aid,
                name=aid,
                meshes=[],
                deformer_id=deformer_id,
                add_to="parent_of_deformer",
                origin=origin,
                angle=0.0,
            )
    if meshes:
        perform(
            r,
            "canvas_warp",
            id=warp_id,
            name=warp_id,
            meshes=meshes,
            add_to="parent_of_selected",
            bounds=bounds,
            rows=2,
            columns=2,
        )
    else:
        perform(
            r,
            "canvas_warp",
            id=warp_id,
            name=warp_id,
            meshes=[],
            deformer_id=deformer_id,
            add_to="parent_of_deformer",
            bounds=bounds,
            rows=2,
            columns=2,
        )
    wt = f"warp:{warp_id}"
    keys = [{X: ax, Y: ay} for ay in (-30.0, 0.0, 30.0) for ax in (-30.0, 0.0, 30.0)]
    if extra_turn:
        keys = [{"ParamAngleX2": ax} for ax in (-30.0, 0.0, 30.0)]
    perform(r, "keyform_apply", changes=[dict(op="seed", target=wt, key=k) for k in keys])
    bw, bh = float(bounds["w"]), float(bounds["h"])
    safe_all = True
    for k in keys:
        ax, ay = (k["ParamAngleX2"], 0) if extra_turn else (k[X], k[Y])
        if abs(ax) < 1e-6 and abs(ay) < 1e-6:
            continue
        nx, ny = ax / 30.0, ay / 30.0
        dx_px, dy_px, sx_l, sx_r, sy_t, sy_b, tilt_px = fn_params(nx, ny)
        ops = []
        for row in range(3):
            for col in range(3):
                du_s = 0.5 * (1.0 - sx_l) if col == 0 else (-0.5 * (1.0 - sx_r) if col == 2 else 0.0)
                dv_s = 0.5 * (1.0 - sy_t) if row == 0 else (-0.5 * (1.0 - sy_b) if row == 2 else 0.0)
                dv_tilt = (-tilt_px if col == 0 else (tilt_px if col == 2 else 0.0)) / bh
                du = du_s + dx_px / bw
                dv = dv_s + dy_px / bh + dv_tilt
                if abs(du) + abs(dv) > 1e-5:
                    ops.append(
                        dict(
                            type="translate",
                            delta=[round(du, 6), round(dv, 6)],
                            selection={"indices": [row * 3 + col]},
                        )
                    )
        if ops:
            res = perform(r, "rig_deform", changes=[dict(target=wt, key=k, operations=ops)])
            diag = res.get("data", {}).get("geometry_diagnostics", {})
            if diag and not diag.get("safe", True):
                safe_all = False
    return safe_all


def apply_depth_face(r, depth, boxes, meshes, targets, turns, sides, side_turn, cheek_control):
    """Build facial planes independently of optional expression controls."""
    if "warp:DeformFaceContour" not in targets:
        raise ValueError("The editor did not import a face contour for parallax")
    bounds = union_bbox(boxes, ["face"], pad=36)
    if side_turn or cheek_control:
        bounds.update(x=-bounds["w"] / 2, y=-bounds["h"] / 2)
    parent = dict(meshes=[], deformer_id="DeformFaceContour", add_to="parent_of_deformer")
    perform(r, "canvas_rotation", id="Anchor_FaceJaw", name="Anchor_FaceJaw",
            origin=[0, 0], angle=0, **parent)
    perform(r, "canvas_warp", id="Warp9AxFaceJaw", name="Warp9AxFaceJaw",
            bounds=bounds, rows=4, columns=4, **parent)
    keys = [{X: x, Y: y} for x, y in product((-30, 0, 30), repeat=2)]
    target = "warp:Warp9AxFaceJaw"
    perform(r, "keyform_apply", changes=[dict(op="seed", target=target, key=k) for k in keys])
    for key in keys:
        if key[X] or key[Y]:
            ops = depth.jaw(bounds, key[X] / 30, key[Y] / 30)
            for start in range(0, len(ops), 16):
                result = perform(r, "rig_deform", changes=[dict(target=target, key=key, operations=ops[start:start+16])])
                if not result.get("data", {}).get("geometry_diagnostics", {}).get("safe", True):
                    raise ValueError(f"Unsafe jaw geometry at {key}")
    turns.append("Warp9AxFaceJaw")
    eyes = [f"{part}-{side}" for part in ("eyewhite", "eyelash", "irides", "lower_lash", "smile_lash")
            for side in ("l", "r")]
    for suffix, plane, deformer, layers, pad in [
        ("Face", "face", "DeformFaceContour", ["face"], 36),
        ("Eyes", "eyes", "DeformEyes", eyes, 36),
        ("Brows", "eyes", "DeformBrows", ["eyebrow-l", "eyebrow-r"], 28),
        ("Nose", "nose", None, ["nose"], 28),
        ("Mouth", "mouth", "DeformMouthShapeBoth", ["mouth", "lip_closed"], 32),
        ("FrontHair", "front_hair", "DeformHairFrontPhysics", ["front hair"], 32),
    ]:
        box = union_bbox(boxes, layers, pad=pad)
        if not box or (deformer and f"warp:{deformer}" not in targets):
            continue
        mids = None if deformer else [meshes["nose"]]
        for extra, prefix, log in [(False, "Warp9Ax", turns), (True, "WarpX2", sides)]:
            if (extra and not side_turn) or (not extra and plane == "face"):
                continue
            wid = prefix + suffix
            if not apply_2x2_9axis_warp(r, wid, deformer, box, depth.feature(plane, extra),
                                        meshes=mids, extra_turn=extra, frame="local" if side_turn else "portrait"):
                raise ValueError(f"Unsafe parallax geometry in {wid}")
            log.append(wid)


def run_pipeline(psd_path, out_dir, overrides_path, flow_path=None, ref_path=None, head_mode=None):
    psd_path = psd_path.resolve(strict=True)
    out_dir = out_dir.resolve()
    model_dir = out_dir / "runtime_4k"
    if model_dir.exists() or (out_dir / (psd_path.stem + ".psd2live")).exists():
        raise FileExistsError(f"Choose a fresh output directory: {out_dir}")
    if ref_path is not None:
        ref_path = ref_path.resolve(strict=True)
    overrides = json.loads(overrides_path.read_text(encoding="utf-8-sig"))
    mode = select_mode(overrides, flow_path, head_mode)
    planar = mode == "planar"
    cylindrical = mode == "cylindrical-x"
    spherical = mode == "spherical-xy"
    if spherical:
        # Shared XY defaults live separately so older override files remain valid.
        defaults = json.loads((HERE / "spherical_xy.json").read_text(encoding="utf-8"))
        overrides = merge_settings(defaults, overrides)
    lock_xy = mode in ("parallax", "planar", "cylindrical-x", "spherical-xy")
    enable_p9 = mode == "parallax" or (mode == "flow" and overrides.get("enable_9axis_parallax", False))
    side_turn = mode in ("parallax", "flow") and overrides.get("enable_side60", True)
    brow_alpha = float(overrides.get("brow_over_bangs_opacity", 0.72)) if overrides.get(
        "translucent_brows_over_bangs", False
    ) else 1.0
    if not 0 <= brow_alpha <= 1:
        raise ValueError("brow_over_bangs_opacity must be between 0 and 1")
    print("[1/3] Checking PSD layers and metadata")
    qa_report = run_qa_gate(psd_path, out_dir / "qa_gate", ref_path)
    if not qa_report["gate_passed"]:
        raise ValueError("PSD quality check failed. See qa_gate/QA_gate_report.json")
    canvas_w, canvas_h = qa_report["canvas_size"]
    planned = rig_plan.load_rig_plan(psd_path, qa_report["layers"])
    qa_bboxes = {it["name"]: [float(v) for v in it["bbox"]] for it in qa_report["layers"]}
    if spherical and "face" not in qa_bboxes:
        raise ValueError("spherical-xy needs a face layer")
    px = overrides.get("parallax_9axis", {})
    depth = Parallax(qa_bboxes.get("face"), px) if mode == "parallax" else None
    if flow_path is not None:
        flow_path = flow_path.resolve(strict=True)
        data = json.loads(flow_path.read_text(encoding="utf-8"))
        fields = data.get("fields", {})
        if data.get("canvas_size") != canvas_w or canvas_h != canvas_w:
            raise ValueError("Fit the grid at the same square resolution as the PSD")
        if len(fields) != 9:
            raise ValueError("Expected nine head poses")
        for field in fields.values():
            offsets = np.asarray(field["displacement_px"], dtype=float)
            if offsets.shape != (9, 9, 2) or not np.isfinite(offsets).all() or not field["lattice"]["safe"]:
                raise ValueError("Invalid or folded 8 x 8 head grid")

    # 2. Stage 2: Automatic pivots, bindings and physics
    print(f"[2/3] Running Auto-Pivot Solver & Unified Skeleton Rig ({canvas_w}x{canvas_h})...")
    diagnostics = {"psd": str(psd_path), "canvas_size": [canvas_w, canvas_h], "head_mode": mode}

    with isolated_editor() as r:
        perform(r, "project_import_psd", path=str(psd_path))
        if overrides.get("high_density_mesh", False):
            m_spacing = int(overrides.get("mesh_spacing", 16))
            perform(r, "settings_update", changes={"meshSpacing": m_spacing})
            diagnostics["mesh_spacing"] = m_spacing
        objs = inspect_all(r, "objects")
        by_name = {o["name"]: o["target"].split(":")[1] for o in objs if o["target"].startswith("mesh:")}
        obj_targets = {o["target"] for o in objs}
        diagnostics["imported_meshes"] = len(by_name)

        dense = [name for name, item in planned.items() if item["mesh"] == "dense"]
        if dense or overrides.get("high_density_mesh", False):
            refined = []
            targets = dense if planned else (
                "face",
                "mouth",
                "eyelash-l",
                "eyelash-r",
                "smile_lash-l",
                "smile_lash-r",
                "side_hair_l",
                "side_hair_r",
                "twintail_l",
                "twintail_r",
            )
            for rnm in targets:
                if rnm in by_name:
                    try:
                        perform(
                            r,
                            "layer_mesh_structure",
                            target=f"mesh:{by_name[rnm]}",
                            settings={
                                "fill": True,
                                "near_density": 0.65,
                                "far_density": 0.65,
                                "sensitivity": 0.65,
                                "max_vertices": 4000,
                            },
                        )
                        refined.append(rnm)
                    except Exception as exc:
                        if rnm in dense:
                            raise RuntimeError(f"Cannot refine planned mesh {rnm!r}: {exc}") from exc
                        diagnostics.setdefault("warnings", []).append(str(exc)[:240])
            diagnostics["mesh_structure_refined"] = refined

        # Compute all anatomical pivots dynamically from exact PSD canvas-pixel bboxes
        pivots = solve_auto_pivots(qa_report["layers"], canvas_w, canvas_h)
        diagnostics["auto_pivots"] = pivots

        # 2a. Semantic parent bindings (only binds layers actually present in this character's PSD)
        bind_edits = []
        if "headwear" in by_name and "warp:DeformHairFrontPhysics" in obj_targets:
            bind_edits.append(
                dict(
                    action="bind",
                    kind="mesh",
                    id=by_name["headwear"],
                    parent_id="DeformHairFrontPhysics",
                    space="canvas",
                )
            )
        if "lip_closed" in by_name and "warp:DeformMouthShapeBoth" in obj_targets:
            bind_edits.append(
                dict(
                    action="bind",
                    kind="mesh",
                    id=by_name["lip_closed"],
                    parent_id="DeformMouthShapeBoth",
                    space="canvas",
                )
            )
        for nm in ("smile_lash-l", "smile_lash-r"):
            if nm in by_name and "warp:DeformEyes" in obj_targets:
                bind_edits.append(
                    dict(action="bind", kind="mesh", id=by_name[nm], parent_id="DeformEyes", space="canvas")
                )
        for side, nm in (("L", "lower_lash-l"), ("R", "lower_lash-r")):
            if nm in by_name and f"warp:DeformEyeShape{side}" in obj_targets:
                bind_edits.append(
                    dict(
                        action="bind",
                        kind="mesh",
                        id=by_name[nm],
                        parent_id=f"DeformEyeShape{side}",
                        space="canvas",
                    )
                )
        front_strand_names = ("side_hair_l", "side_hair_r", "bang_l", "bang_c", "bang_r")
        front_parent = (
            "DeformHairFrontPhysics"
            if (
                overrides.get("bind_front_strands_to_front_hair", False)
                and "warp:DeformHairFrontPhysics" in obj_targets
            )
            else "DeformHeadContainer"
        )
        crown_cfg = overrides.get("spherical_xy", {}).get("crown", {}) if spherical else {}
        if "warp:DeformHeadContainer" in obj_targets:
            # The stock pendulum moves the entire cap independently of the split
            # bangs. Keep the roots on the head and reuse its signal below.
            for nm in ("front hair", "back hair"):
                if (
                    crown_cfg.get("root_lock")
                    and nm in by_name
                    and planned.get(nm, {}).get("parent", "auto") == "auto"
                ):
                    bind_edits.append(
                        dict(
                            action="bind",
                            kind="mesh",
                            id=by_name[nm],
                            parent_id="DeformHeadContainer",
                            space="canvas",
                        )
                    )
            for nm in (
                "bow_l",
                "bow_r",
                "ribbon_l",
                "ribbon_r",
                "twintail_l",
                "twintail_r",
                "ahoge",
                "ears-l",
                "ears-r",
                "back_strand_l",
                "back_strand_r",
            ):
                if nm in by_name:
                    bind_edits.append(
                        dict(
                            action="bind",
                            kind="mesh",
                            id=by_name[nm],
                            parent_id="DeformHeadContainer",
                            space="canvas",
                        )
                    )
            for nm in front_strand_names:
                if nm in by_name:
                    bind_edits.append(
                        dict(action="bind", kind="mesh", id=by_name[nm], parent_id=front_parent, space="canvas")
                    )
        if "warp:DeformBodyZBreath" in obj_targets:
            for nm in ("tie", "jacket_l", "jacket_r"):
                if nm in by_name:
                    bind_edits.append(
                        dict(
                            action="bind",
                            kind="mesh",
                            id=by_name[nm],
                            parent_id="DeformBodyZBreath",
                            space="canvas",
                        )
                    )
        diagnostics["planned_parents"] = rig_plan.apply_parents(planned, by_name, obj_targets, bind_edits)
        if bind_edits:
            perform(r, "object_edit_appearance", edits=bind_edits)
        diagnostics["bound_count"] = len(bind_edits)

        # Apply opacity at every authored key so a raised brow keeps its transparency.
        diagnostics["brow_opacity"] = {}
        for brow_nm in ("eyebrow-l", "eyebrow-r"):
            if brow_nm in by_name:
                target = f"mesh:{by_name[brow_nm]}"
                try:
                    perform(r, "layer_draw_order", target=target, order=880)
                    if brow_alpha < 1:
                        axes = tool(r, "workspace_inspect", scope="objects", target=target)["data"].get("axes", {})
                        perform(r, "keyform_apply", changes=[
                            dict(op="set", target=target, key=dict(zip(axes, vals)), channels={"opacity": brow_alpha})
                            for vals in product(*axes.values())
                        ])
                        diagnostics["brow_opacity"][brow_nm] = brow_alpha
                except Exception as exc:
                    diagnostics.setdefault("warnings", []).append(f"{brow_nm}: {exc}"[:240])

        # 2b. Anchor eyes, brows, mouth & nose strictly onto the face deformer (and optionally lock native face contour
        #     when the head is already driven by a full-amplitude optical-flow warp).
        anchored = []
        if lock_xy or overrides.get("anchor_features_to_face_skin", True):
            lock_targets = []
            if lock_xy or overrides.get("lock_native_face_nine_pose", True):
                lock_targets += ["warp:DeformFaceNinePose", "warp:DeformFaceContour"]
            if lock_xy:
                lock_targets += [
                    "warp:DeformHeadContainer", "warp:DeformIrisPreserveL", "warp:DeformIrisPreserveR",
                    "warp:DeformEarOcclusionL", "warp:DeformEarOcclusionR",
                    "warp:DeformHairFrontFollow", "warp:DeformHairBackFollow",
                ]
            lock_targets += [
                "warp:DeformEyeShapeL",
                "warp:DeformEyeShapeR",
                "warp:DeformBrowShapeL",
                "warp:DeformBrowShapeR",
                "warp:DeformMouthShapeBoth",
                "warp:DeformNoseShapeBoth",
            ]
            for fw in lock_targets:
                if fw in obj_targets:
                    axes = tool(r, "workspace_inspect", scope="objects", target=fw)["data"].get("axes", {})
                    if axes:
                        changes = neutral_keys(fw, axes, lock_xy, overrides.get("enable_gravity_hair", True))
                        if changes:
                            perform(r, "keyform_apply", changes=changes)
                            anchored.append(fw)
        diagnostics["face_anchored_features"] = anchored

        # 2c. Optional 3x3 optical-flow 8x8 warp head turn (when --flow is provided)
        if flow_path and "warp:DeformHeadContainer" not in obj_targets:
            raise ValueError("The editor did not create DeformHeadContainer for this PSD")
        if flow_path:
            flow_data = json.loads(flow_path.read_text(encoding="utf-8"))
            perform(
                r,
                "canvas_warp",
                id="CP1_HeadBase",
                name="CP1_HeadBase",
                meshes=[],
                deformer_id="DeformHeadContainer",
                add_to="parent_of_deformer",
                bounds=dict(x=0, y=0, w=canvas_w, h=canvas_h),
                rows=8,
                columns=8,
            )
            diagnostics["head_flow_applied"] = apply_flow_warp_keys(
                r,
                "CP1_HeadBase",
                flow_data,
                canvas_w,
                canvas_h,
                scale=float(overrides.get("head_flow_scale", 0.90)),
            )

        # 2d. Multi-phoneme mouth system (works with OR without lip_closed)
        mouth_keys = [{OPEN: o, FORM: f} for o in (0.0, 0.25, 0.6, 1.0) for f in (-1.0, 0.0, 1.0)]
        mouth_targets = [o["target"] for o in objs if o["target"].startswith("mesh:ArtMeshMouth")]
        if spherical and "mesh:ArtMeshMouth" in obj_targets:
            # The generated contour meshes reverse winding on some mouth forms.
            # Keep the actual mouth art. Only replace the editor's procedural outlines.
            if "lip_closed" in by_name:
                mouth_keys = [
                    {OPEN: o, FORM: f}
                    for o in (0.0, 0.055, 0.12, 0.35, 0.5, 0.65, 1.0)
                    for f in (-1.0, 0.0, 1.0)
                ]
            outlines = [t for t in mouth_targets if t.startswith("mesh:ArtMeshMouth_lip_")]
            diagnostics["suppressed_auto_lip_meshes"] = outlines
            for t in outlines:
                axes = tool(r, "workspace_inspect", scope="objects", target=t)["data"].get("axes", {})
                keys = [dict(zip(axes, v)) for v in product(*axes.values())] if axes else mouth_keys
                if not axes:
                    perform(r, "keyform_apply", changes=[dict(op="seed", target=t, key=k) for k in keys])
                perform(
                    r,
                    "keyform_apply",
                    changes=[dict(op="set", target=t, key=k, channels={"opacity": 0.0}) for k in keys],
                )
            mouth_targets = [t for t in mouth_targets if t not in outlines]
        if "lip_closed" in by_name:
            for mt in mouth_targets:
                perform(r, "keyform_apply", changes=[dict(op="seed", target=mt, key=k) for k in mouth_keys])
                perform(
                    r,
                    "keyform_apply",
                    changes=[
                        dict(op="set", target=mt, key=k, channels={"opacity": 0.0 if k[OPEN] <= 0.01 else 1.0})
                        for k in mouth_keys
                    ],
                )
            lt = "mesh:" + by_name["lip_closed"]
            perform(r, "keyform_apply", changes=[dict(op="seed", target=lt, key=k) for k in mouth_keys])
            perform(
                r,
                "keyform_apply",
                changes=[
                    dict(op="set", target=lt, key=k, channels={"opacity": 1.0 if k[OPEN] <= 0.01 else 0.0})
                    for k in mouth_keys
                ],
            )
            ll, lt_y, lr, lb = get_mesh_bounds(r, by_name["lip_closed"])
            pad = max(20.0, (lr - ll) * 0.4)
            perform(
                r,
                "canvas_warp",
                id="CP2_ClosedLipWarp",
                name="CP2_ClosedLipWarp",
                meshes=[by_name["lip_closed"]],
                add_to="parent_of_selected",
                bounds=dict(x=ll - pad, y=lt_y - pad, w=(lr - ll) + 2 * pad, h=(lb - lt_y) + 2 * pad),
                rows=2,
                columns=4,
            )
            form_keys = [{FORM: f} for f in (-1.0, 0.0, 1.0)]
            perform(
                r,
                "keyform_apply",
                changes=[dict(op="seed", target="warp:CP2_ClosedLipWarp", key=k) for k in form_keys],
            )
            for f in (-1.0, 1.0):
                ops = [
                    dict(type="scale", pivot=[0.5, 0.5], factors=[1.0 + 0.14 * f, 1.0]),
                    dict(type="translate", delta=[0.0, -0.09 * f], selection={"indices": [0, 5, 10, 4, 9, 14]}),
                ]
                perform(
                    r,
                    "rig_deform",
                    changes=[dict(target="warp:CP2_ClosedLipWarp", key={FORM: f}, operations=ops)],
                )

        if "mesh:ArtMeshMouth" in mouth_targets:
            for k in mouth_keys:
                o, f = k[OPEN], k[FORM]
                if o <= 0.01:
                    continue
                sx = (0.95 + 0.35 * o) * (0.68 if f < 0 else (1.28 if f > 0 else 1.15))
                sy = (0.70 + 0.90 * o) * (1.10 if f < 0 else (0.86 if f > 0 else 1.15))
                try:
                    operations = [dict(type="scale", pivot=[0.5, 0.45], factors=[sx, sy])]
                    if spherical and "lip_closed" in by_name and o < 0.35:
                        operations.append(dict(type="translate", delta=[0.0, -0.34 * (1.0 - o / 0.35)]))
                    perform(
                        r,
                        "rig_deform",
                        changes=[
                            dict(
                                target="mesh:ArtMeshMouth",
                                key=k,
                                operations=operations,
                            )
                        ],
                    )
                except Exception as exc:
                    if spherical:
                        raise RuntimeError(f"Invalid mouth key {k}") from exc
                    diagnostics.setdefault("warnings", []).append(str(exc)[:240])
            if spherical and "lip_closed" in by_name and "mesh:ArtMeshMouth" in obj_targets:
                # At rest the separate lip drawing is visible. Keep the hidden
                # mouth on its first valid geometry instead of scaling a collapsed mesh.
                perform(
                    r,
                    "keyform_apply",
                    changes=[
                        {
                            "op": "copy",
                            "target": "mesh:ArtMeshMouth",
                            "channels": ["geometry"],
                            "key": {OPEN: 0.0, FORM: f},
                            "from": {OPEN: 0.055, FORM: f},
                        }
                        for f in (-1.0, 0.0, 1.0)
                    ],
                )

        # 2e. Eye blink lower-lash sync, smile-eye crescent switch, & eyewhite/irides clean hide at Open=0
        existing_params = {p["id"] for p in inspect_all(r, "parameters")}

        def ensure_param(pid: str, mn: float, mx: float, default: float = 0.0):
            if pid not in existing_params:
                perform(r, "parameter_create", parameter_id=pid, name=pid, min=mn, max=mx, default=default)
                existing_params.add(pid)

        for side in ("L", "R"):
            sp, op_param = f"ParamEye{side}Smile", f"ParamEye{side}Open"
            ensure_param(sp, 0.0, 1.0, 0.0)
            ll_name = f"lower_lash-{side.lower()}"
            if ll_name in by_name:
                ll_t = "mesh:" + by_name[ll_name]
                perform(
                    r,
                    "keyform_apply",
                    changes=[dict(op="seed", target=ll_t, key={op_param: v}) for v in (0.0, 0.25, 0.5, 1.0)],
                )
                perform(
                    r,
                    "keyform_apply",
                    changes=[
                        dict(op="set", target=ll_t, key={op_param: 0.0}, channels={"opacity": 0.0}),
                        dict(op="set", target=ll_t, key={op_param: 0.25}, channels={"opacity": 0.45}),
                        dict(op="set", target=ll_t, key={op_param: 0.5}, channels={"opacity": 0.85}),
                        dict(op="set", target=ll_t, key={op_param: 1.0}, channels={"opacity": 1.0}),
                    ],
                )
                perform(
                    r,
                    "rig_deform",
                    changes=[
                        dict(
                            target=ll_t,
                            key={op_param: 0.5},
                            operations=[dict(type="translate", delta=[0.0, -0.10])],
                        ),
                        dict(
                            target=ll_t,
                            key={op_param: 0.25},
                            operations=[dict(type="translate", delta=[0.0, -0.22])],
                        ),
                        dict(
                            target=ll_t,
                            key={op_param: 0.0},
                            operations=[dict(type="translate", delta=[0.0, -0.35])],
                        ),
                    ],
                )
            sm_name = f"smile_lash-{side.lower()}"
            lash_t = f"mesh:ArtMeshEyelash{side}"
            single_arc = (
                spherical
                and overrides.get("continuous_smile", False)
                and overrides.get("smooth_closed_eyelash", True)
                and lash_t in obj_targets
            )
            if sm_name in by_name:
                sm_t = "mesh:" + by_name[sm_name]
                blink_levels = (0.0, 0.06, 0.12, 1.0) if spherical else (0.0, 1.0)
                sm_keys = [{op_param: o, sp: s} for o in blink_levels for s in (0.0, 1.0)]
                perform(r, "keyform_apply", changes=[dict(op="seed", target=sm_t, key=k) for k in sm_keys])
                perform(
                    r,
                    "keyform_apply",
                    changes=[
                        dict(
                            op="set",
                            target=sm_t,
                            key=k,
                            channels={"opacity": 1.0 if (not single_arc and k[sp] > 0.5 and k[op_param] < 0.1) else 0.0},
                        )
                        for k in sm_keys
                    ],
                )
                if lash_t in obj_targets:
                    perform(
                        r, "keyform_apply", changes=[dict(op="seed", target=lash_t, key=k) for k in sm_keys]
                    )
                    perform(
                        r,
                        "keyform_apply",
                        changes=[
                            dict(
                                op="set",
                                target=lash_t,
                                key=k,
                                channels={"opacity": 0.0 if (not single_arc and k[sp] > 0.5 and k[op_param] < 0.1) else 1.0},
                            )
                            for k in sm_keys
                        ],
                    )

            if overrides.get("hide_eyewhite_irides_at_closed", True):
                ew_t = f"mesh:ArtMeshEyewhite{side}"
                if ew_t in obj_targets:
                    perform(
                        r,
                        "keyform_apply",
                        changes=[dict(op="seed", target=ew_t, key={op_param: v}) for v in (0.0, 0.12, 1.0)],
                    )
                    perform(
                        r,
                        "keyform_apply",
                        changes=[
                            dict(op="set", target=ew_t, key={op_param: 0.0}, channels={"opacity": 0.0}),
                            dict(op="set", target=ew_t, key={op_param: 0.12}, channels={"opacity": 1.0}),
                            dict(op="set", target=ew_t, key={op_param: 1.0}, channels={"opacity": 1.0}),
                        ],
                    )
                ir_t = f"mesh:ArtMeshIrides{side}"
                if ir_t in obj_targets:
                    axes = tool(r, "workspace_inspect", scope="objects", target=ir_t)["data"].get("axes", {})
                    other = [(ax, vals) for ax, vals in axes.items() if ax != op_param]
                    ax_names = [ax for ax, _ in other] + [op_param]
                    ax_vals = [vals for _, vals in other] + [[0.0, 0.12, 1.0]]
                    ir_keys = [dict(zip(ax_names, comb)) for comb in product(*ax_vals)]
                    perform(r, "keyform_apply", changes=[dict(op="seed", target=ir_t, key=k) for k in ir_keys])
                    perform(
                        r,
                        "keyform_apply",
                        changes=[
                            dict(
                                op="set",
                                target=ir_t,
                                key=k,
                                channels={"opacity": 0.0 if k[op_param] <= 0.01 else 1.0},
                            )
                            for k in ir_keys
                        ],
                    )

            if spherical and overrides.get("adaptive_lids", False):
                # Start every key from the open mesh. The imported closed mesh
                # reverses some triangles and leaves both eye corners exposed.
                # Contract the iris mask towards the lower lid without collapsing it.
                white = f"mesh:ArtMeshEyewhite{side}"
                iris = f"mesh:ArtMeshIrides{side}"
                if white in obj_targets:
                    keys = (0.0, 0.06, 0.12, 0.22, 1.0)
                    for target in (white, iris):
                        if target not in obj_targets:
                            continue
                        axes = tool(r, "workspace_inspect", scope="objects", target=target)["data"]["axes"]
                        axes[op_param] = sorted(set(keys).union(axes.get(op_param, [])))
                        grid = [dict(zip(axes, vals)) for vals in product(*axes.values())]
                        perform(
                            r, "keyform_apply", changes=[dict(op="seed", target=target, key=k) for k in grid]
                        )
                        edits, deform = [], []
                        for k in grid:
                            t = k[op_param]
                            alpha = min(1.0, max(0.0, (t - 0.06) / 0.10))
                            if target == white and t < 1:
                                edits.append(
                                    dict(
                                        op="copy",
                                        target=target,
                                        key=k,
                                        channels=["geometry"],
                                        **{"from": {**k, op_param: 1.0}},
                                    )
                                )
                                deform.append(
                                    dict(
                                        target=target,
                                        key=k,
                                        operations=[
                                            dict(
                                                type="scale",
                                                pivot=[0.5, 0.875],
                                                factors=[1.0, 0.035 + 0.965 * t],
                                            )
                                        ],
                                    )
                                )
                            edits.append(dict(op="set", target=target, key=k, channels={"opacity": alpha}))
                        perform(r, "keyform_apply", changes=edits)
                        if deform:
                            perform(r, "rig_deform", changes=deform)

            if spherical and overrides.get("smooth_closed_eyelash", True):
                target = f"mesh:ArtMeshEyelash{side}"
                if target in obj_targets:
                    axes = tool(r, "workspace_inspect", scope="objects", target=target)["data"].get("axes", {})
                    keys = [dict(zip(axes, v)) for v in product(*axes.values())]
                    closed = [k for k in keys if k.get(op_param, 1) < 1.0]
                    if closed:
                        perform(
                            r,
                            "keyform_apply",
                            changes=[
                                {
                                    "op": "copy",
                                    "target": target,
                                    "key": k,
                                    "channels": ["geometry"],
                                    "from": {**k, op_param: 1.0},
                                }
                                for k in closed
                            ],
                        )
                        for k in closed:
                            closed_weight = 1.0 - k[op_param]
                            # One visible contour across partial smiles. Interpolating two
                            # opaque drawings at different heights creates double lashes.
                            smile = k.get(sp, 0.0) * max(0.0, 1.0 - k[op_param] / 0.105) if single_arc else 0.0
                            height = 1.0 - 0.72 * closed_weight + smile * 0.56
                            perform(
                                r,
                                "rig_deform",
                                changes=[
                                    dict(
                                        target=target,
                                        key=k,
                                        operations=[
                                            dict(type="scale", pivot=[0.5, 0.85], factors=[1.0, height]),
                                            dict(type="translate", delta=[0.0, 0.56 * closed_weight]),
                                        ],
                                    )
                                ],
                            )

        # 2f. Unified Kinematic Spine + Shoulders + Neck using Auto-Solved Pivots & Replayable Overrides
        sp_cfg = overrides["spine"]
        if planar:
            sp_cfg = dict(sp_cfg, head_x_deg=0, neck_head_x_deg=0)
        elif spherical:
            sp_cfg = dict(
                sp_cfg, head_x_deg=0, neck_head_x_deg=overrides["spherical_xy"].get("neck_follow", 0.12)
            )
        elif cylindrical:
            neck = overrides.get("cylindrical_x", {}).get(
                "neck_head_x_deg", sp_cfg.get("neck_head_x_deg", 0.65)
            )
            sp_cfg = dict(sp_cfg, head_x_deg=0, neck_head_x_deg=neck)
        spine_ok = []
        # Optional neck compensation for small tracking rolls.
        # The input AngleZ and AngleX tracks stay independent.
        damp = sp_cfg.get("roll_relief", 0.0) if spherical else 0.0
        if damp and "warp:DeformHeadContainer" in obj_targets:
            fl, ft, fr, fb = qa_bboxes["face"]
            jid = "JointRollResponse"
            perform(
                r,
                "canvas_rotation",
                id=jid,
                name=jid,
                meshes=[],
                deformer_id="DeformHeadContainer",
                add_to="parent_of_deformer",
                origin=[(fl + fr) / 2, ft + 0.87 * (fb - ft)],
                angle=0.0,
            )
            target = "rotation:" + jid
            roll_keys = [{Z: z} for z in (-30.0, -14.0, -7.0, 0.0, 7.0, 14.0, 30.0)]
            perform(r, "keyform_apply", changes=[dict(op="seed", target=target, key=k) for k in roll_keys])
            perform(
                r,
                "keyform_apply",
                changes=[
                    dict(op="set", target=target, key=k, geometry={"angle": round(-k[Z] * damp * weight, 4)})
                    for k, weight in zip(roll_keys, (0.0, 0.59, 1.0, 1.0, 1.0, 0.59, 0.0))
                ],
            )
            spine_ok.append(jid)
        if "warp:DeformBodyZBreath" in obj_targets and "JointSpine" in pivots:
            perform(
                r,
                "canvas_rotation",
                id="JointSpine",
                name="JointSpine",
                meshes=[],
                deformer_id="DeformBodyZBreath",
                add_to="parent_of_deformer",
                origin=pivots["JointSpine"],
                angle=0.0,
            )
            skeys = [{X: ax, BX: bx} for ax in (-30.0, 0.0, 30.0) for bx in (-10.0, 0.0, 10.0)]
            perform(
                r,
                "keyform_apply",
                changes=[dict(op="seed", target="rotation:JointSpine", key=k) for k in skeys],
            )
            perform(
                r,
                "keyform_apply",
                changes=[
                    dict(
                        op="set",
                        target="rotation:JointSpine",
                        key=k,
                        geometry={
                            "angle": (k[X] / 30.0) * sp_cfg["head_x_deg"]
                            + (k[BX] / 10.0) * sp_cfg["body_x_deg"]
                        },
                    )
                    for k in skeys
                ],
            )
            spine_ok.append("JointSpine")

        for nm, jid in [("jacket_l", "JointShoulderL"), ("jacket_r", "JointShoulderR")]:
            if nm in by_name and jid in pivots:
                perform(
                    r,
                    "canvas_rotation",
                    id=jid,
                    name=jid,
                    meshes=[by_name[nm]],
                    add_to="parent_of_selected",
                    origin=pivots[jid],
                    angle=0.0,
                )
                bkeys = [{BX: -10.0}, {BX: 0.0}, {BX: 10.0}]
                perform(
                    r,
                    "keyform_apply",
                    changes=[dict(op="seed", target=f"rotation:{jid}", key=k) for k in bkeys],
                )
                perform(
                    r,
                    "keyform_apply",
                    changes=[
                        dict(
                            op="set",
                            target=f"rotation:{jid}",
                            key=k,
                            geometry={"angle": (k[BX] / 10.0) * sp_cfg["shoulder_body_x_deg"]},
                        )
                        for k in bkeys
                    ],
                )
                spine_ok.append(jid)

        neck_meshes = [by_name[nm] for nm in ("neck", "neckwear") if nm in by_name]
        if neck_meshes and "JointNeck" in pivots:
            perform(
                r,
                "canvas_rotation",
                id="JointNeck",
                name="JointNeck",
                meshes=neck_meshes,
                add_to="parent_of_selected",
                origin=pivots["JointNeck"],
                angle=0.0,
            )
            nkeys = [{X: -30.0}, {X: 0.0}, {X: 30.0}]
            perform(
                r, "keyform_apply", changes=[dict(op="seed", target="rotation:JointNeck", key=k) for k in nkeys]
            )
            perform(
                r,
                "keyform_apply",
                changes=[
                    dict(
                        op="set",
                        target="rotation:JointNeck",
                        key=k,
                        geometry={"angle": (k[X] / 30.0) * sp_cfg["neck_head_x_deg"]},
                    )
                    for k in nkeys
                ],
            )
            spine_ok.append("JointNeck")
        diagnostics["kinematic_spine"] = spine_ok

        # 2g. Auto-Adaptive Physics3 Pendulum Chains (driven strictly by rig.json + Auto-Pivots)
        phys_candidates = [
            (
                ["ahoge"],
                "JointAhoge",
                "ParamAhoge",
                "ahoge",
                [{"parameter": X, "weight": 55, "type": "x"}, {"parameter": Z, "weight": 45, "type": "angle"}],
            ),
            (
                ["twintail_l"],
                "JointTwintailL",
                "ParamTwintailL",
                "twintail_l",
                [
                    {"parameter": X, "weight": 50, "type": "x"},
                    {"parameter": Z, "weight": 35, "type": "angle"},
                    {"parameter": BX, "weight": 35, "type": "x"},
                ],
            ),
            (
                ["twintail_r"],
                "JointTwintailR",
                "ParamTwintailR",
                "twintail_r",
                [
                    {"parameter": X, "weight": 50, "type": "x"},
                    {"parameter": Z, "weight": 35, "type": "angle"},
                    {"parameter": BX, "weight": 35, "type": "x"},
                ],
            ),
            (
                ["bow_l", "ribbon_l"],
                "JointBowL",
                "ParamBowL",
                "bow_l",
                [{"parameter": X, "weight": 45, "type": "x"}, {"parameter": Z, "weight": 55, "type": "angle"}],
            ),
            (
                ["ribbon_l"],
                "JointRibbonL",
                "ParamRibbonL",
                "ribbon_l",
                [
                    {"parameter": X, "weight": 50, "type": "x"},
                    {"parameter": Z, "weight": 40, "type": "angle"},
                    {"parameter": BX, "weight": 30, "type": "x"},
                ],
            ),
            (
                ["bow_r", "ribbon_r"],
                "JointBowR",
                "ParamBowR",
                "bow_r",
                [{"parameter": X, "weight": 45, "type": "x"}, {"parameter": Z, "weight": 55, "type": "angle"}],
            ),
            (
                ["ribbon_r"],
                "JointRibbonR",
                "ParamRibbonR",
                "ribbon_r",
                [
                    {"parameter": X, "weight": 50, "type": "x"},
                    {"parameter": Z, "weight": 40, "type": "angle"},
                    {"parameter": BX, "weight": 30, "type": "x"},
                ],
            ),
            (
                ["tie"],
                "JointTie",
                "ParamTieSwing",
                "tie",
                [
                    {"parameter": BX, "weight": 60, "type": "x"},
                    {"parameter": BZ, "weight": 40, "type": "angle"},
                    {"parameter": X, "weight": 25, "type": "x"},
                ],
            ),
            (
                ["ears-l"],
                "JointEarL",
                "ParamEarL",
                "ears-l",
                [{"parameter": X, "weight": 45, "type": "x"}, {"parameter": Z, "weight": 55, "type": "angle"}],
            ),
            (
                ["ears-r"],
                "JointEarR",
                "ParamEarR",
                "ears-r",
                [{"parameter": X, "weight": 45, "type": "x"}, {"parameter": Z, "weight": 55, "type": "angle"}],
            ),
            (
                ["side_hair_l"],
                "JointSideHairL",
                "ParamSideHairL",
                "side_hair_l",
                [{"parameter": X, "weight": 55, "type": "x"}, {"parameter": Z, "weight": 45, "type": "angle"}],
            ),
            (
                ["side_hair_r"],
                "JointSideHairR",
                "ParamSideHairR",
                "side_hair_r",
                [{"parameter": X, "weight": 55, "type": "x"}, {"parameter": Z, "weight": 45, "type": "angle"}],
            ),
            (
                ["bang_l"],
                "JointBangL",
                "ParamBangL",
                "bang_l",
                [{"parameter": X, "weight": 50, "type": "x"}, {"parameter": Z, "weight": 40, "type": "angle"}],
            ),
            (
                ["bang_c"],
                "JointBangC",
                "ParamBangC",
                "bang_c",
                [{"parameter": X, "weight": 50, "type": "x"}, {"parameter": Z, "weight": 40, "type": "angle"}],
            ),
            (
                ["bang_r"],
                "JointBangR",
                "ParamBangR",
                "bang_r",
                [{"parameter": X, "weight": 50, "type": "x"}, {"parameter": Z, "weight": 40, "type": "angle"}],
            ),
            (
                ["back_strand_l"],
                "JointBackStrandL",
                "ParamBackStrandL",
                "back_strand_l",
                [
                    {"parameter": X, "weight": 50, "type": "x"},
                    {"parameter": Z, "weight": 35, "type": "angle"},
                    {"parameter": BX, "weight": 35, "type": "x"},
                ],
            ),
            (
                ["back_strand_r"],
                "JointBackStrandR",
                "ParamBackStrandR",
                "back_strand_r",
                [
                    {"parameter": X, "weight": 50, "type": "x"},
                    {"parameter": Z, "weight": 35, "type": "angle"},
                    {"parameter": BX, "weight": 35, "type": "x"},
                ],
            ),
        ]
        # Always give `back hair` gravity & subtle sway even when split strands exist
        if "back hair" in by_name:
            phys_candidates.append(
                (
                    ["back hair"],
                    "JointBackHair",
                    "ParamBackHairSwing",
                    "back hair",
                    [
                        {"parameter": X, "weight": 50, "type": "x"},
                        {"parameter": Z, "weight": 35, "type": "angle"},
                        {"parameter": BX, "weight": 30, "type": "x"},
                    ],
                )
            )

        profiles = rig_plan.physics_profiles(overrides)
        p_cfg = rig_plan.semantic_physics(overrides, phys_candidates, profiles)
        diagnostics["planned_physics"] = rig_plan.apply_physics(
            planned, qa_bboxes, pivots, phys_candidates, p_cfg, profiles, overrides.get("planned_parameter_ids", "name")
        )
        if cylindrical or spherical:
            skip = {n for n, s in planned.items() if s["parent"] == "body"}
            if front_parent == "DeformHairFrontPhysics" and "front hair" in by_name:
                skip.update(n for n in front_strand_names if planned.get(n, {}).get("parent", "auto") == "auto")
            # Wrap independent physics meshes in portrait space. Grouped joints still
            # need their children to share a parent when the editor creates the joint.
            active = [[n for n in names if n in by_name] for names, joint, _, key, _ in phys_candidates
                      if joint in pivots and key in p_cfg]
            grouped = {n for group in active if len(group) > 1 for n in group}
            early = {group[0] for group in active if len(group) == 1} - grouped
            if spherical:
                # These meshes need varying displacement from root to tip. A
                # rotation below their XY warp would sample the pivot only.
                early -= {"bang_l", "bang_c", "bang_r", "ears-l", "ears-r"}
                if overrides.get("spherical_xy", {}).get("crown"):
                    early -= {"side_hair_l", "side_hair_r"}
                if crown_cfg.get("root_lock"):
                    early.discard("back hair")
                portraits = {k: v for k, v in by_name.items() if k in early - skip}
                diagnostics["spherical_xy_modules"] = apply_spherical_xy_rig(
                    r,
                    perform,
                    union_bbox,
                    portraits,
                    set(),
                    qa_bboxes,
                    overrides.get("cylindrical_x", {}),
                    overrides.get("spherical_y", {}),
                    overrides.get("spherical_xy", {}),
                )
            else:
                diagnostics["cylindrical_x_modules"] = apply_cylindrical_x_rig(
                    r,
                    union_bbox,
                    by_name,
                    obj_targets,
                    qa_bboxes,
                    overrides.get("cylindrical_x", {}),
                    skip,
                    planned,
                    only=early,
                )
            skip = skip | early
        phys_ok = []
        s_curve_ok = []
        grav_ok = []
        p9_ok = []
        side60_ok = []
        if side_turn:
            ensure_param("ParamAngleX2", -30.0, 30.0)
            side60_ok.append("ParamAngleX2[-30,+30]")
        moved = set()

        def move_strand(names):
            # Wrap a bow and its tassel while they still share a parent, before the
            # separate pendulum joints are created. Fixed meshes can still turn.
            group = [n for n in names if n in by_name and n in qa_bboxes and n not in moved
                     and planned.get(n, {}).get("parent") != "body"]
            if not group or (group[0] in front_strand_names and front_parent == "DeformHairFrontPhysics"
                             and "front hair" in by_name and planned.get(group[0], {}).get("parent", "auto") == "auto"):
                return
            name = group[0]
            fn = depth.strand(name, qa_bboxes[name])
            if not fn:
                return
            bounds = union_bbox(qa_bboxes, group, pad=26)
            mids = [by_name[n] for n in group]
            suffix = name.replace(" ", "_")
            wid = f"Warp9Ax_{suffix}"
            if not apply_2x2_9axis_warp(r, wid, None, bounds, fn, meshes=mids, frame="local"):
                raise ValueError(f"Unsafe parallax geometry in {wid}")
            moved.update(group)
            p9_ok.append(wid)
            if side_turn:
                wid = f"WarpX2_{suffix}"
                if not apply_2x2_9axis_warp(r, wid, None, bounds, lambda x, y: fn(x * depth.extra, 0),
                                            meshes=mids, extra_turn=True, frame="local"):
                    raise ValueError(f"Unsafe parallax geometry in {wid}")
                side60_ok.append(wid)
        enable_2seg = bool(overrides.get("enable_2seg_hair", True))
        enable_grav = bool(overrides.get("enable_gravity_hair", True))
        g_cfg = overrides.get("gravity", {"head_z_deg": 25.0, "body_z_deg": 6.5})
        head_z_deg = float(g_cfg.get("head_z_deg", 25.0))
        body_z_deg = float(g_cfg.get("body_z_deg", 6.5))
        face_cy = (
            ((qa_bboxes["face"][1] + qa_bboxes["face"][3]) * 0.5) if "face" in qa_bboxes else canvas_h * 0.5
        )

        def build_strand_p9(cfg_key: str, mnames: list[str]):
            """Return (bounds, fn_params, is_leaf_inside_joint) for a strand's 2.5D 9-axis parallax warp.
            Rule: warps ABOVE a child Joint rotation use pure translation (sx=sy=1.0 -> zero origin.x*(1-sx) jump!).
            Leaf warps INSIDE Joint (no child rotation, e.g. ears & bow mesh) get full 3D foreshortening (sx/sy)!"""
            if depth or not enable_p9 or cfg_key not in qa_bboxes:
                return None
            if cfg_key in ("bang_l", "bang_c", "bang_r"):
                b = union_bbox(qa_bboxes, mnames, pad=22.0)
                fhd, fhy = float(px.get("front_hair_dx", 7.0)), float(px.get("front_hair_dy", 13.0))
                return (
                    b,
                    (lambda nx, ny, fhd=fhd, fhy=fhy: (nx * fhd, -ny * fhy, 1.0, 1.0, 1.0, 1.0, 0.0)),
                    False,
                )
            if cfg_key in ("side_hair_l", "side_hair_r"):
                b = union_bbox(qa_bboxes, mnames, pad=24.0)
                sd, sy_ = float(px.get("side_hair_dx", 7.0)), float(px.get("side_hair_dy", 8.0))
                ss = -1.0 if ((qa_bboxes[cfg_key][0] + qa_bboxes[cfg_key][2]) * 0.5 < canvas_w * 0.5) else 1.0
                return (
                    b,
                    (
                        lambda nx, ny, ss=ss, sd=sd, sy_=sy_: (
                            nx * sd * (0.45 if (ss * nx > 0.1) else 1.15),
                            -ny * sy_,
                            1.0,
                            1.0,
                            1.0,
                            1.0,
                            0.0,
                        )
                    ),
                    False,
                )
            if cfg_key in ("bow_l", "bow_r"):
                b = union_bbox(qa_bboxes, mnames, pad=28.0)
                od, oy_ = float(px.get("ornament_dx", 10.0)), float(px.get("ornament_dy", 9.0))
                ss = -1.0 if ((qa_bboxes[cfg_key][0] + qa_bboxes[cfg_key][2]) * 0.5 < canvas_w * 0.5) else 1.0
                return (
                    b,
                    (
                        lambda nx, ny, ss=ss, od=od, oy_=oy_: (
                            nx * od * (0.35 if (ss * nx > 0.1) else 1.30),
                            -ny * oy_ * (0.55 if (ss * nx > 0.1) else 0.90),
                            1.0,
                            1.0,
                            1.0,
                            1.0,
                            0.0,
                        )
                    ),
                    False,
                )
            if cfg_key in ("ears-l", "ears-r"):
                el, et, er, eb = qa_bboxes[cfg_key]
                if (et + eb) * 0.5 >= face_cy - (eb - et) * 0.25:
                    return None
                b = union_bbox(qa_bboxes, mnames, pad=26.0)
                ted, tey = float(px.get("top_ear_dx", 12.0)), float(px.get("top_ear_dy", 18.0))
                ss = -1.0 if ((el + er) * 0.5 < canvas_w * 0.5) else 1.0
                # Pure translation 3D top-back crown counter-parallax (zero origin-scale shift; 3D foreshortening comes from CP1_HeadBase)
                return (
                    b,
                    (
                        lambda nx, ny, ss=ss, ted=ted, tey=tey: (
                            -nx * ted * (0.55 if (ss * nx > 0.1) else 1.05),
                            ny * tey,
                            1.0,
                            1.0,
                            1.0,
                            1.0,
                            0.0,
                        )
                    ),
                    False,
                )
            back_mults = {
                "back hair": 1.00,
                "back_strand_l": 0.78,
                "back_strand_r": 0.78,
                "twintail_l": 0.62,
                "twintail_r": 0.62,
            }
            if cfg_key in back_mults:
                b = union_bbox(qa_bboxes, mnames, pad=26.0)
                bkd, bky, mult = (
                    float(px.get("back_hair_dx", 22.0)),
                    float(px.get("back_hair_dy", 16.0)),
                    back_mults[cfg_key],
                )
                return (
                    b,
                    (
                        lambda nx, ny, mult=mult, bkd=bkd, bky=bky: (
                            -nx * bkd * mult,
                            ny * bky * mult,
                            1.0,
                            1.0,
                            1.0,
                            1.0,
                            0.0,
                        )
                    ),
                    False,
                )
            return None

        settle = (
            spherical
            and enable_grav
            and overrides.get("segmented_gravity", False)
            and "physics" not in overrides
        )
        for mnames, rot_id, pid, cfg_key, p_inputs in phys_candidates:
            mids = [by_name[nm] for nm in mnames if nm in by_name]
            if not mids or rot_id not in pivots or cfg_key not in p_cfg:
                continue
            c = p_cfg[cfg_key]
            safe_k = cfg_key.replace(" ", "_")
            p9_spec = build_strand_p9(cfg_key, mnames)
            if (
                spherical
                and crown_cfg.get("root_lock")
                and cfg_key not in skip
                and cfg_key in ("bang_l", "bang_c", "bang_r", "back hair")
            ):
                # Rotate each lock around its attachment, not the whole cap.
                back = cfg_key == "back hair"
                driver = "ParamHairBack" if back else "ParamHairFront"
                gain = crown_cfg["back_swing"] if back else crown_cfg["bang_swing"]
                name = "Secondary_" + safe_k
                perform(
                    r,
                    "canvas_rotation",
                    id=name,
                    name=name,
                    meshes=mids,
                    add_to="parent_of_selected",
                    origin=pivots[rot_id],
                    angle=0.0,
                )
                target = "rotation:" + name
                keys = [{driver: v} for v in (-1.0, 0.0, 1.0)]
                perform(r, "keyform_apply", changes=[dict(op="seed", target=target, key=k) for k in keys])
                perform(
                    r,
                    "keyform_apply",
                    changes=[
                        dict(op="set", target=target, key=k, geometry={"angle": k[driver] * gain}) for k in keys
                    ],
                )

            # Step A: M3.1 Earth-Gravity Counter-Rotation (or 0-deg static rotation anchor for non-gravity 9-axis strands)
            g_ratio = float(c.get("gravity_ratio", 0.0))
            if (
                settle
                and cfg_key in hair_gravity.ROOT_RATIO
                and len(mids) == 1
                and planned.get(cfg_key, {}).get("parent", "auto") != "body"
            ):
                status = hair_gravity.bind(
                    r, mids[0], cfg_key, qa_bboxes[cfg_key], qa_bboxes["face"], head_z_deg, body_z_deg
                )
                diagnostics.setdefault("segmented_gravity", {})[cfg_key] = status
                if status == "bound":
                    g_ratio = hair_gravity.ROOT_RATIO[cfg_key]
            if enable_grav and g_ratio > 0.001:
                gid = f"Grav_{safe_k}"
                perform(
                    r,
                    "canvas_rotation",
                    id=gid,
                    name=gid,
                    meshes=mids,
                    add_to="parent_of_selected",
                    origin=pivots[rot_id],
                    angle=0.0,
                )
                gt = f"rotation:{gid}"
                if c.get("body_only_gravity", False):
                    gkeys = [{BZ: bz} for bz in (-10.0, 0.0, 10.0)]
                    perform(r, "keyform_apply", changes=[dict(op="seed", target=gt, key=k) for k in gkeys])
                    perform(
                        r,
                        "keyform_apply",
                        changes=[
                            dict(
                                op="set",
                                target=gt,
                                key=k,
                                geometry={"angle": round(-g_ratio * body_z_deg * (k[BZ] / 10.0), 3)},
                            )
                            for k in gkeys
                        ],
                    )
                else:
                    gkeys = [{Z: az, BZ: bz} for az in (-30.0, 0.0, 30.0) for bz in (-10.0, 0.0, 10.0)]
                    perform(r, "keyform_apply", changes=[dict(op="seed", target=gt, key=k) for k in gkeys])
                    perform(
                        r,
                        "keyform_apply",
                        changes=[
                            dict(
                                op="set",
                                target=gt,
                                key=k,
                                geometry={
                                    "angle": round(
                                        -g_ratio * (head_z_deg * (k[Z] / 30.0) + body_z_deg * (k[BZ] / 10.0)), 3
                                    )
                                },
                            )
                            for k in gkeys
                        ],
                    )
                grav_ok.append(gid)
            elif p9_spec is not None and not p9_spec[2]:
                aid = f"Anchor_{safe_k}"
                perform(
                    r,
                    "canvas_rotation",
                    id=aid,
                    name=aid,
                    meshes=mids,
                    add_to="parent_of_selected",
                    origin=pivots[rot_id],
                    angle=0.0,
                )

            # Step B: Non-leaf 2.5D 9-Axis Parallax Warp (pure translation above Joint -> exact pixel space, zero shift)
            if depth:
                move_strand(mnames)
            if p9_spec is not None and not p9_spec[2]:
                b9, fn9, _ = p9_spec
                try:
                    if apply_2x2_9axis_warp(
                        r, f"Warp9Ax_{safe_k}", None, b9, fn9, meshes=mids, need_rot_anchor=False
                    ):
                        p9_ok.append(f"Warp9Ax_{safe_k}")
                except Exception as e:
                    diagnostics.setdefault("parallax_9axis_skipped", {})[f"Warp9Ax_{safe_k}"] = str(e)[:160]

            # Step C: Physics3 Pendulum Root Rotation (created AFTER non-leaf Warp9Ax so keyforms are never stripped)
            ensure_param(pid, -1.0, 1.0, 0.0)
            perform(
                r,
                "canvas_rotation",
                id=rot_id,
                name=rot_id,
                meshes=mids,
                add_to="parent_of_selected",
                origin=pivots[rot_id],
                angle=0.0,
            )
            rt = f"rotation:{rot_id}"
            perform(
                r, "keyform_apply", changes=[dict(op="seed", target=rt, key={pid: v}) for v in (-1.0, 0.0, 1.0)]
            )
            perform(
                r,
                "keyform_apply",
                changes=[
                    dict(op="set", target=rt, key={pid: -1.0}, geometry={"angle": -c["max_deg"]}),
                    dict(op="set", target=rt, key={pid: 0.0}, geometry={"angle": 0.0}),
                    dict(op="set", target=rt, key={pid: 1.0}, geometry={"angle": c["max_deg"]}),
                ],
            )
            segs = build_segments(c)
            phys_outputs = [
                {
                    "parameter": pid,
                    "vertex": 1 if (enable_2seg and "tail_bend" in c and len(segs) >= 2) else len(segs),
                    "scale": c["scale"],
                    "weight": 100,
                }
            ]

            # Step C2: Leaf warp (only when explicitly flagged as leaf inside Joint)
            if p9_spec is not None and p9_spec[2]:
                b9, fn9, _ = p9_spec
                try:
                    if apply_2x2_9axis_warp(
                        r, f"Warp9Ax_{safe_k}", None, b9, fn9, meshes=mids, need_rot_anchor=False
                    ):
                        p9_ok.append(f"Warp9Ax_{safe_k}")
                except Exception as e:
                    diagnostics.setdefault("parallax_9axis_skipped", {})[f"Warp9Ax_{safe_k}"] = str(e)[:160]

            # Step D: M2.1 Dual-Segment S-Curve Hair/Ribbon Tail Warp (nested INSIDE root rotation, driven by pendulum vertex 2)
            if (
                enable_2seg
                and "tail_bend" in c
                and len(segs) >= 2
                and len(mids) == 1
                and mnames[0] in qa_bboxes
            ):
                pid_tail = f"{pid}Tail"
                ensure_param(pid_tail, -1.0, 1.0, 0.0)
                leaf_tip = (
                    crown_cfg.get("leaf_tips")
                    and cfg_key in front_strand_names
                    and cfg_key not in skip
                    and len(mids) == 1
                )
                if leaf_tip:
                    # Fit XY inside the pendulum first. A rotation anchor below
                    # the tip warp would sample one displacement for the entire lock.
                    diagnostics["spherical_xy_modules"] += apply_spherical_xy_rig(
                        r,
                        perform,
                        union_bbox,
                        {cfg_key: mids[0]},
                        set(),
                        qa_bboxes,
                        overrides.get("cylindrical_x", {}),
                        overrides.get("spherical_y", {}),
                        overrides["spherical_xy"],
                    )
                    skip.add(cfg_key)
                # The new rotation parent has its own origin. Fit the child warp in that frame.
                bl, bt, br, bb = get_mesh_bounds(r, mids[0])
                spec = planned.get(mnames[0], {})
                oriented = spec.get("physics") == "strand"
                w, h = br - bl, bb - bt
                pad = min(w, h) * 0.12 if oriented else 18.0
                if leaf_tip:
                    pad = .07*min(w,h)
                    diagnostics.setdefault("tip_local_size",{})[cfg_key]=[w,h]
                if oriented:
                    tip = spec.get("tip") or infer_tip(spec["pivot"], w, h)
                    diagnostics["planned_physics"][mnames[0]].update(tip_uv=tip, pivot_uv=spec["pivot"],
                        tip_source="plan" if "tip" in spec else "inferred")
                wid = f"WarpTail_{safe_k}"
                hd_tail = bool(overrides.get("high_density_mesh", False))
                t_rows, t_cols = (6, 3) if hd_tail else (4, 2)
                if oriented and abs((tip[0] - spec["pivot"][0]) * w) > abs((tip[1] - spec["pivot"][1]) * h):
                    t_rows, t_cols = t_cols, t_rows
                same_nodes = leaf_tip and crown_cfg.get("same_nodes")
                if same_nodes:
                    # In a child of WarpXY the full parent grid is [0,1]^2.
                    # Share its nodes to avoid resampling the highlight on an
                    # unrelated, smaller rectangle, even at zero tip motion.
                    t_rows, t_cols = (4, 6) if cfg_key.startswith("bang_") else (7, 3)
                    bl, bt, br, bb, pad = 0.0, 0.0, 1.0, 1.0, 0.0
                perform(
                    r,
                    "canvas_warp",
                    id=wid,
                    name=wid,
                    meshes=mids,
                    add_to="parent_of_selected",
                    bounds=dict(x=bl - pad, y=bt - pad, w=(br - bl) + 2 * pad, h=(bb - bt) + 2 * pad),
                    rows=t_rows,
                    columns=t_cols,
                )
                wt = f"warp:{wid}"
                perform(
                    r,
                    "keyform_apply",
                    changes=[dict(op="seed", target=wt, key={pid_tail: v}) for v in (-1.0, 0.0, 1.0)],
                )
                bend = float(c["tail_bend"])
                for sign in (-1.0, 1.0):
                    if same_nodes:
                        weights = (
                            (0.0, 0.0, 0.0, 0.08, 1.0)
                            if t_rows == 4
                            else (0.0, 0.0, 0.0, 0.01, 0.08, 0.32, 0.75, 1.0)
                        )
                        stride = t_cols + 1
                        ops = [
                            dict(
                                type="translate",
                                delta=[sign * bend * w * f, 0.0],
                                selection={"indices": list(range(j * stride, (j + 1) * stride))},
                            )
                            for j, f in enumerate(weights)
                            if f
                        ]
                    elif leaf_tip:
                        weights = (
                            (0.0, 0.0, 0.01, 0.07, 0.21, 0.52, 1.0)
                            if t_rows == 6
                            else (0.0, 0.0, 0.04, 0.32, 1.0)
                        )
                        stride = t_cols + 1
                        ops = [
                            dict(
                                type="translate",
                                delta=[sign * bend * f, 0.0],
                                selection={"indices": list(range(j * stride, (j + 1) * stride))},
                            )
                            for j, f in enumerate(weights)
                            if f
                        ]
                    elif oriented:
                        ops = tail_operations((w, h), pad, spec["pivot"], tip, t_rows, t_cols, bend, sign)
                    else:
                        ops = vertical_tail_operations(t_rows, t_cols, bend, sign)
                    for start in range(0, len(ops), 16):
                        perform(r, "rig_deform", changes=[dict(target=wt, key={pid_tail: sign},
                                                               operations=ops[start:start + 16])])
                phys_outputs.append(
                    {"parameter": pid_tail, "vertex": 2, "scale": c["scale"] * 1.35, "weight": 100}
                )
                s_curve_ok.append(wid)

            perform(
                r,
                "physics_put",
                id=f"Phys_{rot_id}",
                name=f"Phys_{rot_id}",
                enabled=True,
                inputs=p_inputs,
                outputs=phys_outputs,
                segments=segs,
            )
            phys_ok.append(rot_id)
        diagnostics["physics_strands"] = phys_ok
        diagnostics["s_curve_2seg_tails"] = s_curve_ok
        diagnostics["gravity_strands"] = grav_ok

        if depth:
            for name in qa_bboxes:
                move_strand([name])
            apply_depth_face(r, depth, qa_bboxes, by_name, obj_targets, p9_ok, side60_ok, side_turn,
                             overrides.get("enable_vbridger", True))

        # 2h. M2.2 VBridger-Style Advanced Expressiveness (ParamMouthX, ParamCheekPuff, ParamBrowL/RForm)
        vb_ok = []
        if overrides.get("enable_vbridger", True):
            vb = overrides.get(
                "vbridger", {"mouth_x_shift": 0.14, "cheek_puff_scale_x": 1.07, "brow_form_tilt": 0.12}
            )
            # 1) ParamMouthX: horizontal side-pout on DeformMouthShapeBoth via rigid long-arm rotation
            if "warp:DeformMouthShapeBoth" in obj_targets and "face" in qa_bboxes:
                ensure_param("ParamMouthX", -1.0, 1.0, 0.0)
                fl, ft, fr, fb = qa_bboxes["face"]
                mouth_cx = (fl + fr) * 0.5
                mouth_cy = ft + (fb - ft) * 0.78
                # Pivot 420px above mouth -> ±2.4° rigid swing shifts mouth cleanly ±17.6px horizontally
                perform(
                    r,
                    "canvas_rotation",
                    id="RotVBMouthX",
                    name="RotVBMouthX",
                    meshes=[],
                    deformer_id="DeformMouthShapeBoth",
                    add_to="parent_of_deformer",
                    origin=[round(mouth_cx, 1), round(mouth_cy - 420.0, 1)],
                    angle=0.0,
                )
                perform(
                    r,
                    "keyform_apply",
                    changes=[
                        dict(op="seed", target="rotation:RotVBMouthX", key={"ParamMouthX": v})
                        for v in (-1.0, 0.0, 1.0)
                    ],
                )
                deg = float(vb.get("mouth_x_shift", 0.14)) * 18.0
                perform(
                    r,
                    "keyform_apply",
                    changes=[
                        dict(
                            op="set",
                            target="rotation:RotVBMouthX",
                            key={"ParamMouthX": -1.0},
                            geometry={"angle": deg},
                        ),
                        dict(
                            op="set",
                            target="rotation:RotVBMouthX",
                            key={"ParamMouthX": 0.0},
                            geometry={"angle": 0.0},
                        ),
                        dict(
                            op="set",
                            target="rotation:RotVBMouthX",
                            key={"ParamMouthX": 1.0},
                            geometry={"angle": -deg},
                        ),
                    ],
                )
                vb_ok.append("ParamMouthX")

            # 2) 3/4 Anime V-Chin & Cheek-Slim Sculpting on DeformFaceContour (eliminates puffy cheeks & aligns chin apex directly under mouth)
            if (
                enable_p9 and not depth
                and "warp:DeformFaceContour" in obj_targets
                and "face" in qa_bboxes
            ):
                fl, ft, fr, fb = qa_bboxes["face"]
                pad = 36.0
                jb = dict(
                    x=round(fl - pad, 1),
                    y=round(ft - pad, 1),
                    w=round((fr - fl) + 2 * pad, 1),
                    h=round((fb - ft) + 2 * pad, 1),
                )
                # 0-deg static rotation anchor at origin=[0, 0] -> exact canvas-pixel space AND zero origin.x*(1-sx) shift
                perform(
                    r,
                    "canvas_rotation",
                    id="Anchor_FaceJaw",
                    name="Anchor_FaceJaw",
                    meshes=[],
                    deformer_id="DeformFaceContour",
                    add_to="parent_of_deformer",
                    origin=[0.0, 0.0],
                    angle=0.0,
                )
                perform(
                    r,
                    "canvas_warp",
                    id="Warp9AxFaceJaw",
                    name="Warp9AxFaceJaw",
                    meshes=[],
                    deformer_id="DeformFaceContour",
                    add_to="parent_of_deformer",
                    bounds=jb,
                    rows=4,
                    columns=4,
                )
                jkeys = [{X: ax, Y: ay} for ay in (-30.0, 0.0, 30.0) for ax in (-30.0, 0.0, 30.0)]
                perform(
                    r,
                    "keyform_apply",
                    changes=[dict(op="seed", target="warp:Warp9AxFaceJaw", key=k) for k in jkeys],
                )
                near_s = float(px.get("face_near_slim", 0.072))
                far_t = float(px.get("face_far_tuck", 0.026))
                chin_s = float(px.get("face_chin_shift", 0.058))
                for k in jkeys:
                    ax, ay = k[X], k[Y]
                    if abs(ax) < 1e-6 and abs(ay) < 1e-6:
                        continue
                    nx, ny = ax / 30.0, ay / 30.0
                    ops = []
                    # 4x4 grid -> 5x5 control points (row r in 0..4, col c in 0..4 -> idx = r*5+c)
                    # Rows 2, 3, 4 are lower cheek -> jawline -> chin tip
                    if abs(nx) > 0.1:
                        # Sculpt ONLY rows 3 & 4 (lower cheek & jaw BELOW eye level -> zero under-eye scoop)
                        if nx > 0:
                            ops += [
                                dict(
                                    type="translate", delta=[near_s * 0.70, -0.010], selection={"indices": [15]}
                                ),
                                dict(
                                    type="translate", delta=[near_s * 1.00, -0.014], selection={"indices": [20]}
                                ),
                                dict(
                                    type="translate",
                                    delta=[near_s * 0.45, -0.008],
                                    selection={"indices": [16, 21]},
                                ),
                                dict(
                                    type="translate", delta=[chin_s * 0.55, 0.000], selection={"indices": [17]}
                                ),
                                dict(
                                    type="translate", delta=[chin_s * 1.00, 0.000], selection={"indices": [22]}
                                ),
                                dict(
                                    type="translate", delta=[-far_t * 0.70, 0.004], selection={"indices": [19]}
                                ),
                                dict(
                                    type="translate", delta=[-far_t * 1.00, 0.006], selection={"indices": [24]}
                                ),
                                dict(
                                    type="translate",
                                    delta=[-far_t * 0.40, 0.004],
                                    selection={"indices": [18, 23]},
                                ),
                            ]
                        else:
                            ops += [
                                dict(
                                    type="translate",
                                    delta=[-near_s * 0.70, -0.010],
                                    selection={"indices": [19]},
                                ),
                                dict(
                                    type="translate",
                                    delta=[-near_s * 1.00, -0.014],
                                    selection={"indices": [24]},
                                ),
                                dict(
                                    type="translate",
                                    delta=[-near_s * 0.45, -0.008],
                                    selection={"indices": [18, 23]},
                                ),
                                dict(
                                    type="translate", delta=[-chin_s * 0.55, 0.000], selection={"indices": [17]}
                                ),
                                dict(
                                    type="translate", delta=[-chin_s * 1.00, 0.000], selection={"indices": [22]}
                                ),
                                dict(
                                    type="translate", delta=[far_t * 0.70, 0.004], selection={"indices": [15]}
                                ),
                                dict(
                                    type="translate", delta=[far_t * 1.00, 0.006], selection={"indices": [20]}
                                ),
                                dict(
                                    type="translate",
                                    delta=[far_t * 0.40, 0.004],
                                    selection={"indices": [16, 21]},
                                ),
                            ]
                    if abs(ny) > 0.1:
                        # Looking UP (ny=+1): gently lift & slim lower cheeks so upturned smile face never puffs
                        # Looking DOWN (ny=-1): slim lower cheeks & subtly point V-chin downward
                        dy_jaw = -0.024 * ny
                        slim_y = 0.024 if ny > 0 else 0.032
                        ops += [
                            dict(type="translate", delta=[slim_y, dy_jaw], selection={"indices": [15, 20]}),
                            dict(type="translate", delta=[-slim_y, dy_jaw], selection={"indices": [19, 24]}),
                            dict(
                                type="translate",
                                delta=[0.0, dy_jaw],
                                selection={"indices": [16, 17, 18, 21, 22, 23]},
                            ),
                        ]
                    if ops:
                        perform(
                            r, "rig_deform", changes=[dict(target="warp:Warp9AxFaceJaw", key=k, operations=ops)]
                        )
                p9_ok.append("Warp9AxFaceJaw")

            # 3) ParamCheekPuff: wrap DeformFaceContour inside Warp9AxFaceJaw
            if "warp:DeformFaceContour" in obj_targets and "face" in qa_bboxes:
                ensure_param("ParamCheekPuff", 0.0, 1.0, 0.0)
                fl, ft, fr, fb = qa_bboxes["face"]
                pad = 36.0
                perform(
                    r,
                    "canvas_rotation",
                    id="Anchor_CheekPuff",
                    name="Anchor_CheekPuff",
                    meshes=[],
                    deformer_id="DeformFaceContour",
                    add_to="parent_of_deformer",
                    origin=[0.0, 0.0],
                    angle=0.0,
                )
                perform(
                    r,
                    "canvas_warp",
                    id="WarpVBCheekPuff",
                    name="WarpVBCheekPuff",
                    meshes=[],
                    deformer_id="DeformFaceContour",
                    add_to="parent_of_deformer",
                    bounds=dict(x=fl - pad, y=ft - pad, w=(fr - fl) + 2 * pad, h=(fb - ft) + 2 * pad),
                    rows=4,
                    columns=4,
                )
                perform(
                    r,
                    "keyform_apply",
                    changes=[
                        dict(op="seed", target="warp:WarpVBCheekPuff", key={"ParamCheekPuff": v})
                        for v in (0.0, 1.0)
                    ],
                )
                # 4x4 grid -> 5x5 control points (row r, col c -> idx = r*5 + c). Bulge lower cheeks rows 2 & 3 outward
                puff_ops = [
                    dict(type="translate", delta=[-0.065, 0.015], selection={"indices": [10, 15]}),
                    dict(type="translate", delta=[0.065, 0.015], selection={"indices": [14, 19]}),
                    dict(type="translate", delta=[-0.030, 0.015], selection={"indices": [11, 16]}),
                    dict(type="translate", delta=[0.030, 0.015], selection={"indices": [13, 18]}),
                ]
                perform(
                    r,
                    "rig_deform",
                    changes=[
                        dict(target="warp:WarpVBCheekPuff", key={"ParamCheekPuff": 1.0}, operations=puff_ops)
                    ],
                )
                vb_ok.append("ParamCheekPuff")

            # 3) ParamBrowLForm / ParamBrowRForm: expressive worried (-1) vs angry (+1) eyebrow tilt
            tilt = float(vb.get("brow_form_tilt", 0.12))
            for side, nm in (("L", "eyebrow-l"), ("R", "eyebrow-r")):
                if nm in by_name:
                    bp = f"ParamBrow{side}Form"
                    ensure_param(bp, -1.0, 1.0, 0.0)
                    bind_brow_form(r, by_name[nm], side, bp, tilt)
                    vb_ok.append(bp)
        diagnostics["vbridger_params"] = vb_ok

        # 2h2. Face-Core Multi-Depth 2.5D 9-Axis Parallax (every warp parented under a 0-deg rotation anchor -> exact pixel space)
        if enable_p9 and not depth:
            # Plane +1.5: Eyes (only create if non-zero relief is requested; 0.0 = strictly glued onto face mesh)
            eye_b = union_bbox(
                qa_bboxes,
                [
                    "eyewhite-l",
                    "eyewhite-r",
                    "eyelash-l",
                    "eyelash-r",
                    "irides-l",
                    "irides-r",
                    "lower_lash-l",
                    "lower_lash-r",
                    "smile_lash-l",
                    "smile_lash-r",
                ],
                pad=36.0,
            )
            ed, ey = float(px.get("eyes_dx", 0.0)), float(px.get("eyes_dy", 0.0))
            if eye_b and "warp:DeformEyes" in obj_targets and (abs(ed) + abs(ey) > 0.1):
                if apply_2x2_9axis_warp(
                    r,
                    "Warp9AxEyes",
                    "DeformEyes",
                    eye_b,
                    lambda nx, ny, ed=ed, ey=ey: (nx * ed, -ny * ey, 1.0, 1.0, 1.0, 1.0, -nx * ny * 2.0),
                    need_rot_anchor=True,
                ):
                    p9_ok.append("Warp9AxEyes")

            # Plane +1.5: Eyebrows
            brow_b = union_bbox(qa_bboxes, ["eyebrow-l", "eyebrow-r"], pad=28.0)
            bd, by_ = float(px.get("brows_dx", 0.0)), float(px.get("brows_dy", 0.0))
            if brow_b and "warp:DeformBrows" in obj_targets and (abs(bd) + abs(by_) > 0.1):
                if apply_2x2_9axis_warp(
                    r,
                    "Warp9AxBrows",
                    "DeformBrows",
                    brow_b,
                    lambda nx, ny, bd=bd, by_=by_: (nx * bd, -ny * by_, 1.0, 1.0, 1.0, 1.0, -nx * ny * 2.0),
                    need_rot_anchor=True,
                ):
                    p9_ok.append("Warp9AxBrows")

            # Plane +2: Nose (subtle 3px forward relief on face sphere)
            nose_b = union_bbox(qa_bboxes, ["nose"], pad=28.0)
            nd, ny_ = float(px.get("nose_dx", 3.0)), float(px.get("nose_dy", 2.5))
            if nose_b and "nose" in by_name and (abs(nd) + abs(ny_) > 0.1):
                try:
                    if apply_2x2_9axis_warp(
                        r,
                        "Warp9AxNose",
                        None,
                        nose_b,
                        lambda nx, ny, nd=nd, ny_=ny_: (nx * nd, -ny * ny_, 1.0, 1.0, 1.0, 1.0, 0.0),
                        meshes=[by_name["nose"]],
                        need_rot_anchor=True,
                    ):
                        p9_ok.append("Warp9AxNose")
                except Exception as e:
                    diagnostics.setdefault("parallax_9axis_skipped", {})["Warp9AxNose"] = str(e)[:160]

            # Plane +2: Mouth (0.0 = strictly glued onto face skin)
            mouth_b = union_bbox(qa_bboxes, ["mouth", "lip_closed"], pad=32.0)
            md, my_ = float(px.get("mouth_dx", 0.0)), float(px.get("mouth_dy", 0.0))
            if mouth_b and "warp:DeformMouthShapeBoth" in obj_targets and (abs(md) + abs(my_) > 0.1):

                def _mouth_fn(nx, ny, md=md, my_=my_):
                    return nx * md, -ny * my_, 1.0, 1.0, 1.0, 1.0, 0.0

                if apply_2x2_9axis_warp(
                    r,
                    "Warp9AxMouth",
                    "DeformMouthShapeBoth",
                    mouth_b,
                    _mouth_fn,
                    need_rot_anchor=("ParamMouthX" not in vb_ok),
                ):
                    p9_ok.append("Warp9AxMouth")

            # Plane +1: Front Hair Crown (pure translation)
            fhd, fhy = float(px.get("front_hair_dx", 7.0)), float(px.get("front_hair_dy", 13.0))
            fh_b = union_bbox(qa_bboxes, ["front hair"], pad=32.0)
            if fh_b and "warp:DeformHairFrontPhysics" in obj_targets:
                if apply_2x2_9axis_warp(
                    r,
                    "Warp9AxFrontHair",
                    "DeformHairFrontPhysics",
                    fh_b,
                    lambda nx, ny, fhd=fhd, fhy=fhy: (nx * fhd, -ny * fhy, 1.0, 1.0, 1.0, 1.0, 0.0),
                    need_rot_anchor=True,
                ):
                    p9_ok.append("Warp9AxFrontHair")
        diagnostics["parallax_9axis_modules"] = p9_ok
        if spherical:
            filtered = {k: v for k, v in by_name.items() if k not in skip}
            diagnostics["spherical_xy_modules"] += apply_spherical_xy_rig(
                r,
                perform,
                union_bbox,
                filtered,
                obj_targets,
                qa_bboxes,
                overrides.get("cylindrical_x", {}),
                overrides.get("spherical_y", {}),
                overrides.get("spherical_xy", {}),
            )
        if cylindrical:
            diagnostics["cylindrical_x_modules"] += apply_cylindrical_x_rig(
                r, union_bbox, by_name, obj_targets, qa_bboxes, overrides.get("cylindrical_x", {}), skip, planned)

        # 2i. Continuous ±60° Extreme Side-Profile Perspective Extension via ParamAngleX2 (Cubism/VTS standard)
        # Keeps ParamAngleX strictly in [-30, +30] so native PSD2Live deformers & clipping masks never break
        if side_turn and flow_path:
            try:
                X2 = "ParamAngleX2"
                # Extra side-profile head warp wrapping CP1_HeadBase using 0.40x damped horizontal flow
                # (Naturally foreshortens face + both eyes together with zero nested-warp coordinate drift)
                if flow_path and flow_path.is_file() and "head_flow_applied" in diagnostics:
                    flow_data = json.loads(flow_path.read_text(encoding="utf-8"))
                    s60_extra = float(overrides.get("head_flow_scale", 0.72)) * 0.40
                    fields = flow_data.get("fields", {})
                    h_fields = {}
                    for entry in fields.values():
                        ek = entry.get("key", {})
                        if abs(float(ek.get(Y, 0.0))) < 0.5:
                            ax = float(ek.get(X, 0.0))
                            if abs(ax + 30.0) < 0.5:
                                h_fields[-30.0] = np.array(entry["displacement_px"], dtype=float) * s60_extra
                            elif abs(ax - 30.0) < 0.5:
                                h_fields[30.0] = np.array(entry["displacement_px"], dtype=float) * s60_extra
                    if h_fields:
                        perform(
                            r,
                            "canvas_warp",
                            id="WarpSide60Head",
                            name="WarpSide60Head",
                            meshes=[],
                            deformer_id="CP1_HeadBase",
                            add_to="parent_of_deformer",
                            bounds=dict(x=0, y=0, w=canvas_w, h=canvas_h),
                            rows=8,
                            columns=8,
                        )
                        perform(
                            r,
                            "keyform_apply",
                            changes=[
                                dict(op="seed", target="warp:WarpSide60Head", key={X2: v})
                                for v in (-30.0, 0.0, 30.0)
                            ],
                        )
                        for ax_val, grid in h_fields.items():
                            ops = []
                            idx = 0
                            for rr_i in range(grid.shape[0]):
                                for cc_i in range(grid.shape[1]):
                                    dx_n = float(grid[rr_i, cc_i, 0]) / canvas_w
                                    dy_n = float(grid[rr_i, cc_i, 1]) / canvas_h
                                    if abs(dx_n) + abs(dy_n) > 1e-5:
                                        ops.append(
                                            dict(
                                                type="translate",
                                                delta=[dx_n, dy_n],
                                                selection={"indices": [idx]},
                                            )
                                        )
                                    idx += 1
                            for j in range(0, len(ops), 16):
                                perform(
                                    r,
                                    "rig_deform",
                                    changes=[
                                        dict(
                                            target="warp:WarpSide60Head",
                                            key={X2: ax_val},
                                            operations=ops[j : j + 16],
                                        )
                                    ],
                                )
                        side60_ok.append("WarpSide60Head(±30°extra)")
            except Exception as e:
                diagnostics["side60_err"] = str(e)
        diagnostics["side60_modules"] = side60_ok

        perform(r, "project_save_as", path=str(out_dir / f"{psd_path.stem}.psd2live"))
        model_dir.mkdir()
        perform(r, "project_export_model", output_directory=str(model_dir))

    # Write expressions and inspect the exported package.
    print("[3/3] Checking exported files and writing SHA-256 manifest")
    m3_path = next(model_dir.glob("*.model3.json"))
    m3 = json.loads(m3_path.read_text(encoding="utf-8"))
    refs = m3["FileReferences"]
    stem = m3_path.name.replace(".model3.json", "")

    # Expression deltas are relative to neutral. Eye openness starts at one.
    extra_exps = [
        (
            "笑眼月牙",
            f"{stem}.smile_crescent.exp3.json",
            [
                {"Id": "ParamEyeLOpen", "Value": -1.0, "Blend": "Add"},
                {"Id": "ParamEyeROpen", "Value": -1.0, "Blend": "Add"},
                {"Id": "ParamEyeLSmile", "Value": 1.0, "Blend": "Add"},
                {"Id": "ParamEyeRSmile", "Value": 1.0, "Blend": "Add"},
                {"Id": "ParamMouthForm", "Value": 1.0, "Blend": "Add"},
                {"Id": "ParamMouthOpenY", "Value": 0.42, "Blend": "Add"},
            ],
        ),
        (
            "鼓腮生气",
            f"{stem}.pout_puff.exp3.json",
            [
                {"Id": "ParamCheekPuff", "Value": 1.0, "Blend": "Add"},
                {"Id": "ParamMouthX", "Value": -0.65, "Blend": "Add"},
                {"Id": "ParamMouthForm", "Value": -0.8, "Blend": "Add"},
                {"Id": "ParamBrowLForm", "Value": 1.0, "Blend": "Add"},
                {"Id": "ParamBrowRForm", "Value": 1.0, "Blend": "Add"},
            ],
        ),
        (
            "委屈低眉",
            f"{stem}.gentle_sad.exp3.json",
            [
                {"Id": "ParamBrowLForm", "Value": -1.0, "Blend": "Add"},
                {"Id": "ParamBrowRForm", "Value": -1.0, "Blend": "Add"},
                {"Id": "ParamEyeLOpen", "Value": -0.22, "Blend": "Add"},
                {"Id": "ParamEyeROpen", "Value": -0.22, "Blend": "Add"},
                {"Id": "ParamMouthForm", "Value": -0.9, "Blend": "Add"},
            ],
        ),
    ]
    exps = m3.setdefault("FileReferences", {}).setdefault("Expressions", [])
    for ename, efile, eparams in extra_exps:
        eparams = [item for item in eparams if item["Id"] in existing_params]
        if not eparams:
            continue
        (model_dir / efile).write_text(
            json.dumps(
                {"Type": "Live2D Expression", "FadeInTime": 0.22, "FadeOutTime": 0.22, "Parameters": eparams},
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        if not any(e.get("File") == efile for e in exps):
            exps.append({"Name": ename, "File": efile})
    m3_path.write_text(json.dumps(m3, ensure_ascii=False, indent=2), encoding="utf-8")

    # Generate a VTube Studio mapping for review in the host.
    vts_file = None
    if overrides.get("emit_vts_config", True):
        vts_params = [
            ("FaceAngleX", "ParamAngleX", -30, 30, -30, 30, 12),
            ("FaceAngleX", "ParamAngleX2", -45, 45, -30, 30, 14),
            ("FaceAngleY", "ParamAngleY", -30, 30, -30, 30, 12),
            ("FaceAngleZ", "ParamAngleZ", -30, 30, -30, 30, 12),
            ("FaceAngleX", "ParamBodyAngleX", -30, 30, -10, 10, 22),
            ("FaceAngleZ", "ParamBodyAngleZ", -30, 30, -10, 10, 22),
            ("EyeOpenLeft", "ParamEyeLOpen", 0, 1, 0, 1, 8),
            ("EyeOpenRight", "ParamEyeROpen", 0, 1, 0, 1, 8),
            ("EyeSmileLeft", "ParamEyeLSmile", 0, 1, 0, 1, 10),
            ("EyeSmileRight", "ParamEyeRSmile", 0, 1, 0, 1, 10),
            ("EyeLeftX", "ParamEyeBallX", -1, 1, -1, 1, 8),
            ("EyeLeftY", "ParamEyeBallY", -1, 1, -1, 1, 8),
            ("MouthOpen", "ParamMouthOpenY", 0, 1, 0, 1, 6),
            ("MouthSmile", "ParamMouthForm", 0, 1, -1, 1, 10),
            ("MouthX", "ParamMouthX", -1, 1, -1, 1, 10),
            ("CheekPuff", "ParamCheekPuff", 0, 1, 0, 1, 10),
            *brow_tracking(by_name),
        ]
        vts_cfg = {
            "Version": 1,
            "Name": stem,
            "ModelID": sha256_file(m3_path)[:32],
            "FileReferences": {
                "Icon": "",
                "Model": m3_path.name,
                "IdleAnimation": refs.get("Motions", {}).get("Idle", [{}])[0].get("File", ""),
            },
            "PhysicsSettings": {
                "Use": True,
                "UseLegacyPhysics": False,
                "Live2DPhysicsFPS": 60,
                "PhysicsStrength": 50,
                "WindStrength": 15,
            },
            "ParameterSettings": [
                {
                    "Folder": "",
                    "Name": f"{inp}->{outp}",
                    "Input": inp,
                    "InputRangeLower": il,
                    "InputRangeUpper": ih,
                    "OutputRangeLower": ol,
                    "OutputRangeUpper": oh,
                    "ClampInput": True,
                    "ClampOutput": True,
                    "UseBlinking": False,
                    "UseBreathing": False,
                    "OutputLive2D": outp,
                    "Smoothing": sm,
                    "Minimized": False,
                }
                for inp, outp, il, ih, ol, oh, sm in vts_params
                if outp in existing_params and not (planar and outp in (X, Y, "ParamAngleX2"))
                and not (cylindrical and outp == Y)
                and (outp != "ParamAngleX2" or len(side60_ok) > 1)
            ],
            "Hotkeys": [
                {
                    "HotkeyID": f"hk_{i}",
                    "Name": e["Name"],
                    "Action": "ToggleExpression",
                    "File": e["File"],
                    "AutoReset": False,
                }
                for i, e in enumerate(exps)
            ],
        }
        vts_path = model_dir / f"{stem}.vtube.json"
        vts_path.write_text(json.dumps(vts_cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        vts_file = vts_path.name

    refs = m3["FileReferences"]
    moc_bytes = (model_dir / refs["Moc"]).read_bytes()
    tex_sizes = [list(Image.open(model_dir / t).size) for t in refs["Textures"]]
    phys_cnt = (
        len(json.loads((model_dir / refs["Physics"]).read_text(encoding="utf-8")).get("PhysicsSettings", []))
        if refs.get("Physics")
        else 0
    )
    groups = {g["Name"]: g["Ids"] for g in m3.get("Groups", [])}
    audit = {
        "manifest": m3_path.name,
        "vtube_json": vts_file,
        "moc3_magic": moc_bytes[:4].decode("ascii", errors="replace"),
        "single_4k_atlas": len(tex_sizes) == 1 and tex_sizes[0] == [4096, 4096],
        "texture_sizes": tex_sizes,
        "physics_setting_count": phys_cnt,
        "expression_count": len(exps),
        "vts_files_present": (
            moc_bytes[:4] == b"MOC3" and "EyeBlink" in groups and "LipSync" in groups and vts_file is not None
        ),
    }

    if audit["moc3_magic"] != "MOC3":
        raise ValueError("Missing MOC3 file signature")
    files = [refs["Moc"], *refs["Textures"]]
    files += [refs[k] for k in ("Physics", "DisplayInfo", "Pose", "UserData") if refs.get(k)]
    files += [entry["File"] for entry in exps]
    files += [motion["File"] for group in refs.get("Motions", {}).values() for motion in group]
    for name in files:
        path = model_dir / name
        if not path.is_file() or path.stat().st_size == 0:
            raise FileNotFoundError(path)
    checksums = {
        p.relative_to(model_dir).as_posix(): {"bytes": p.stat().st_size, "sha256": sha256_file(p)}
        for p in sorted(model_dir.rglob("*"))
        if p.is_file()
    }
    summary = {"psd": psd_path.name, "qa_gate_passed": True, "diagnostics": diagnostics, "audit": audit}
    for filename, data in [("SHA256SUMS.json", checksums), ("summary.json", summary)]:
        (out_dir / filename).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Exported {m3_path} ({phys_cnt} physics groups, {len(exps)} expressions)")
    return summary


def brow_tracking(meshes):
    """PSD2Live can supply both Y parameters even on a portrait without brow meshes."""
    return [
        (inp, f"ParamBrow{side}Y", -1, 1, -1, 1, 12)
        for side, inp in (("L", "BrowLeftY"), ("R", "BrowRightY"))
        if f"eyebrow-{side.lower()}" in meshes
    ]


def bind_brow_form(r, mesh_id, side, param, tilt):
    """Tilt the brow in its parent's space, leaving native Y keys on the mesh."""
    name = f"WarpVBBrow{side}"
    target = f"warp:{name}"
    # DeformBrowShape can be a unit warp. A PSD pixel rectangle is invalid there.
    perform(r, "rig_create_warp", id=name, name=name, targets=[f"mesh:{mesh_id}"],
            rows=2, columns=2, fit_local=True)
    # Fitting aligns samples to the parent. Bezier control counts can differ
    # from the lattice indexed by rig_deform. Resample before adding tilt.
    perform(r, "warp_set_topology", target=target, rows=2, columns=2)
    bounds = get_mesh_bounds(r, mesh_id)
    left, top, right, bottom = bounds
    if not (-0.001 <= left < right <= 1.001 and -0.001 <= top < bottom <= 1.001):
        raise ValueError(f"{name}: brow mesh outside fitted warp: {bounds}")

    perform(r, "keyform_apply", changes=[
        dict(op="seed", target=target, key={param: v}) for v in (-1.0, 0.0, 1.0)
    ])
    if not tilt:
        return
    # The character's left brow is on screen right. Keep the center column fixed.
    inner, outer = [0, 3, 6], [2, 5, 8]
    if side == "R":
        inner, outer = outer, inner
    perform(r, "rig_deform", changes=[
        dict(target=target, key={param: value}, operations=[
            dict(type="translate", delta=[0.0, tilt * dy_in], selection={"indices": inner}),
            dict(type="translate", delta=[0.0, tilt * dy_out], selection={"indices": outer}),
        ])
        for value, dy_in, dy_out in ((-1.0, -1.0, 0.7), (1.0, 1.1, -0.6))
    ])


def main(argv=None):
    import sys
    if argv is None:
        argv = sys.argv[1:]
    if argv[:1] == ["live"]:
        from live_workflow import main as live_main
        return live_main(argv[1:])
    ap = argparse.ArgumentParser(description=__doc__)
    source = ap.add_mutually_exclusive_group(required=True)
    source.add_argument("--psd", type=Path, help="Layered PSD with a .psd.json sidecar")
    source.add_argument("--image", type=Path, help="Portrait to analyze and decompose according to a visual plan")
    ap.add_argument("--route", choices=["illustration", "character"],
                    help="Layered illustration loop or editable character rig. Explicit image routes include review.")
    ap.add_argument("--native-loop", action="store_true",
                    help="Also export the illustration loop to a Cubism model and motion via PSD2Live")
    planner = ap.add_mutually_exclusive_group()
    planner.add_argument("--llm", action="store_true", help="Ask the configured vision LLM to plan this portrait")
    planner.add_argument("--plan", type=Path, help="Use an existing JSON layer plan instead of calling the LLM")
    ap.add_argument("--reuse-parts", type=Path, help="Previous nb3/ directory for matching cached layers")
    ap.add_argument("--intent",
                    help="Desired motions, level of detail and character-specific constraints")
    ap.add_argument("--max-requests", type=int, default=48, help="NB3 request budget for this run, not a layer limit")
    ap.add_argument("--nb3", action="store_true", help="Send missing layer requests to NB3_BASE_URL (may incur charges)")
    ap.add_argument("--stop-after", choices=["plan", "review", "psd", "export"], default="export")
    ap.add_argument("--supervise", action="store_true", help="Send pending rough boards to the vision planner")
    ap.add_argument("--max-reviews", type=int, default=12, help="Vision review request limit per run")
    ap.add_argument("--refine", action="store_true", help="Send flagged rough layers to NB3 for local repairs")
    ap.add_argument("--focus", type=int, nargs=4, metavar=("L", "T", "R", "B"),
                    help="Inspect this extra detail on the full canvas (0..1000)")
    ap.add_argument("--accept-review", action="store_true", help="Use the reviewed selection after visual inspection")
    ap.add_argument("--editor", type=Path, help="Path to PSD2Live.exe (or set PSD2LIVE_EXE)")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--flow", type=Path, help="Optional flow.json generated by fit_grid.py")
    ap.add_argument("--head-mode", choices=["planar", "parallax", "cylindrical-x", "spherical-xy"],
                    help="Choose one head driver, including the combined spherical XY projection")
    ap.add_argument("--ref", type=Path, help="Optional neutral reference used by the pixel gate")
    ap.add_argument("--overrides", type=Path, default=HERE / "rig.json")
    ap.add_argument("--semantic-manifest", type=Path,
                    help="Strict per-layer and overlap audit before binding. See 'live --help'.")
    args = ap.parse_args(argv)
    scene = args.route == "illustration"
    if args.intent is None:
        args.intent = ("Fixed composition with a gentle seamless loop" if scene else
                       "Live2D portrait for expressions, speech and head motion")
    review = args.stop_after == "review"
    if review and not args.route:
        ap.error("--stop-after review requires --route illustration or character")
    if (args.supervise or args.refine or args.focus) and not review:
        ap.error("--supervise, --refine and --focus require --stop-after review")
    if args.focus:
        l, t, r, b = args.focus
        if not (0 <= l < r <= 1000 and 0 <= t < b <= 1000):
            ap.error("--focus needs left top right bottom on the 0..1000 canvas")
    if args.refine and (args.nb3 or args.supervise or args.llm):
        ap.error("Inspect the review first. Run --refine separately from --nb3, --llm and --supervise.")
    finishing = bool(args.image and args.route and args.stop_after in ("psd", "export"))
    if args.accept_review != finishing:
        ap.error("For a routed image build, inspect --stop-after review before using --accept-review for PSD or export")
    if finishing and (args.nb3 or args.llm):
        ap.error("Final assembly uses existing reviewed layers. Remove --nb3 and --llm.")
    if args.native_loop and (not scene or args.stop_after != "export"):
        ap.error("--native-loop requires --route illustration and the export stage")
    if scene and (args.flow or args.head_mode):
        ap.error("Head drivers belong to the character route")
    if scene and args.editor and not args.native_loop:
        ap.error("For illustration, use --native-loop with --editor")
    if args.native_loop:
        if args.editor:
            os.environ["PSD2LIVE_EXE"] = str(args.editor)
        try:
            editor_path()
        except FileNotFoundError as exc:
            ap.error(str(exc))
    if args.psd:
        sidecar = Path(str(args.psd) + ".json")
        if sidecar.is_file():
            try:
                meta = json.loads(sidecar.read_text("utf-8-sig"))
            except (OSError, ValueError) as exc:
                ap.error(str(exc))
            if not isinstance(meta, dict):
                ap.error("Expected an object in the PSD sidecar")
            route = meta.get("route")
            if route and route != (args.route or "character"):
                ap.error("PSD route mismatch. Check --route and the PSD sidecar.")
    if args.psd and (args.nb3 or args.llm or args.plan or args.reuse_parts or args.stop_after != "export"):
        ap.error("Planning and decomposition options require --image")
    if args.nb3 and args.stop_after == "plan":
        ap.error("--stop-after plan does not generate images. Remove --nb3.")
    if args.flow and args.stop_after != "export":
        ap.error("--flow applies only to export")
    if args.head_mode and args.stop_after != "export":
        ap.error("--head-mode applies only to export")
    if args.stop_after == "export" and not scene:
        try:
            select_mode(json.loads(args.overrides.read_text(encoding="utf-8-sig")), args.flow, args.head_mode)
        except (OSError, ValueError) as exc:
            ap.error(str(exc))
        if args.editor:
            os.environ["PSD2LIVE_EXE"] = str(args.editor)
        try:
            editor_path()
        except FileNotFoundError as exc:
            ap.error(str(exc))
        for file in (args.flow, args.overrides):
            if file and not file.is_file():
                ap.error(f"File not found: {file}")
    if args.ref and not args.ref.is_file():
        ap.error(f"Reference not found: {args.ref}")
    psd = args.psd
    def check_materials():
        if args.semantic_manifest:
            from semantic_audit import gate
            try:
                gate(args.semantic_manifest, psd, args.out / "qa_gate")
            except (OSError, ValueError, TypeError, KeyError) as exc:
                ap.error(str(exc))

    if args.image:
        from nb3 import prepare_psd

        try:
            psd = prepare_psd(args)
        except (OSError, ValueError, RuntimeError) as exc:
            ap.error(str(exc))
        if args.stop_after in ("plan", "review"):
            return
        if args.stop_after == "psd":
            check_materials()
            if not run_qa_gate(psd, args.out / "qa_gate", args.ref)["gate_passed"]:
                ap.error("Inspect qa_gate/QA_gate_report.json before rigging")
            print(f"PSD ready: {psd}")
            return
    elif args.out.exists() and any(args.out.iterdir()):
        ap.error("--out must be empty or not yet exist")
    check_materials()
    if scene:
        from illustration import export_loop

        try:
            if not run_qa_gate(psd, args.out / "qa_gate", args.ref)["gate_passed"]:
                ap.error("Inspect qa_gate/QA_gate_report.json before previewing")
            export_loop(psd, args.out, args.native_loop)
        except (OSError, ValueError, RuntimeError) as exc:
            ap.error(str(exc))
        return
    run_pipeline(psd, args.out, args.overrides, args.flow, args.ref, args.head_mode)


if __name__ == "__main__":
    main()
