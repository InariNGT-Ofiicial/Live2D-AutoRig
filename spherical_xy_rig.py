"""Compose nine authored X/Y head poses with shared facial and hair controls."""

import math
from cylindrical_x_rig import cyl_proj_dx


def merge_settings(defaults, custom):
    """Allow a partial override of a profile without losing sibling controls."""
    merged = dict(defaults)
    for key, value in custom.items():
        if isinstance(value, dict) and isinstance(defaults.get(key), dict):
            value = merge_settings(defaults[key], value)
        merged[key] = value
    return merged


def apply_xy_warp(
    r,
    perform,
    warp_id: str,
    bounds: dict,
    cols: int,
    rows: int,
    xy_fn,
    deformer_id: str | None = None,
    meshes: list[str] | None = None,
) -> bool:
    """Create Anchor_<warp_id> (0-deg rot at [0,0]) + rows x cols canvas_warp over all 9 (ParamAngleX, ParamAngleY) keys."""
    X, Y = "ParamAngleX", "ParamAngleY"
    aid = f"Anchor_{warp_id}"
    if meshes:
        perform(
            r,
            "canvas_rotation",
            id=aid,
            name=aid,
            meshes=meshes,
            add_to="parent_of_selected",
            origin=[0.0, 0.0],
            angle=0.0,
        )
        perform(
            r,
            "canvas_warp",
            id=warp_id,
            name=warp_id,
            meshes=meshes,
            add_to="parent_of_selected",
            bounds=bounds,
            rows=rows,
            columns=cols,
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
            origin=[0.0, 0.0],
            angle=0.0,
        )
        perform(
            r,
            "canvas_warp",
            id=warp_id,
            name=warp_id,
            meshes=[],
            deformer_id=deformer_id,
            add_to="parent_of_deformer",
            bounds=bounds,
            rows=rows,
            columns=cols,
        )

    wt = f"warp:{warp_id}"
    keys = [{X: ax, Y: ay} for ay in (-30.0, 0.0, 30.0) for ax in (-30.0, 0.0, 30.0)]
    perform(r, "keyform_apply", changes=[dict(op="seed", target=wt, key=k) for k in keys])
    bx, by, bw, bh = float(bounds["x"]), float(bounds["y"]), float(bounds["w"]), float(bounds["h"])
    for k in keys:
        nx, ny = k[X] / 30.0, k[Y] / 30.0
        if abs(nx) < 1e-6 and abs(ny) < 1e-6:
            continue
        ops = []
        for rr in range(rows + 1):
            v = rr / float(rows)
            y_px = by + v * bh
            for cc in range(cols + 1):
                u = cc / float(cols)
                x_px = bx + u * bw
                dx_px, dy_px = xy_fn(x_px, y_px, u, v, nx, ny)
                du, dv = dx_px / bw, dy_px / bh
                if abs(du) + abs(dv) > 1e-5:
                    ops.append(
                        dict(
                            type="translate",
                            delta=[round(du, 6), round(dv, 6)],
                            selection={"indices": [rr * (cols + 1) + cc]},
                        )
                    )
        for j in range(0, len(ops), 16):
            res = perform(r, "rig_deform", changes=[dict(target=wt, key=k, operations=ops[j : j + 16])])
            diag = res.get("data", {}).get("geometry_diagnostics", {})
            if diag and not diag.get("safe", True):
                raise ValueError(f"Unsafe XY geometry in {warp_id} at {k}")
    return True


def apply_spherical_xy_rig(
    r,
    perform,
    union_bbox,
    by_name: dict,
    obj_targets: set,
    qa_bboxes: dict,
    x_cfg: dict,
    y_cfg: dict,
    xy_cfg: dict,
) -> list[str]:
    """Independent meshes can be processed first, before their local physics joints."""
    applied = []
    if "face" not in qa_bboxes:
        return applied

    fl, ft, fr, fb = qa_bboxes["face"]
    face_w = fr - fl
    face_h = fb - ft
    if min(face_w, face_h) <= 0:
        raise ValueError("Empty face bounds")
    cx = (fl + fr) * 0.5
    face_cy = (ft + fb) * 0.5

    # Yaw around the cylindrical face.
    rad = face_w * float(x_cfg.get("cylinder_radius_ratio", 0.485))
    dtheta_rad = math.radians(float(x_cfg.get("dtheta_deg", 13.8)))
    near_expand_k = float(x_cfg.get("near_expand_k", 0.022))
    center_off = rad * math.sin(dtheta_rad) * float(x_cfg.get("center_offset_ratio", 0.34))

    # Pitch around the curved brow line.
    amp_y = face_h * float(y_cfg.get("base_amp_y_ratio", 0.053))
    up_boost = float(y_cfg.get("up_pitch_boost", 1.50))
    arc_px = face_h * float(y_cfg.get("spherical_arc_ratio", 0.0085))
    y_crown_top = ft - face_h * 0.14
    y_brow_line = ft + face_h * 0.52

    # Dampen diagonal extremes independently of the four cardinal poses.
    c_damp = float(xy_cfg.get("corner_damp", 0.93))

    def c_mul(nx: float, ny: float) -> float:
        return c_damp if (abs(nx) > 0.5 and abs(ny) > 0.5) else 1.0

    def front_cyl_x(x_px: float, nx: float) -> float:
        if abs(nx) < 1e-6:
            return 0.0
        dx = cyl_proj_dx(x_px, cx, rad, nx * dtheta_rad, nx * center_off, near_expand_k=near_expand_k)
        # Keep the projection of the far edge of the padded XY cage.
        return dx - nx * max(0.0, nx * (x_px - cx) - 0.96 * rad)

    # Offsets in thousandths of face width / height. Use shared eye and brow
    # offsets so rotation never changes the separation of the two layers.
    offsets = xy_cfg.get("feature_offsets", {})
    projection = xy_cfg.get("projection", {})
    profile = xy_cfg.get("profile", {})

    def adjust(group, nx, ny, dx, dy):
        yaw = offsets.get("yaw", {}).get(group, 0.0)
        pitch = offsets.get("up" if ny > 0 else "down", {}).get(group, 0.0)
        # Pitch at the corners has its own depth term so looking diagonally
        # upward need not flatten the straight-up view, or vice versa.
        if nx and ny:
            dy += face_h * projection.get("upper" if ny > 0 else "lower", 0.0) / 1000.0
            dx += nx * face_w * projection.get("side", 0.0) / 1000.0
            if group == "nose":
                dx += nx * face_w * projection.get("nose_arc", 0.0) / 1000.0
        cm = c_mul(nx, ny)
        return ((dx + nx * face_w * yaw / 1000.0) * cm, (dy + abs(ny) * face_h * pitch / 1000.0) * cm)

    def eye_plane(x, nx, ny, dy):
        depth = projection.get("eye_depth", 1.0)
        middle = front_cyl_x(cx, nx)
        dx = middle + depth * (front_cyl_x(x, nx) - middle)
        dy += (x - cx) * nx * max(ny, 0.0) * projection.get("tilt", 0.0)
        return adjust("eye", nx, ny, dx, dy)

    def sph_arc_dy(x_px: float, ny: float) -> float:
        if abs(ny) < 1e-6:
            return 0.0
        nx_u = max(-1.0, min(1.0, (x_px - cx) / (face_w * 0.5)))
        b = 1.35 if ny > 0 else 1.0
        return -ny * arc_px * b * (0.55 - nx_u * nx_u)

    def front_hair_dy(x_px: float, y_px: float, ny: float) -> float:
        if abs(ny) < 1e-6:
            return 0.0
        t = max(0.0, min(1.0, (y_px - y_crown_top) / max(1.0, y_brow_line - y_crown_top)))
        if ny > 0:
            amp_u = amp_y * up_boost
            base = -amp_u * (0.38 + 0.60 * t) * ny
        else:
            base = amp_y * (0.58 + 0.38 * t) * (-ny)
        return base + sph_arc_dy(x_px, ny) * (0.35 + 0.65 * t)

    # 1. Face Contour
    if "warp:DeformFaceContour" in obj_targets:
        pad = 12.0
        fbnd = dict(
            x=round(fl - pad, 1),
            y=round(ft - pad, 1),
            w=round(face_w + 2 * pad, 1),
            h=round(face_h + 2 * pad, 1),
        )
        chin_shift = face_w * float(x_cfg.get("face_chin_shift_ratio", 0.053))
        near_jaw_in = face_w * float(x_cfg.get("face_near_shift_ratio", 0.028))
        far_cheek_hold = face_w * float(x_cfg.get("face_far_cheek_ratio", 0.019))
        far_temple_in = face_w * float(x_cfg.get("face_far_temple_tuck", -0.016))
        up_slim = face_w * float(y_cfg.get("face_up_cheek_slim", 0.014))
        dn_slim = face_w * float(y_cfg.get("face_down_jaw_slim", 0.022))

        def face_xy(x_px, y_px, u, v, nx, ny):
            cm = c_mul(nx, ny)
            dx_x = 0.0
            if abs(nx) > 1e-6:
                sign = 1.0 if nx > 0 else -1.0
                s = max(-1.0, min(1.0, ((x_px - cx) / (face_w * 0.5)) * sign))
                mid_shift = chin_shift * (0.48 + 0.52 * v)
                near_edge = near_jaw_in * (0.45 + 0.55 * v)
                if v <= 0.45:
                    t = v / 0.45
                    far_edge = far_temple_in * (1.0 - 0.35 * t)
                elif v <= 0.72:
                    t = (v - 0.45) / 0.27
                    far_edge = (far_temple_in * 0.65) * (1.0 - t) + far_cheek_hold * t
                else:
                    t = (v - 0.72) / 0.28
                    far_edge = far_cheek_hold * (1.0 - t) + (chin_shift * 0.78) * t
                w = -s if s < 0 else s
                mag = mid_shift * (1.0 - w) + (near_edge if s < 0 else far_edge) * w
                dx_x = sign * mag * abs(nx)
                if profile:
                    # The central chin projects more than the jaw, with an
                    # independently supported cheek on each side of the eye line.
                    jaw = max(0.0, min(1.0, (v - 0.64) / 0.36))
                    near = profile["near_skin"] * (1.0 - 0.52 * jaw)
                    far = profile["far_skin"] - 0.023 * jaw
                    core = (1.0 - abs(s)) ** 1.8
                    center = profile["chin"] * (0.57 + 0.43 * v)
                    dx_x = nx * face_w * ((near if s < 0 else far) * (1 - core) + center * core)

            dx_y, dy_y = 0.0, 0.0
            if abs(ny) > 1e-6:
                nx_u = max(-1.0, min(1.0, (x_px - cx) / (face_w * 0.5)))
                if ny > 0:
                    amp_u = amp_y * up_boost
                    w_v = max(0.0, (v - 0.35) / 0.65)
                    dx_y = -nx_u * up_slim * w_v * ny

                    dy_y = (-amp_u * (0.68 - 0.10 * v)) * ny + sph_arc_dy(x_px, ny) * 0.40
                else:
                    w_v = max(0.0, (v - 0.45) / 0.55)
                    dx_y = -nx_u * dn_slim * (w_v**1.2) * (-ny)
                    chin_tip = (1.0 - nx_u * nx_u) * (0.14 * amp_y) * max(0.0, (v - 0.65) / 0.35)
                    dy_y = (amp_y * (0.62 - 0.12 * v) + chin_tip) * (-ny) + sph_arc_dy(x_px, ny) * 0.35
            return (dx_x + dx_y) * cm, dy_y * cm

        if apply_xy_warp(
            r, perform, "WarpXYFace", fbnd, cols=6, rows=4, xy_fn=face_xy, deformer_id="DeformFaceContour"
        ):
            applied.append("WarpXYFace(4x6)")

    # 2. Eyes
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
        pad=30.0,
    )
    if eye_b and "warp:DeformEyes" in obj_targets:
        eye_mult = float(y_cfg.get("eyes_depth_y", 0.96))
        eye_comp = float(y_cfg.get("eyes_vertical_compress", 0.055))
        ey_bh = eye_b["h"]

        def eyes_xy(x_px, y_px, u, v, nx, ny, bh=ey_bh):
            dy = 0.0
            if abs(ny) > 1e-6:
                ay_eff = amp_y * (up_boost if ny > 0 else 1.0)
                comp_k = eye_comp * (1.25 if ny > 0 else 1.0)
                dy = -ny * ay_eff * eye_mult + (0.5 - v) * bh * comp_k * abs(ny) + sph_arc_dy(x_px, ny) * 1.00
            return eye_plane(x_px, nx, ny, dy)

        if apply_xy_warp(
            r, perform, "WarpXYEyes", eye_b, cols=6, rows=2, xy_fn=eyes_xy, deformer_id="DeformEyes"
        ):
            applied.append("WarpXYEyes(2x6)")

    # 3. Eyebrows
    brow_b = union_bbox(qa_bboxes, ["eyebrow-l", "eyebrow-r"], pad=24.0)
    if brow_b and "warp:DeformBrows" in obj_targets:
        brow_mult = float(y_cfg.get("brows_depth_y", 0.98))

        def brows_xy(x_px, y_px, u, v, nx, ny):
            ay_eff = amp_y * (up_boost if ny > 0 else 1.0)
            dy = (-ny * ay_eff * brow_mult + sph_arc_dy(x_px, ny) * 1.00) if abs(ny) > 1e-6 else 0.0
            return eye_plane(x_px, nx, ny, dy)

        if apply_xy_warp(
            r, perform, "WarpXYBrows", brow_b, cols=6, rows=2, xy_fn=brows_xy, deformer_id="DeformBrows"
        ):
            applied.append("WarpXYBrows(2x6)")

    # 4. Nose
    nose_b = union_bbox(qa_bboxes, ["nose"], pad=24.0)
    if nose_b and "nose" in by_name:
        n_lead_x = float(x_cfg.get("nose_lead_mult", 1.08))
        n_lead_y = float(y_cfg.get("nose_depth_y", 1.14))

        def nose_xy(x_px, y_px, u, v, nx, ny):
            ay_eff = amp_y * (up_boost if ny > 0 else 1.0)
            return adjust("nose", nx, ny, front_cyl_x(x_px, nx) * n_lead_x, -ny * ay_eff * n_lead_y)

        if apply_xy_warp(
            r, perform, "WarpXYNose", nose_b, cols=2, rows=2, xy_fn=nose_xy, meshes=[by_name["nose"]]
        ):
            applied.append("WarpXYNose")

    # 5. Mouth
    mouth_b = union_bbox(qa_bboxes, ["mouth", "lip_closed"], pad=28.0)
    if mouth_b and "warp:DeformMouthShapeBoth" in obj_targets:
        m_mx = float(x_cfg.get("mouth_mult", 0.96))
        m_my = float(y_cfg.get("mouth_depth_y", 0.88))

        def mouth_xy(x_px, y_px, u, v, nx, ny):
            dx = front_cyl_x(x_px, nx) * m_mx
            ay_eff = amp_y * (up_boost if ny > 0 else 1.0)
            dy = (-ny * ay_eff * m_my + sph_arc_dy(x_px, ny) * 0.65) if abs(ny) > 1e-6 else 0.0
            return adjust("lip", nx, ny, dx, dy)

        if apply_xy_warp(
            r,
            perform,
            "WarpXYMouth",
            mouth_b,
            cols=4,
            rows=2,
            xy_fn=mouth_xy,
            deformer_id="DeformMouthShapeBoth",
        ):
            applied.append("WarpXYMouth(2x4)")

    # 6. Use a common portrait grid for the cap and bangs. A cylindrical
    # projection outside the face radius would pull the far temple backwards.
    crown = xy_cfg.get("crown", {})

    def sat(t):
        return max(0.0, min(1.0, t))

    def scalp_x(x, y, nx):
        near = (x - cx) * nx < 0
        edge = crown["near" if near else "far"]
        u = sat(abs(x - cx) / (0.40 * face_w))
        taper = (1 - u * u) ** 2
        if crown.get("root_lock"):
            taper = 1.0 - 0.40 * u - (0.6 * u * u)
        if crown.get("align_sides"):
            # A broad parting keeps the thin center lock continuous when
            # its triangles span both sides of the crown midline.
            taper = 1.0 - u**2.4
        height = sat((y - ft + 0.16 * face_h) / (0.34 * face_h))
        return nx * face_w * (edge + (crown["center"] - edge) * taper) * (0.32 + 0.68 * height)

    hair_grid = dict(x=cx - 0.60 * face_w, y=ft - 0.16 * face_h, w=1.20 * face_w, h=0.80 * face_h)

    def hair_front_xy(x_px, y_px, u, v, nx, ny):
        cm = c_mul(nx, ny)
        dy = front_hair_dy(x_px, y_px, ny)
        # Follow the brow line at the tips. Keep the shared crown seam fixed.
        t = min(1.0, max(0.0, (y_px - (ft + 0.20 * face_h)) / (0.34 * face_h)))
        if ny > 0 and nx:
            dy += t * (
                face_h * projection.get("upper", 0.0) / 1000.0
                + nx * (x_px - cx) * projection.get("tilt", 0.0) * 0.65
            )
        elif ny < 0:
            dy += t * offsets.get("down", {}).get("eye", 0.0) * face_h / 1000.0
        if crown:
            return scalp_x(x_px, y_px, nx) * cm, dy * cm
        extra = profile.get("fringe", 0.0) * face_w * nx * max(0.0, 1.0 - ((x_px - cx) / (0.54 * face_w)) ** 2)
        return (front_cyl_x(x_px, nx) + extra) * cm, dy * cm

    fh_b = union_bbox(qa_bboxes, ["front hair"], pad=24.0)
    if crown and fh_b and "front hair" in by_name:
        if apply_xy_warp(
            r,
            perform,
            "WarpXYFrontHair",
            hair_grid,
            cols=6,
            rows=4,
            xy_fn=hair_front_xy,
            meshes=[by_name["front hair"]],
        ):
            applied.append("WarpXYFrontHair(4x6)")
    elif fh_b and "warp:DeformHairFrontPhysics" in obj_targets:
        if apply_xy_warp(
            r,
            perform,
            "WarpXYFrontHair",
            fh_b,
            cols=6,
            rows=2,
            xy_fn=hair_front_xy,
            deformer_id="DeformHairFrontPhysics",
        ):
            applied.append("WarpXYFrontHair(2x6)")

    for bnm in ("bang_l", "bang_c", "bang_r"):
        if bnm in by_name and bnm in qa_bboxes:
            bb = hair_grid if crown else union_bbox(qa_bboxes, [bnm], pad=18.0)
            if apply_xy_warp(
                r,
                perform,
                f"WarpXY_{bnm}",
                bb,
                cols=6 if crown else 4,
                rows=4 if crown else 2,
                xy_fn=hair_front_xy,
                meshes=[by_name[bnm]],
            ):
                applied.append(f"WarpXY_{bnm}")

    # 7. The upper three rows follow the same projection as the fringe.
    for snm in ("side_hair_l", "side_hair_r"):
        if snm in by_name and snm in qa_bboxes:
            sb = union_bbox(qa_bboxes, [snm], pad=20.0)
            if crown:
                sb.update(y=ft + 0.04 * face_h, h=1.40 * face_h)
            is_left_side = (qa_bboxes[snm][0] + qa_bboxes[snm][2]) * 0.5 < cx
            if crown.get("align_sides"):
                # Match the cap's X nodes as well as its Y nodes. Fitting the
                # same function on a different grid shifts the highlight.
                sb.update(x=cx + (-0.80 if is_left_side else 0.20) * face_w, w=0.60 * face_w)

            def side_xy(x_px, y_px, u, v, nx, ny, is_l=is_left_side):
                cm = c_mul(nx, ny)
                if crown:
                    dx, dy = hair_front_xy(x_px, y_px, u, v, nx, ny)
                    tail = sat((y_px - ft - 0.64 * face_h) / (0.70 * face_h))
                    return dx * (1.0 - 0.21 * tail), dy * (1.0 - tail) - ny * amp_y * 0.24 * tail * cm
                dx = 0.0
                if abs(nx) > 1e-6:
                    sign = 1.0 if nx > 0 else -1.0
                    is_near = (is_l and sign > 0) or ((not is_l) and sign < 0)
                    if is_near:
                        inner_t = u if is_l else (1.0 - u)
                        top_w = max(0.0, 1.0 - v * 1.8)
                        dx = sign * (face_w * 0.030 + face_w * 0.032 * inner_t * top_w) * abs(nx)
                    else:
                        outer_t = (1.0 - u) if is_l else u
                        dx = sign * (face_w * 0.011 * (1.0 - outer_t) - face_w * 0.022 * outer_t) * abs(nx)
                if profile and nx:
                    inside = u if is_l else 1.0 - u
                    near = (is_l and nx > 0) or ((not is_l) and nx < 0)
                    root = profile["near_lock" if near else "far_lock"]
                    dx = nx * face_w * root * (0.62 + 0.48 * inside) * (1.0 - 0.32 * max(0.0, (v - 0.5) * 2))
                dy = 0.0
                if abs(ny) > 1e-6:
                    top_y = front_hair_dy(x_px, ft + face_h * 0.16, ny)
                    tip_y = -ny * amp_y * 0.24
                    dy = top_y * (1.0 - v * 0.85) + tip_y * (v * 0.85)
                return dx * cm, dy * cm

            if apply_xy_warp(
                r,
                perform,
                f"WarpXY_{snm}",
                sb,
                cols=3,
                rows=7 if crown else 3,
                xy_fn=side_xy,
                meshes=[by_name[snm]],
            ):
                applied.append(f"WarpXY_{snm}")

    # 8. Side ornaments (bow + ribbon)
    orn_my = float(y_cfg.get("ornament_depth_y", 0.44))
    pin_near = profile.get("near_pin", 0.052)
    pin_far = profile.get("far_pin", -0.028)
    for bnm, rnm in [("bow_l", "ribbon_l"), ("bow_r", "ribbon_r")]:
        side_from_ribbon = rnm not in qa_bboxes or sum(qa_bboxes[rnm][::2]) < 2 * cx
        is_left = (qa_bboxes[bnm][0] + qa_bboxes[bnm][2]) * 0.5 < cx if bnm in qa_bboxes else side_from_ribbon
        for nm in (bnm, rnm):
            if nm in by_name and nm in qa_bboxes:
                nb = union_bbox(qa_bboxes, [nm], pad=20.0)
                my = orn_my if nm.startswith("bow") else orn_my * 0.78

                def orn_xy(x_px, y_px, u, v, nx, ny, is_l=is_left, nw=nb["w"], my_=my):
                    cm = c_mul(nx, ny)
                    dx = 0.0
                    if abs(nx) > 1e-6:
                        sign = 1.0 if nx > 0 else -1.0
                        is_near = (is_l and sign > 0) or ((not is_l) and sign < 0)
                        if is_near:
                            dx = (sign * face_w * pin_near + (u - 0.5) * face_w * 0.015) * abs(nx)
                        else:
                            dx = (sign * face_w * pin_far - (u - 0.5) * nw * 0.18) * abs(nx)
                    dy = (-ny * amp_y * (my_ * 0.72 if ny > 0 else my_)) if abs(ny) > 1e-6 else 0.0
                    return dx * cm, dy * cm

                if apply_xy_warp(
                    r, perform, f"WarpXY_{nm}", nb, cols=2, rows=2, xy_fn=orn_xy, meshes=[by_name[nm]]
                ):
                    applied.append(f"WarpXY_{nm}")

    # 9. Upper ears follow the back plane.
    ear_my = float(y_cfg.get("top_ear_depth_y", -0.60))
    for enm in ("ears-l", "ears-r"):
        if enm in by_name and enm in qa_bboxes:
            el, et, er, eb = qa_bboxes[enm]
            if (et + eb) * 0.5 >= face_cy - (eb - et) * 0.25:
                continue
            ebnd = union_bbox(qa_bboxes, [enm], pad=20.0)
            is_left = (el + er) * 0.5 < cx

            def ear_xy(x_px, y_px, u, v, nx, ny, is_l=is_left, ew=ebnd["w"], eh=ebnd["h"]):
                cm = c_mul(nx, ny)
                dx = 0.0
                if abs(nx) > 1e-6:
                    sign = 1.0 if nx > 0 else -1.0
                    is_near = (is_l and sign > 0) or ((not is_l) and sign < 0)
                    base_dx = -sign * face_w * (0.032 if is_near else 0.044)
                    dx = (base_dx * (1.0 - 0.30 * v) + (u - 0.5) * ew * (0.04 if is_near else -0.10)) * abs(nx)
                dy = 0.0
                if abs(ny) > 1e-6:
                    ay_eff = amp_y * (up_boost if ny > 0 else 1.0)
                    base_dy = -ny * ay_eff * ear_my * (1.0 - 0.38 * v)
                    scale_e = (-0.065 if ny > 0 else 0.04) * (1.0 - v) * eh * abs(ny)
                    dy = base_dy - scale_e
                # At the base, the ear and its metal clip share one attachment.
                root = v**2
                near = (is_l and nx > 0) or ((not is_l) and nx < 0)
                pin_x = nx * face_w * (pin_near if near else pin_far)
                pin_y = -ny * amp_y * (up_boost if ny > 0 else 1.0) * orn_my
                return (dx + root * (pin_x - dx)) * cm, (dy + root * (pin_y - dy)) * cm

            if apply_xy_warp(
                r, perform, f"WarpXY_{enm}", ebnd, cols=2, rows=2, xy_fn=ear_xy, meshes=[by_name[enm]]
            ):
                applied.append(f"WarpXY_{enm}")

    # 10. Back hair and individual strands
    back_specs = [
        ("back hair", -0.056, -0.66),
        ("back_strand_l", -0.042, -0.52),
        ("back_strand_r", -0.042, -0.52),
        ("twintail_l", -0.032, -0.40),
        ("twintail_r", -0.032, -0.40),
    ]
    for bnm, rx, ry in back_specs:
        if bnm in by_name and bnm in qa_bboxes:
            bb = union_bbox(qa_bboxes, [bnm], pad=22.0)
            tuck = profile.get("root_tuck", 0.0) if bnm.startswith("back_strand_") else 0.0
            left = bb["x"] + 0.5 * bb["w"] < cx

            def back_xy(x_px, y_px, u, v, nx, ny, dx_m=face_w * rx, ry_=ry, near_left=left, anchor=tuck):
                cm = c_mul(nx, ny)
                dx = nx * dx_m
                # The root must tuck behind the local pin. The lower
                # half keeps its independent rearward motion and physics.
                if anchor and ((nx > 0 and near_left) or (nx < 0 and not near_left)):
                    dx += nx * face_w * anchor * max(0.0, 1.0 - 2 * v)
                ay_eff = amp_y * (up_boost if ny > 0 else 1.0)
                dy = (-ny * ay_eff * ry_ * (1.0 - 0.35 * v)) if abs(ny) > 1e-6 else 0.0
                return dx * cm, dy * cm

            cols, rows, fn = 2, 2, back_xy
            if bnm == "back hair" and crown.get("root_lock"):
                bb.update(x=cx - 0.8 * face_w, y=ft - 0.16 * face_h, w=1.6 * face_w, h=2.40 * face_h)
                cols, rows = 8, 12

                def fn(x, y, u, v, nx, ny):
                    high = hair_front_xy(x, y, u, v, nx, ny)
                    low = back_xy(x, y, u, v, nx, ny)
                    mix = sat((y - ft - 0.04 * face_h) / (0.72 * face_h))
                    mix = mix * mix * (3.0 - 2.0 * mix)
                    return tuple(h + (l - h) * mix for h, l in zip(high, low))

            if apply_xy_warp(
                r,
                perform,
                f"WarpXY_{bnm.replace(' ', '_')}",
                bb,
                cols=cols,
                rows=rows,
                xy_fn=fn,
                meshes=[by_name[bnm]],
            ):
                applied.append(f"WarpXY_{bnm.replace(' ', '_')}")

    return applied
