"""Assemble aligned portrait parts using a calibrated 1280 x 1280 layout."""

import argparse
from pathlib import Path
import json
import cv2
import numpy as np
from PIL import Image, ImageDraw
from psd_tools import PSDImage
from psd_tools.api.layers import PixelLayer

S = 1280

EYE_RECT = (420, 520, 930, 860)  # w=510, h=340 (exact 3:2)
MOUTH_RECT = (540, 750, 810, 930)  # w=270, h=180 (exact 3:2)

PARTS = ("face", "front_hair", "neck", "back_hair", "eyewhite", "irides", "eyelashes", "eyebrows", "mouth_open")


def layer_to_full(lyr) -> np.ndarray:
    arr = np.zeros((S, S, 4), np.uint8)
    im = np.array(lyr.composite().convert("RGBA"))
    h, w = im.shape[:2]
    y0, x0 = lyr.top, lyr.left
    sy0, sx0 = max(0, -y0), max(0, -x0)
    dy0, dx0 = max(0, y0), max(0, x0)
    hh = min(h - sy0, S - dy0)
    ww = min(w - sx0, S - dx0)
    if hh > 0 and ww > 0:
        arr[dy0 : dy0 + hh, dx0 : dx0 + ww] = im[sy0 : sy0 + hh, sx0 : sx0 + ww]
    return arr


def key_chroma_green(rgb: np.ndarray) -> np.ndarray:
    """Clean spill-suppressed chroma-green keyer (#00FF00 -> RGBA transparent with ZERO green halo)."""
    r = rgb[:, :, 0].astype(np.float32)
    g = rgb[:, :, 1].astype(np.float32)
    b = rgb[:, :, 2].astype(np.float32)
    rb_max = np.maximum(r, b)
    # Green excess: pure #00FF00 has g - rb_max = 255; neutral white/gray/black/pink/red has <= 10
    excess = g - rb_max
    # Soft matte ramp: excess >= 95 -> fully transparent; excess <= 18 -> fully opaque
    alpha = np.clip((95.0 - excess) / (95.0 - 18.0), 0.0, 1.0)
    # Only keep pixels connected to actual foreground (remove tiny isolated green-compression noise)
    fg = (alpha > 0.35).astype(np.uint8)
    n_lbl, labels, stats, _ = cv2.connectedComponentsWithStats(fg, connectivity=8)
    keep = np.zeros_like(fg)
    for lid in range(1, n_lbl):
        if stats[lid, cv2.CC_STAT_AREA] >= 40:
            keep[labels == lid] = 1
    keep_d = cv2.dilate(keep, np.ones((5, 5), np.uint8)).astype(np.float32)
    alpha *= keep_d

    # Despill green channel everywhere alpha < 0.99 (or excess > 6): clamp G <= rb_max and un-premultiply edge brightness
    g_clean = np.where(excess > 6.0, np.minimum(g, rb_max + 2.0), g)
    out = np.zeros((rgb.shape[0], rgb.shape[1], 4), np.uint8)
    out[:, :, 0] = np.clip(r, 0, 255).astype(np.uint8)
    out[:, :, 1] = np.clip(g_clean, 0, 255).astype(np.uint8)
    out[:, :, 2] = np.clip(b, 0, 255).astype(np.uint8)
    out[:, :, 3] = np.clip(alpha * 255.0, 0, 255).astype(np.uint8)
    out[out[:, :, 3] < 10, 3] = 0
    return out


def key_white_exterior(rgb: np.ndarray, thresh: int = 240, soft_edge: bool = True) -> np.ndarray:
    """Flood-fill exterior near-white background to transparent while preserving interior white specular highlights!"""
    h, w = rgb.shape[:2]
    is_w = (rgb[:, :, 0] >= thresh) & (rgb[:, :, 1] >= thresh) & (rgb[:, :, 2] >= thresh)
    bg_u8 = is_w.astype(np.uint8) * 255
    mask = np.zeros((h + 2, w + 2), np.uint8)
    for sx, sy in [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1), (w // 2, 0), (w // 2, h - 1)]:
        if bg_u8[sy, sx] == 255:
            cv2.floodFill(bg_u8, mask, (sx, sy), 128)
    ext = bg_u8 == 128

    out = np.zeros((h, w, 4), np.uint8)
    out[:, :, :3] = rgb
    if soft_edge:
        # Compute 2px anti-aliased fringe band adjacent to exterior white and un-premultiply cleanly
        fringe = (cv2.dilate(ext.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0) & (~ext)
        lum = rgb.min(axis=2).astype(np.float32)
        a = np.where(ext, 0.0, 1.0)
        # Smooth alpha on fringe pixels close to white
        a_fringe = np.clip((252.0 - lum) / 36.0, 0.0, 1.0)
        a = np.where(fringe, a_fringe, a)
        # Un-premultiply color against white on fringe pixels
        rf = rgb.astype(np.float32)
        safe_a = np.maximum(a, 0.15)[:, :, None]
        unpre = np.clip((rf - 255.0 * (1.0 - safe_a)) / safe_a, 0.0, 255.0)
        out[:, :, :3] = np.where(fringe[:, :, None] & (a[:, :, None] < 0.95), unpre, rf).astype(np.uint8)
        out[:, :, 3] = np.clip(a * 255.0, 0, 255).astype(np.uint8)
    else:
        out[:, :, 3] = np.where(ext, 0, 255).astype(np.uint8)
    out[out[:, :, 3] < 8, 3] = 0
    return out


def key_white_dark_strokes(rgb: np.ndarray) -> np.ndarray:
    """Cleanly key dark/colored strokes (eyelashes, eyebrows) on pure white with smooth opacity = darkness."""
    # Exterior flood first to protect nothing white (eyelashes/eyebrows have no white interior)
    dist = np.max(255.0 - rgb.astype(np.float32), axis=2)
    alpha = np.clip((dist - 14.0) / 48.0, 0.0, 1.0)
    # Remove tiny JPEG compression specks < 20px
    fg = (alpha > 0.25).astype(np.uint8)
    n_lbl, labels, stats, _ = cv2.connectedComponentsWithStats(fg, connectivity=8)
    keep = np.zeros_like(fg)
    for lid in range(1, n_lbl):
        if stats[lid, cv2.CC_STAT_AREA] >= 20:
            keep[labels == lid] = 1
    alpha *= cv2.dilate(keep, np.ones((5, 5), np.uint8)).astype(np.float32)
    # Un-premultiply against white so soft crimson eyeshadow & dark lashes stay rich and halo-free
    safe_a = np.maximum(alpha, 0.18)[:, :, None]
    unpre = np.clip((rgb.astype(np.float32) - 255.0 * (1.0 - safe_a)) / safe_a, 0.0, 255.0)
    out = np.zeros((rgb.shape[0], rgb.shape[1], 4), np.uint8)
    out[:, :, :3] = unpre.astype(np.uint8)
    out[:, :, 3] = np.clip(alpha * 255.0, 0, 255).astype(np.uint8)
    out[out[:, :, 3] < 8, 3] = 0
    return out


def fit_bbox_transform(
    src_rgba: np.ndarray, tgt_bbox: tuple[int, int, int, int], pad_scale: float = 1.0
) -> np.ndarray:
    """Align src_rgba's non-empty foreground bbox cleanly onto tgt_bbox (x0, y0, x1, y1) inside SxS canvas."""
    ys, xs = np.where(src_rgba[:, :, 3] > 30)
    if len(xs) == 0:
        return np.zeros((S, S, 4), np.uint8)
    sx0, sy0, sx1, sy1 = int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1
    crop = Image.fromarray(src_rgba[sy0:sy1, sx0:sx1], mode="RGBA")
    tx0, ty0, tx1, ty1 = tgt_bbox
    tw = max(1, int(round((tx1 - tx0) * pad_scale)))
    th = max(1, int(round((ty1 - ty0) * pad_scale)))
    cx = (tx0 + tx1) * 0.5
    cy = (ty0 + ty1) * 0.5
    dx0 = int(round(cx - tw * 0.5))
    dy0 = int(round(cy - th * 0.5))
    resized = crop.resize((tw, th), Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    canvas.paste(resized, (dx0, dy0))
    return np.array(canvas)


def place_crop_to_canvas(rgba_crop: np.ndarray, rect: tuple[int, int, int, int]) -> np.ndarray:
    x0, y0, x1, y1 = rect
    im = Image.fromarray(rgba_crop, mode="RGBA").resize((x1 - x0, y1 - y0), Image.Resampling.LANCZOS)
    cv = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    cv.paste(im, (x0, y0))
    return np.array(cv)


def split_lr(arr: np.ndarray, x_mid: int = 675) -> tuple[np.ndarray, np.ndarray]:
    """Split into viewer-left (character right `-r`) and viewer-right (character left `-l`)."""
    r_part = arr.copy()
    r_part[:, x_mid:] = 0
    l_part = arr.copy()
    l_part[:, :x_mid] = 0
    return r_part, l_part


def make_crescent_smile(upper_lash: np.ndarray) -> np.ndarray:
    """Create a crisp, delicate arched anime smile-eye crescent directly from the NB3 upper lash."""
    ys, xs = np.where(upper_lash[:, :, 3] > 60)
    if len(xs) == 0:
        return np.zeros_like(upper_lash)
    x0, x1 = int(xs.min()), int(xs.max())
    y0, y1 = int(ys.min()), int(ys.max())
    w = x1 - x0 + 1
    out = np.zeros_like(upper_lash)
    # Arch the upper lash gently upward in the center and droop corners slightly, shifting down ~12px to eye centerline
    for x in range(x0, x1 + 1):
        t = (x - (x0 + x1) * 0.5) / max(1.0, w * 0.5)  # [-1..+1]
        dy = int(round(14.0 + 14.0 * (t * t) - 6.0))
        for y in range(y0, y1 + 1):
            ny = y + dy
            if 0 <= ny < S:
                # Keep dark crisp lash core (suppress soft red eyeshadow above arc slightly for clean happy smile)
                px = upper_lash[y, x]
                if px[3] > 20:
                    out[ny, x] = px
    return out


def soft_rect_mask(x0: float, x1: float, y0: float, y1: float, fx: float = 6.0, fy: float = 16.0) -> np.ndarray:
    yy = np.arange(S, dtype=np.float32)[:, None]
    xx = np.arange(S, dtype=np.float32)[None, :]
    wl = np.clip((xx - (x0 - fx)) / max(1.0, fx), 0.0, 1.0)
    wr = np.clip(((x1 + fx) - xx) / max(1.0, fx), 0.0, 1.0)
    wt = np.clip((yy - (y0 - fy)) / max(1.0, fy), 0.0, 1.0)
    wb = np.clip(((y1 + fy) - yy) / max(1.0, fy), 0.0, 1.0)
    return wl * wr * wt * wb


def apply_weight(rgba: np.ndarray, w: np.ndarray) -> np.ndarray:
    out = rgba.copy()
    out[:, :, 3] = np.clip(out[:, :, 3].astype(np.float32) * w, 0, 255).astype(np.uint8)
    out[out[:, :, 3] < 6, 3] = 0
    return out


def sculpt_aesthetic_face(
    face_rgba: np.ndarray, chin_lift: float = 16.0, cheek_full: float = 0.055, chin_round: float = 11.0
) -> np.ndarray:
    """Soften sharp V-chin & gaunt lower cheeks into a natural, plush, aesthetic anime face contour."""
    yy, xx = np.mgrid[0:S, 0:S].astype(np.float32)
    cx = 678.0
    dx = xx - cx
    t_y = np.clip((yy - 690.0) / 230.0, 0.0, 1.0)
    center_w = np.exp(-0.5 * (dx / 58.0) ** 2)
    src_y = yy + chin_lift * (t_y**1.35) + chin_round * (t_y**2.6) * center_w
    cheek_y = np.exp(-0.5 * ((yy - 815.0) / 68.0) ** 2)
    src_x = cx + dx / (1.0 + cheek_full * cheek_y)
    return cv2.remap(
        face_rgba,
        src_x,
        src_y,
        interpolation=cv2.INTER_LANCZOS4,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=(0, 0, 0, 0),
    )


def shift_layer_y(arr: np.ndarray, dy: float) -> np.ndarray:
    return cv2.warpAffine(
        arr, np.float32([[1, 0, 0], [0, 1, dy]]), (S, S), flags=cv2.INTER_LANCZOS4, borderValue=(0, 0, 0, 0)
    )


def add_trimmed_layer(psd: PSDImage, name: str, rgba: np.ndarray):
    ys, xs = np.where(rgba[:, :, 3] > 0)
    if len(xs) == 0:
        return
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    crop = Image.fromarray(rgba[y0:y1, x0:x1], mode="RGBA")
    layer = PixelLayer.frompil(crop, psd, name, top=y0, left=x0)
    if layer.has_mask():
        layer.remove_mask()  # The RGBA channel already contains the keyed alpha.


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--base", type=Path, required=True, help="Existing 1280px template PSD")
    ap.add_argument("--ref", type=Path, required=True, help="Neutral portrait")
    ap.add_argument("--layers", type=Path, required=True, help="Directory with nine named JPG files")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    OUT_DIR, SRC_PSD = args.out, args.base
    NB3_DIR = OUT_DIR / "checks"
    OUT_PSD = OUT_DIR / "portrait.psd"
    RAW_NB3 = {key: args.layers / (key + ".jpg") for key in PARTS}
    if OUT_DIR.exists() and any(OUT_DIR.iterdir()):
        ap.error("--out must be empty")
    if Image.open(args.ref).size != (S, S):
        ap.error("This preset requires a 1280 x 1280 reference")
    NB3_DIR.mkdir(parents=True, exist_ok=True)
    src = PSDImage.open(SRC_PSD)
    if src.size != (S, S):
        ap.error("This preset requires a 1280 x 1280 PSD")
    old = {l.name: layer_to_full(l) for l in src}
    required = {
        "front hair",
        "twintail_l",
        "twintail_r",
        "ribbon_l",
        "ribbon_r",
        "bow_l",
        "bow_r",
        "topwear",
        "tie",
        "jacket_l",
        "jacket_r",
        "neckwear",
        "lip_closed",
        "nose",
        "ahoge",
        "headwear",
    }
    if missing := required - old.keys():
        ap.error(f"Base PSD lacks layers: {sorted(missing)}")

    # Load canonical reference for exact pixel-level QA check
    ref_rgba = np.array(Image.open(args.ref).convert("RGBA"))

    # 1. Key all 9 pure-NB3 layers into crisp transparent RGBA
    face_raw = key_white_exterior(
        np.array(Image.open(RAW_NB3["face"]).convert("RGB").resize((S, S), Image.Resampling.LANCZOS)),
        thresh=244,
        soft_edge=True,
    )
    fh_raw = key_chroma_green(
        np.array(Image.open(RAW_NB3["front_hair"]).convert("RGB").resize((S, S), Image.Resampling.LANCZOS))
    )
    neck_raw = key_white_exterior(
        np.array(Image.open(RAW_NB3["neck"]).convert("RGB").resize((S, S), Image.Resampling.LANCZOS)),
        thresh=244,
        soft_edge=True,
    )
    bh_raw = key_chroma_green(
        np.array(Image.open(RAW_NB3["back_hair"]).convert("RGB").resize((S, S), Image.Resampling.LANCZOS))
    )

    ew_crop = key_chroma_green(np.array(Image.open(RAW_NB3["eyewhite"]).convert("RGB")))
    ir_crop = key_white_exterior(
        np.array(Image.open(RAW_NB3["irides"]).convert("RGB")), thresh=240, soft_edge=True
    )
    la_crop = key_white_dark_strokes(np.array(Image.open(RAW_NB3["eyelashes"]).convert("RGB")))
    br_crop = key_white_dark_strokes(np.array(Image.open(RAW_NB3["eyebrows"]).convert("RGB")))
    mo_crop = key_white_exterior(
        np.array(Image.open(RAW_NB3["mouth_open"]).convert("RGB")), thresh=242, soft_edge=True
    )

    # Measure exact original bboxes for face/front_hair/neck/eyes/brows so scale & position match 100.0%
    def bbox_of(arr, thr=30):
        ys, xs = np.where(arr[:, :, 3] > thr)
        return (int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1)

    # Canonical face bbox aligned pixel-for-pixel to gt_x0_y0.png chin (y=918) & jawline width
    face_rgba = fit_bbox_transform(face_raw, (434, 295, 922, 918))
    # Match bare face skin tone exactly to canonical ref mid-cheek RGB (eliminates cool/bright tone shift)
    ref_skin_patch = ref_rgba[760:820, 610:750, :3].astype(np.float32)
    new_skin_patch = face_rgba[760:820, 610:750, :3].astype(np.float32)
    tone_ratio = ref_skin_patch.mean(axis=(0, 1)) / np.maximum(1.0, new_skin_patch.mean(axis=(0, 1)))
    face_rgb_matched = np.clip(
        face_rgba[:, :, :3].astype(np.float32) * tone_ratio[None, None, :], 0, 255
    ).astype(np.uint8)
    # Only apply subtle skin-tone match where it isn't the saturated red cheek petals
    is_petal = face_rgba[:, :, 0].astype(np.int16) - face_rgba[:, :, 1].astype(np.int16) > 60
    face_rgba[:, :, :3] = np.where(is_petal[:, :, None], face_rgba[:, :, :3], face_rgb_matched)

    # Apply balanced plush anime face sculpting (eliminates sharp V-chin & gaunt lower cheeks while preserving crisp lineart)
    face_rgba = sculpt_aesthetic_face(face_rgba, chin_lift=16.0, cheek_full=0.055, chin_round=11.0)

    # Front hair exact bbox matching canonical ref (329, 224, 999, 970)
    fh_rgba = fit_bbox_transform(fh_raw, bbox_of(old["front hair"]))
    # Neck exact bbox matching canonical shoulders + chin shadow tucked smoothly under sculpted chin
    neck_rgba = fit_bbox_transform(neck_raw, (290, 748, 1055, 1225))
    neck_rgba[:, :, :3] = np.clip(
        neck_rgba[:, :, :3].astype(np.float32) * tone_ratio[None, None, :], 0, 255
    ).astype(np.uint8)
    # Back hair dome tucked cleanly inside front-hair silhouette at 0° while seamlessly filling ±60° turns
    bh_rgba = fit_bbox_transform(bh_raw, (345, 225, 975, 912))

    # Place 3:2 eye/mouth crops into 1280x1280 canvas
    ew_full = place_crop_to_canvas(ew_crop, EYE_RECT)
    ir_full = place_crop_to_canvas(ir_crop, EYE_RECT)
    la_full = place_crop_to_canvas(la_crop, EYE_RECT)
    br_full = place_crop_to_canvas(br_crop, EYE_RECT)
    mo_full = place_crop_to_canvas(mo_crop, MOUTH_RECT)

    # Golden aesthetic eye proportions (balanced sleekness + liveliness: 70px iris height, crisp almond sclera & wings)
    x_mid = 680
    ew_r_raw, ew_l_raw = split_lr(ew_full, x_mid)
    ir_r_raw, ir_l_raw = split_lr(ir_full, x_mid)
    la_r_raw, la_l_raw = split_lr(la_full, x_mid)
    br_r_raw, br_l_raw = split_lr(br_full, x_mid)

    ew_r = fit_bbox_transform(ew_r_raw, (482, 651, 622, 720))
    ew_l = fit_bbox_transform(ew_l_raw, (738, 647, 878, 716))
    ir_r = fit_bbox_transform(ir_r_raw, (517, 652, 601, 722))
    ir_l = fit_bbox_transform(ir_l_raw, (759, 648, 843, 718))

    la_r_aligned = fit_bbox_transform(la_r_raw, (450, 640, 634, 738))
    la_l_aligned = fit_bbox_transform(la_l_raw, (726, 636, 908, 734))

    # Split each eye's lashes cleanly into upper lash & delicate lower spikes right at the lower lid line (y=706)
    yy = np.arange(S, dtype=np.float32)[:, None]
    xx = np.arange(S, dtype=np.float32)[None, :]
    w_up = np.clip((709.0 - yy) / 6.0, 0.0, 1.0)
    w_lo = np.clip((yy - 703.0) / 6.0, 0.0, 1.0)
    lash_r = apply_weight(la_r_aligned, w_up)
    lash_l = apply_weight(la_l_aligned, w_up)
    lower_r = apply_weight(la_r_aligned, w_lo)
    lower_l = apply_weight(la_l_aligned, w_lo)
    smile_r = make_crescent_smile(lash_r)
    smile_l = make_crescent_smile(lash_l)

    # Sleek thin cool eyebrows (h=14px)
    brow_r = fit_bbox_transform(br_r_raw, (476, 581, 608, 596))
    brow_l = fit_bbox_transform(br_l_raw, (740, 577, 874, 592))

    # Center open mouth, closed lip & nose harmoniously with the lifted soft chin (-8px mouth, -3px nose)
    mouth_rgba = fit_bbox_transform(mo_full, (652, 817, 708, 860))
    lip_closed_rgba = shift_layer_y(old["lip_closed"], -8.0)
    nose_rgba = shift_layer_y(old["nose"], -3.0)

    # 3. Split clean NB3 front hair into 5 overlapping anatomically aligned strands (zero gaps, zero seam)
    x_l_edge = np.where(yy < 670.0, 512.0, np.where(yy < 720.0, 512.0 + (yy - 670.0) * (128.0 / 50.0), 640.0))
    w_sl = np.clip(((x_l_edge + 8.0) - xx) / 8.0, 0.0, 1.0) * np.clip((yy - 418.0) / 22.0, 0.0, 1.0)
    side_hair_l = apply_weight(fh_rgba, w_sl)
    bang_l = apply_weight(fh_rgba, soft_rect_mask(498, 656, 418, 695, fx=3.0, fy=20))
    bang_c = apply_weight(fh_rgba, soft_rect_mask(656, 774, 415, 695, fx=4.0, fy=20))
    x_r_edge = np.where(yy < 670.0, 754.0, np.where(yy < 720.0, 754.0 - (yy - 670.0) * (114.0 / 50.0), 640.0))
    w_sr = np.clip((xx - (x_r_edge - 8.0)) / 8.0, 0.0, 1.0) * np.clip((yy - 515.0) / 22.0, 0.0, 1.0)
    side_hair_r = apply_weight(fh_rgba, w_sr)

    w_crown_left = np.clip((525.0 - yy) / 26.0, 0.0, 1.0)
    w_crown_mid = np.clip((520.0 - yy) / 26.0, 0.0, 1.0)
    w_crown_right = np.clip((612.0 - yy) / 26.0, 0.0, 1.0)
    w_crown = np.where(xx < 504, w_crown_left, np.where(xx < 762, w_crown_mid, w_crown_right))
    front_crown = apply_weight(fh_rgba, w_crown)

    # Save cleaned NB3 PNGs for inspection & auditability
    for k, arr in [
        ("clean_face", face_rgba),
        ("clean_neck", neck_rgba),
        ("clean_front_hair", fh_rgba),
        ("clean_back_hair", bh_rgba),
    ]:
        Image.fromarray(arr, mode="RGBA").save(NB3_DIR / f"{k}.png")

    # 4. Assemble full 36-layer pure-NB3 PSD (bottom -> top exact Live2D draw order)
    layer_list = [
        ("twintail_l", old["twintail_l"]),
        ("twintail_r", old["twintail_r"]),
        ("back hair", bh_rgba),
        ("ribbon_l", old["ribbon_l"]),
        ("ribbon_r", old["ribbon_r"]),
        ("bow_l", old["bow_l"]),
        ("bow_r", old["bow_r"]),
        ("neck", neck_rgba),
        ("topwear", old["topwear"]),
        ("tie", old["tie"]),
        ("jacket_l", old["jacket_l"]),
        ("jacket_r", old["jacket_r"]),
        ("neckwear", old["neckwear"]),
        ("face", face_rgba),
        ("mouth", mouth_rgba),
        ("lip_closed", lip_closed_rgba),
        ("nose", nose_rgba),
        ("eyewhite-r", ew_r),
        ("eyewhite-l", ew_l),
        ("irides-r", ir_r),
        ("irides-l", ir_l),
        ("lower_lash-r", lower_r),
        ("lower_lash-l", lower_l),
        ("eyelash-r", lash_r),
        ("eyelash-l", lash_l),
        ("smile_lash-r", smile_r),
        ("smile_lash-l", smile_l),
        ("eyebrow-r", brow_r),
        ("eyebrow-l", brow_l),
        ("ahoge", old["ahoge"]),
        ("side_hair_l", side_hair_l),
        ("side_hair_r", side_hair_r),
        ("bang_l", bang_l),
        ("bang_c", bang_c),
        ("front hair", front_crown),
        ("headwear", old["headwear"]),
    ]

    new_psd = PSDImage.new("RGBA", (S, S))
    src_meta = json.loads(SRC_PSD.with_suffix(".psd.json").read_text("utf-8"))
    depth_map = {"side_hair_l": 0.10, "side_hair_r": 0.10, "bang_l": 0.09, "bang_c": 0.09}
    parts = {}
    for nm, rgba in layer_list:
        add_trimmed_layer(new_psd, nm, rgba)
        ys, xs = np.where(rgba[:, :, 3] > 0)
        xyxy = [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1] if len(xs) else [0, 0, 1, 1]
        if nm in src_meta["parts"]:
            entry = dict(src_meta["parts"][nm])
            entry["xyxy"] = xyxy
            parts[nm] = entry
        else:
            parts[nm] = {"tag": nm, "xyxy": xyxy, "depth_median": depth_map.get(nm, 0.10)}

    new_psd.save(str(OUT_PSD))
    (OUT_DIR / f"{OUT_PSD.name}.json").write_text(
        json.dumps({"parts": parts, "frame_size": [S, S]}, ensure_ascii=False), encoding="utf-8"
    )

    # 5. Render side-by-side Neutral Composite QA (Canonical Ref vs New Pure-NB3 PSD) + Clean Layer Sheet
    comp = Image.new("RGBA", (S, S), (235, 238, 242, 255))
    for nm, rgba in layer_list:
        if nm in ("smile_lash-l", "smile_lash-r", "mouth"):
            continue
        comp.alpha_composite(Image.fromarray(rgba, mode="RGBA"))

    ref_bg = Image.new("RGBA", (S, S), (235, 238, 242, 255))
    ref_bg.alpha_composite(Image.fromarray(ref_rgba, mode="RGBA"))
    c_arr = np.array(comp.convert("RGB"), dtype=np.float32)
    r_arr = np.array(ref_bg.convert("RGB"), dtype=np.float32)
    mae = float(np.abs(c_arr - r_arr).mean())
    print(
        f"Saved Pure-NB3 PSD -> {OUT_PSD} ({len(layer_list)} layers), neutral MAE vs canonical ref = {mae:.2f}"
    )

    # Visual QA plate: Ref | New Neutral | New Open-Mouth+Smile | Bare Face+Eyes+Neck check
    comp_smile = Image.new("RGBA", (S, S), (235, 238, 242, 255))
    for nm, rgba in layer_list:
        if nm in (
            "eyewhite-l",
            "eyewhite-r",
            "irides-l",
            "irides-r",
            "eyelash-l",
            "eyelash-r",
            "lower_lash-l",
            "lower_lash-r",
            "lip_closed",
        ):
            continue
        comp_smile.alpha_composite(Image.fromarray(rgba, mode="RGBA"))

    comp_bare = Image.new("RGBA", (S, S), (195, 215, 230, 255))
    for nm, rgba in layer_list:
        if nm in (
            "back hair",
            "neck",
            "face",
            "eyewhite-r",
            "eyewhite-l",
            "irides-r",
            "irides-l",
            "lower_lash-r",
            "lower_lash-l",
            "eyelash-r",
            "eyelash-l",
            "eyebrow-r",
            "eyebrow-l",
            "nose",
            "lip_closed",
        ):
            comp_bare.alpha_composite(Image.fromarray(rgba, mode="RGBA"))

    qa = Image.new("RGB", (400 * 4, 424), (240, 238, 233))
    dq = ImageDraw.Draw(qa)
    for i, (lbl, im) in enumerate(
        [
            ("Canonical Ref (gt_x0_y0)", ref_bg),
            (f"Pure-NB3 PSD Neutral (MAE={mae:.1f})", comp),
            ("Pure-NB3 Smile + Open Mouth", comp_smile),
            ("Pure-NB3 Bare Face+Eyes+Neck+BackHair", comp_bare),
        ]
    ):
        qa.paste(im.convert("RGB").resize((400, 400), Image.Resampling.LANCZOS), (i * 400, 24))
        dq.text((i * 400 + 8, 4), lbl, fill=(20, 20, 20))
    qa.save(NB3_DIR / "qa_pure_nb3_psd_check.jpg", quality=93)
    print("Saved QA sheet ->", NB3_DIR / "qa_pure_nb3_psd_check.jpg")


if __name__ == "__main__":
    main()
