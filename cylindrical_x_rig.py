"""Horizontal turn over the planar baseline. All distances use the measured face width."""

import math
from hashlib import sha256

from editor import perform


def cyl_proj_dx(x, cx, radius, theta, offset, near_expand_k=0.022):
    if theta == 0:
        return 0.0
    # Match the projected center on both sides. Only the receding half needs
    # full perspective compression. Keep the near iris close to its rest width.
    if (x - cx) * theta < 0:
        return radius * math.sin(theta) - offset + near_expand_k * (x - cx)
    # Extend the boundary displacement over padding. Clamping the final position
    # instead would collapse adjacent columns outside the visible cylinder.
    u = max(-0.96, min(0.96, (x - cx) / radius))
    angle = max(-0.48 * math.pi, min(0.48 * math.pi, math.asin(u) + theta))
    return radius * (math.sin(angle) - u) - offset


def apply_x_warp(r, name, box, cols, rows, displacement, *, deformer=None, mesh=None):
    target = f"warp:{name}"
    parent = (dict(meshes=[mesh], add_to="parent_of_selected") if mesh else
              dict(meshes=[], deformer_id=deformer, add_to="parent_of_deformer"))
    w, h = box["w"], box["h"]
    # This single warp directly wraps a mesh or facial deformer. Its control
    # points and the projection must share the original portrait coordinates.
    perform(r, "canvas_rotation", id="Anchor_" + name, name="Anchor_" + name,
            origin=[0, 0], angle=0, **parent)
    perform(r, "canvas_warp", id=name, name=name, bounds=box, rows=rows, columns=cols, **parent)
    perform(r, "keyform_apply", changes=[
        dict(op="seed", target=target, key={"ParamAngleX": x}) for x in (-30, 0, 30)
    ])
    for sign in (-1, 1):
        ops = []
        for row in range(rows + 1):
            last = -math.inf
            for col in range(cols + 1):
                u, v = col / cols, row / rows
                dx = round(displacement(box["x"] + u * w, u, v, sign) / w, 6)
                if not math.isfinite(dx) or u + dx <= last:
                    raise ValueError(f"Folded horizontal grid in {name}. Reduce cylindrical rotation.")
                last = u + dx
                ops.append(dict(type="translate", delta=[dx, 0], selection={"indices": [row * (cols + 1) + col]}))
        for i in range(0, len(ops), 16):
            change = dict(target=target, key={"ParamAngleX": sign * 30}, operations=ops[i:i + 16])
            result = perform(r, "rig_deform", changes=[change])
            if not result.get("data", {}).get("geometry_diagnostics", {}).get("safe", True):
                raise ValueError(f"Unsafe cylindrical geometry in {name}")


def apply_cylindrical_x_rig(r, union_bbox, meshes, targets, boxes, cfg, skip, planned, *, only=None):
    if "face" not in boxes or "warp:DeformFaceContour" not in targets:
        raise ValueError("Cylindrical turns require a face layer and its contour deformer")
    l, t, right, bottom = boxes["face"]
    width, cx = right - l, (l + right) / 2
    radius = width * cfg.get("cylinder_radius_ratio", 0.485)
    theta = math.radians(cfg.get("dtheta_deg", 13.8))
    if radius <= 0 or not 0 < theta < math.pi / 2:
        raise ValueError("Use a positive cylinder radius and a turn between 0 and 90 degrees")
    offset = radius * math.sin(theta) * cfg.get("center_offset_ratio", 0.34)
    applied = []

    def front(x, u, v, sign):
        return cyl_proj_dx(x, cx, radius, sign * theta, sign * offset, cfg.get("near_expand_k", 0.022))

    def contour(x, u, v, sign):
        side = max(-1, min(1, 2 * (x - cx) * sign / width))
        chin = cfg.get("face_chin_shift_ratio", 0.053)
        center = chin * (0.48 + 0.52 * v)
        cheek = cfg.get("face_far_cheek_ratio", 0.019)
        temple = cfg.get("face_far_temple_tuck", -0.016)
        if side < 0:
            edge = cfg.get("face_near_shift_ratio", 0.028) * (0.45 + 0.55 * v)
        elif v <= 0.45:
            edge = temple * (1 - 0.35 * v / 0.45)
        elif v <= 0.72:
            edge = temple * 0.65 + (cheek - temple * 0.65) * (v - 0.45) / 0.27
        else:
            edge = cheek + (chin * 0.78 - cheek) * (v - 0.72) / 0.28
        return sign * width * (center + abs(side) * (edge - center))

    def add(name, layers, cols, rows, fn, pad, deformer=None, *, explicit=False):
        layer = layers[0]
        if only is not None and (deformer or layer not in only):
            return
        if not deformer and not explicit and "cylindrical_turn" in planned.get(layer, {}):
            return
        box = union_bbox(boxes, layers, pad=pad)
        if not box or (deformer and f"warp:{deformer}" not in targets):
            return
        if not deformer and (layers[0] not in meshes or layers[0] in skip):
            return
        apply_x_warp(r, name, box, cols, rows, fn, deformer=deformer,
                     mesh=None if deformer else meshes[layers[0]])
        applied.append(name)

    eyes = [f"{part}-{side}" for part in ("eyewhite", "irides", "eyelash", "lower_lash", "smile_lash")
            for side in ("l", "r")]
    add("WarpXFace", ["face"], 6, 4, contour, 12, "DeformFaceContour")
    add("WarpXEyes", eyes, 6, 2, front, 30, "DeformEyes")
    add("WarpXBrows", ["eyebrow-l", "eyebrow-r"], 6, 2, front, 24, "DeformBrows")
    add("WarpXNose", ["nose"], 2, 2, lambda *a: front(*a) * cfg.get("nose_lead_mult", 1.08), 24)
    add("WarpXMouth", ["mouth", "lip_closed"], 4, 2, lambda *a: front(*a) * cfg.get("mouth_mult", 0.96),
        28, "DeformMouthShapeBoth")
    add("WarpXFrontHair", ["front hair"], 6, 2, front, 24, "DeformHairFrontPhysics")
    for layer in ("bang_l", "bang_c", "bang_r"):
        add("WarpX_" + layer, [layer], 4, 2, front, 18)

    for layer, spec in planned.items():
        if spec.get("cylindrical_turn") == "project":
            token = sha256(layer.encode("utf-8")).hexdigest()[:16]
            add("WarpXPlanned_" + token, [layer], 4, 2, front, 18, explicit=True)

    # Each independently bound mesh gets its own projection.
    for layer, (x0, y0, x1, y1) in boxes.items():
        kind = layer.removesuffix("_l").removesuffix("_r")
        left = (x0 + x1) / 2 < cx
        span = x1 - x0 + 40
        if layer in ("ears-l", "ears-r"):
            if (y0 + y1) / 2 >= (t + bottom) / 2 - (y1 - y0) / 4:
                continue
            kind = "ear"
        if kind not in ("ear", "bow", "ribbon", "side_hair", "back hair", "back_strand", "twintail"):
            continue

        def shift(x, u, v, sign):
            near = left == (sign > 0)
            if kind == "side_hair":
                outer = 1 - u if left else u
                if near:
                    return sign * width * (0.048 + (0.031 - 0.048) * 0.75 * v)
                return sign * width * (0.011 - 0.033 * outer)
            if kind in ("bow", "ribbon"):
                scale = width * 0.015 if near else -span * 0.18
                return sign * width * (0.052 if near else -0.028) + (u - 0.5) * scale
            if kind == "ear":
                base = -sign * width * (0.032 if near else 0.044)
                return base * (1 - 0.30 * v) + (u - 0.5) * span * (0.04 if near else -0.10)
            return sign * width * {"back hair": -0.056, "back_strand": -0.042, "twintail": -0.032}[kind]

        size = 3 if kind == "side_hair" else 2
        add("WarpX_" + layer.replace(" ", "_"), [layer], size, size, shift, 20)
    return applied
