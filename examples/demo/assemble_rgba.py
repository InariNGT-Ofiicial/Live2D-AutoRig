"""Assemble aligned portrait parts using a calibrated 1280 x 1280 layout."""

import argparse
from pathlib import Path
import json
import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from psd_tools import PSDImage
from psd_tools.api.layers import PixelLayer
from psd_tools.constants import Compression

S = 1280
EYE_RECT = (415, 440, 865, 740)  # 450 x 300 (exact 3:2)
MOUTH_RECT = (460, 580, 820, 820)  # 360 x 240 (exact 3:2)


def load_full(folder: Path, name: str) -> np.ndarray:
    im = Image.open(folder / name).convert("RGBA")
    if im.size != (S, S):
        im = im.resize((S, S), Image.Resampling.LANCZOS)
    arr = np.array(im)
    # Remove invisible stray alpha < 8 dust
    arr[arr[:, :, 3] < 8, 3] = 0
    return arr


def load_crop_to_canvas(folder: Path, name: str, rect: tuple[int, int, int, int]) -> np.ndarray:
    x0, y0, x1, y1 = rect
    im = Image.open(folder / name).convert("RGBA").resize((x1 - x0, y1 - y0), Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    canvas.paste(im, (x0, y0))
    arr = np.array(canvas)
    arr[arr[:, :, 3] < 8, 3] = 0
    return arr


def mask_rgba(arr: np.ndarray, keep: np.ndarray) -> np.ndarray:
    out = arr.copy()
    keep_2d = np.broadcast_to(keep, arr.shape[:2])
    out[~keep_2d, 3] = 0
    return out


def split_lr(arr: np.ndarray, split_x: int = 640) -> tuple[np.ndarray, np.ndarray]:
    """Return (screen-left = -r, screen-right = -l) per Live2D character L/R convention."""
    r_arr, l_arr = arr.copy(), arr.copy()
    r_arr[:, split_x:, 3] = 0
    l_arr[:, :split_x, 3] = 0
    return r_arr, l_arr


def make_smile_crescent_from_nb3_lash(upper_lash: np.ndarray) -> np.ndarray:
    """Bend the upper lash into a smile arc."""
    a = upper_lash[:, :, 3]
    ys, xs = np.where(a > 40)
    if len(xs) < 20:
        return upper_lash.copy()
    x0, x1 = int(xs.min()), int(xs.max())
    y0, y1 = int(ys.min()), int(ys.max())
    sub = upper_lash[y0 : y1 + 1, x0 : x1 + 1].copy()
    hs, ws = sub.shape[:2]
    pad_t, pad_b = 18, 22
    padded = np.zeros((hs + pad_t + pad_b, ws, 4), dtype=np.uint8)
    padded[pad_t : pad_t + hs, :] = sub

    # Apply smooth parabolic upward bow (center rises, corners dip slightly)
    hp, wp = padded.shape[:2]
    map_x, map_y = np.meshgrid(np.arange(wp, dtype=np.float32), np.arange(hp, dtype=np.float32))
    u = (map_x / max(1.0, wp - 1.0)) * 2.0 - 1.0  # -1..+1
    # Shift center UP by 5px, outer corners DOWN by 4px + drop crescent onto eye midline (+30px above cheek blush)
    dy = -5.0 * (1.0 - u * u) + 4.0 * (u * u)
    warped = cv2.remap(
        padded,
        map_x,
        map_y - dy.astype(np.float32),
        cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=(0, 0, 0, 0),
    )

    out = np.zeros_like(upper_lash)
    dst_y0 = max(0, y0 - pad_t + 30)
    dst_y1 = min(S, dst_y0 + hp)
    src_h = dst_y1 - dst_y0
    out[dst_y0:dst_y1, x0 : x0 + wp] = warped[:src_h, :]
    out[out[:, :, 3] < 12, 3] = 0
    return out


def soft_vertical_cap(arr: np.ndarray, y_full: int, y_zero: int) -> np.ndarray:
    """Keep full alpha above y_full, fade smoothly to 0 at y_zero (seamless crown-to-strand transition!)."""
    out = arr.copy()
    ys = np.arange(arr.shape[0], dtype=np.float32)[:, None]
    w = np.clip((y_zero - ys) / max(1.0, float(y_zero - y_full)), 0.0, 1.0)
    out[:, :, 3] = np.clip(out[:, :, 3].astype(np.float32) * w, 0, 255).astype(np.uint8)
    return out


def soft_strand_x(arr: np.ndarray, x0: int, x1: int, y_top: int, fade_px: int = 6) -> np.ndarray:
    """Extract a hair strand along natural vertical part lines with gentle top/side feather so zero hard seams show."""
    out = arr.copy()
    xs = np.arange(arr.shape[1], dtype=np.float32)[None, :]
    ys = np.arange(arr.shape[0], dtype=np.float32)[:, None]
    wx_l = np.clip((xs - (x0 - fade_px)) / max(1.0, float(fade_px)), 0.0, 1.0)
    wx_r = np.clip(((x1 + fade_px) - xs) / max(1.0, float(fade_px)), 0.0, 1.0)
    wy = np.clip((ys - (y_top - 12)) / 12.0, 0.0, 1.0)
    w = wx_l * wx_r * wy
    out[:, :, 3] = np.clip(out[:, :, 3].astype(np.float32) * w, 0, 255).astype(np.uint8)
    out[out[:, :, 3] < 8, 3] = 0
    return out


def extend_and_taper_bottom_hair(arr: np.ndarray) -> np.ndarray:
    """Eliminate the flat horizontal scissor-cut bottom edge from bust-up framing:
    1) Extend the bottom hair smoothly past the 13px pad to canvas bottom y=1280 along the natural outward hair slope.
    2) Carve organic pointed multi-strand anime hair tips so swinging hair NEVER reveals a flat horizontal cut!
    """
    out = arr.copy()
    h, w = out.shape[:2]
    a = out[:, :, 3]
    ys_nz, _ = np.where(a > 40)
    if len(ys_nz) < 100:
        return out
    y_cut = int(ys_nz.max())
    # If the hair was flat-cropped near the bottom border (y_cut > h - 30), extend it cleanly to h
    if y_cut > h - 35 and y_cut < h - 1:
        src_row = max(0, y_cut - 4)
        for y in range(y_cut - 2, h):
            dy = y - src_row
            # Gently flare left half left (-0.30*dy) and right half right (+0.30*dy) matching natural long-hair drape
            for side_sign, x0, x1 in [(-1, 0, w // 2), (1, w // 2, w)]:
                shift = int(round(side_sign * 0.30 * dy))
                row = out[src_row, x0:x1].copy()
                if shift < 0:
                    out[y, x0 : x1 + shift] = row[-shift:]
                elif shift > 0:
                    out[y, x0 + shift : x1] = row[:-shift]
                else:
                    out[y, x0:x1] = row

    # Carve organic multi-strand pointed wispy tips along the bottom 110px (no flat horizontal line anywhere)
    xs = np.arange(w, dtype=np.float32)
    # Multi-frequency asymmetric strand tips: peaks reach y=h, valleys carve up by 40..95px smoothly
    wave = (
        0.48 * np.abs(np.sin(xs * 0.055 + 0.4))
        + 0.32 * np.abs(np.sin(xs * 0.115 + 1.7))
        + 0.20 * np.abs(np.sin(xs * 0.210 + 0.9))
    )
    # Normalize wave in [0..1]; pointed tips reach y=h, gaps rise smoothly up to ~85px
    tip_y = (h - 88.0) + 88.0 * np.power(np.clip(wave, 0.0, 1.0), 0.72)
    ys = np.arange(h, dtype=np.float32)[:, None]
    # Keep full solid alpha above (tip_y - 18), taper smoothly to 0 at tip_y
    taper_w = np.clip((tip_y[None, :] - ys) / 18.0, 0.0, 1.0)

    outer_w = np.clip(np.maximum((465.0 - xs) / 35.0, (xs - 815.0) / 35.0), 0.0, 1.0)[None, :]
    final_w = 1.0 - outer_w * (1.0 - taper_w)
    out[:, :, 3] = np.clip(out[:, :, 3].astype(np.float32) * final_w, 0, 255).astype(np.uint8)
    out[out[:, :, 3] < 8, 3] = 0
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--ref", type=Path, required=True, help="Aligned 1280px RGBA portrait")
    ap.add_argument("--layers", type=Path, required=True, help="Directory of aligned transparent layers")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)
    SRC_RGBA, OUT_DIR = args.ref, args.out
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    if any(OUT_DIR.iterdir()):
        ap.error("--out must be empty")
    if Image.open(SRC_RGBA).size != (S, S):
        ap.error("This preset requires a 1280 x 1280 portrait")
    FONT = ImageFont.load_default(size=18)
    ref_rgba = np.array(Image.open(SRC_RGBA).convert("RGBA"))
    ref_rgb = ref_rgba[:, :, :3]
    ref_fg = ref_rgba[:, :, 3] > 128

    yy = np.arange(S)[:, None]
    xx = np.arange(S)[None, :]

    back_hair_full = extend_and_taper_bottom_hair(load_full(args.layers, "nb3_01_back_hair.png"))
    topwear_full = load_full(args.layers, "nb3_02_topwear_body.png")
    neck_full = load_full(args.layers, "nb3_03_neck_shoulders.png")
    face_rgba = load_full(args.layers, "nb3_05_face_clean.png")
    front_hair_rgba = load_full(args.layers, "nb3_06_front_hair.png")
    acc_full = load_full(args.layers, "nb3_07_ears_pins_tie.png")

    eyewhite_full = load_crop_to_canvas(args.layers, "nb3_08_eyewhite_v2.png", EYE_RECT)
    irides_full = load_crop_to_canvas(args.layers, "nb3_09_irides.png", EYE_RECT)
    eyelash_full = load_crop_to_canvas(args.layers, "nb3_10_eyelashes.png", EYE_RECT)
    eyebrow_full = load_crop_to_canvas(args.layers, "nb3_11_eyebrows.png", EYE_RECT)
    mouth_open_rgba = load_crop_to_canvas(args.layers, "nb3_12_mouth_open.png", MOUTH_RECT)

    # 2. Clean top clip on neck behind chin (y >= 675 -> smooth overlap behind face, never peeks above chin)
    neck_rgba = mask_rgba(neck_full, yy >= 675)

    # 3. Multi-strand Back Hair (5 overlapping curtains for silky layered fan-out + 2-seg S-curve whip)
    back_hair_rgba = mask_rgba(back_hair_full, ((xx >= 425) & (xx <= 855)) | (yy < 485))
    back_strand_l_rgba = soft_strand_x(back_hair_full, 345, 465, y_top=440, fade_px=10)
    back_strand_r_rgba = soft_strand_x(back_hair_full, 815, 935, y_top=440, fade_px=10)
    twintail_l_rgba = soft_strand_x(back_hair_full, 0, 385, y_top=465, fade_px=10)
    twintail_r_rgba = soft_strand_x(back_hair_full, 895, 1280, y_top=465, fade_px=10)

    front_crown_rgba = soft_vertical_cap(front_hair_rgba, y_full=390, y_zero=435)
    side_hair_l_rgba = soft_strand_x(front_hair_rgba, 360, 504, y_top=378, fade_px=6)
    side_hair_r_rgba = soft_strand_x(front_hair_rgba, 774, 920, y_top=378, fade_px=6)
    bang_l_rgba = mask_rgba(soft_strand_x(front_hair_rgba, 496, 600, y_top=360, fade_px=6), yy < 572)
    bang_c_rgba = mask_rgba(soft_strand_x(front_hair_rgba, 586, 696, y_top=360, fade_px=6), yy < 572)
    bang_r_rgba = mask_rgba(soft_strand_x(front_hair_rgba, 682, 782, y_top=360, fade_px=6), yy < 572)

    # 4. Split pure NB3 topwear into center `topwear` + off-shoulder `jacket_l` / `jacket_r` (with clean overlap)
    topwear_rgba = mask_rgba(topwear_full, (xx >= 375) & (xx <= 905))
    jacket_l_rgba = mask_rgba(topwear_full, xx <= 415)
    jacket_r_rgba = mask_rgba(topwear_full, xx >= 865)

    # 5. Spatial split of pure NB3 `ears_pins_tie` (5 completely clean islands on transparent RGBA)
    hsvAcc = cv2.cvtColor(acc_full[:, :, :3], cv2.COLOR_RGB2HSV)
    gold_pin = (hsvAcc[:, :, 1] > 75) & (hsvAcc[:, :, 0] >= 12) & (hsvAcc[:, :, 0] <= 34) & (yy >= 340)
    # Ears: above y=395 excluding the overlapping top gold crescent tip (y > 350 & gold)
    ear_r_rgba = mask_rgba(acc_full, (xx < 640) & (yy < 395) & (~gold_pin))
    ear_l_rgba = mask_rgba(acc_full, (xx >= 640) & (yy < 395) & (~gold_pin))
    # Hairpins (bow_l/r) & hanging crimson ribbons/tassels (ribbon_l/r) split cleanly by color+height so the red bow is NEVER duplicated
    red_rib = ((hsvAcc[:, :, 0] < 10) | (hsvAcc[:, :, 0] > 165)) & (hsvAcc[:, :, 1] > 70) & (yy >= 505)
    pin_l_zone = (xx < 540) & (yy >= 340) & (yy < 765) & (~((yy < 395) & (~gold_pin) & (hsvAcc[:, :, 1] < 65)))
    pin_r_zone = (xx > 740) & (yy >= 340) & (yy < 765) & (~((yy < 395) & (~gold_pin) & (hsvAcc[:, :, 1] < 65)))

    bow_l_rgba = mask_rgba(acc_full, pin_l_zone & (yy <= 536) & (~red_rib))
    bow_r_rgba = mask_rgba(acc_full, pin_r_zone & (yy <= 536) & (~red_rib))

    ribbon_l_rgba = mask_rgba(acc_full, pin_l_zone & ((yy >= 530) | red_rib))
    ribbon_r_rgba = mask_rgba(acc_full, pin_r_zone & ((yy >= 530) | red_rib))
    tie_rgba = mask_rgba(acc_full, (xx >= 540) & (xx <= 740) & (yy >= 740) & (yy <= 960))

    # 6. Pure NB3 3:2 Eyes -> split L/R + upper/lower lashes + NB3-derived crescent smile lashes
    ew_r_rgba, ew_l_rgba = split_lr(eyewhite_full, 640)
    ir_r_rgba, ir_l_rgba = split_lr(irides_full, 640)
    lash_r_full, lash_l_full = split_lr(eyelash_full, 640)
    brow_r_raw, brow_l_raw = split_lr(eyebrow_full, 640)

    def anime_brow_over_bangs(brow: np.ndarray) -> np.ndarray:
        """Delicate anime cel-shaded eyebrow treatment: crisp dark espresso core + soft warm peach rim so it reads cleanly over dark bangs!"""
        a = brow[:, :, 3]
        core_m = cv2.dilate((a > 40).astype(np.uint8), np.ones((2, 2), np.uint8))
        halo_m = cv2.dilate(core_m, np.ones((5, 5), np.uint8))
        halo_a = cv2.GaussianBlur(halo_m.astype(np.float32) * 145.0, (0, 0), 1.0)
        core_a = cv2.GaussianBlur(core_m.astype(np.float32) * 245.0, (0, 0), 0.5)
        out = np.zeros_like(brow)
        # Warm soft peach halo underneath
        out[:, :, 0] = 255
        out[:, :, 1] = 228
        out[:, :, 2] = 212
        out[:, :, 3] = np.clip(halo_a, 0, 255).astype(np.uint8)
        # Crisp dark espresso-brown eyebrow stroke on top
        top = np.zeros_like(brow)
        top[:, :, 0] = 48
        top[:, :, 1] = 26
        top[:, :, 2] = 28
        top[:, :, 3] = np.clip(core_a, 0, 255).astype(np.uint8)
        im_out = Image.fromarray(out, "RGBA")
        im_out.alpha_composite(Image.fromarray(top, "RGBA"))
        res = np.array(im_out)
        res[res[:, :, 3] < 10, 3] = 0
        return res

    brow_r_rgba = anime_brow_over_bangs(brow_r_raw)
    brow_l_rgba = anime_brow_over_bangs(brow_l_raw)

    def split_upper_lower(lash: np.ndarray, ew: np.ndarray):
        ew_ys, _ = np.where(ew[:, :, 3] > 40)
        split_y = int(ew_ys.min() + (ew_ys.max() - ew_ys.min()) * 0.72) if len(ew_ys) else 608
        up = mask_rgba(lash, yy < split_y)
        lo = mask_rgba(lash, yy >= split_y)
        return up, lo

    el_r_rgba, low_r_rgba = split_upper_lower(lash_r_full, ew_r_rgba)
    el_l_rgba, low_l_rgba = split_upper_lower(lash_l_full, ew_l_rgba)
    smile_r_rgba = make_smile_crescent_from_nb3_lash(el_r_rgba)
    smile_l_rgba = make_smile_crescent_from_nb3_lash(el_l_rgba)

    face_bg = np.where(face_rgba[:, :, 3:4] > 128, face_rgba[:, :, :3], 255)
    diff_fn = np.abs(ref_rgb.astype(int) - face_bg.astype(int)).max(axis=2)
    nose_m = (diff_fn > 10) & (yy >= 624) & (yy < 666) & (xx >= 630) & (xx < 652)
    lip_m = (diff_fn > 10) & (yy >= 690) & (yy < 726) & (xx >= 612) & (xx < 668)
    lip_m = cv2.dilate(lip_m.astype(np.uint8), np.ones((2, 2), np.uint8)) > 0
    nose_rgba = np.dstack([ref_rgb, (nose_m.astype(np.uint8) * 255)])
    lip_closed_rgba = np.dstack([ref_rgb, (lip_m.astype(np.uint8) * 255)])

    layers: list[tuple[str, np.ndarray]] = [
        ("back hair", back_hair_rgba),
        ("back_strand_l", back_strand_l_rgba),
        ("back_strand_r", back_strand_r_rgba),
        ("twintail_l", twintail_l_rgba),
        ("twintail_r", twintail_r_rgba),
        ("ears-r", ear_r_rgba),
        ("ears-l", ear_l_rgba),
        ("neck", neck_rgba),
        ("topwear", topwear_rgba),
        ("jacket_l", jacket_l_rgba),
        ("jacket_r", jacket_r_rgba),
        ("tie", tie_rgba),
        ("face", face_rgba),
        ("eyewhite-r", ew_r_rgba),
        ("eyewhite-l", ew_l_rgba),
        ("irides-r", ir_r_rgba),
        ("irides-l", ir_l_rgba),
        ("lower_lash-r", low_r_rgba),
        ("lower_lash-l", low_l_rgba),
        ("eyelash-r", el_r_rgba),
        ("eyelash-l", el_l_rgba),
        ("smile_lash-r", smile_r_rgba),
        ("smile_lash-l", smile_l_rgba),
        ("nose", nose_rgba),
        ("mouth", mouth_open_rgba),
        ("lip_closed", lip_closed_rgba),
        ("bang_l", bang_l_rgba),
        ("bang_c", bang_c_rgba),
        ("bang_r", bang_r_rgba),
        ("side_hair_l", side_hair_l_rgba),
        ("side_hair_r", side_hair_r_rgba),
        ("front hair", front_crown_rgba),
        ("eyebrow-r", brow_r_rgba),
        ("eyebrow-l", brow_l_rgba),
        ("ribbon_l", ribbon_l_rgba),
        ("ribbon_r", ribbon_r_rgba),
        ("bow_l", bow_l_rgba),
        ("bow_r", bow_r_rgba),
    ]

    depth_map = {
        "bow_l": 0.05,
        "bow_r": 0.05,
        "ribbon_l": 0.08,
        "ribbon_r": 0.08,
        "eyebrow-r": 0.095,
        "eyebrow-l": 0.095,
        "front hair": 0.11,
        "side_hair_l": 0.12,
        "side_hair_r": 0.12,
        "bang_l": 0.14,
        "bang_c": 0.14,
        "bang_r": 0.14,
        "smile_lash-r": 0.23,
        "smile_lash-l": 0.23,
        "eyelash-r": 0.25,
        "eyelash-l": 0.25,
        "lower_lash-r": 0.28,
        "lower_lash-l": 0.28,
        "irides-r": 0.30,
        "irides-l": 0.30,
        "eyewhite-r": 0.35,
        "eyewhite-l": 0.35,
        "nose": 0.40,
        "lip_closed": 0.52,
        "mouth": 0.54,
        "face": 0.55,
        "tie": 0.70,
        "jacket_l": 0.74,
        "jacket_r": 0.74,
        "topwear": 0.78,
        "neck": 0.83,
        "ears-r": 0.86,
        "ears-l": 0.86,
        "twintail_l": 0.90,
        "twintail_r": 0.90,
        "back_strand_l": 0.92,
        "back_strand_r": 0.92,
        "back hair": 0.94,
    }

    psd_path = OUT_DIR / "portrait.psd"
    psd = PSDImage.new("RGBA", (S, S))
    rest_comp = Image.new("RGBA", (S, S), (255, 255, 255, 255))
    hidden_at_rest = {"smile_lash-l", "smile_lash-r", "mouth"}
    parts_meta = {}
    stats = []
    for name, arr in layers:
        im = Image.fromarray(arr, mode="RGBA")
        bbox = im.getbbox()
        if bbox is None:
            continue
        x0, y0, x1, y1 = bbox
        cropped = im.crop(bbox)
        pl = PixelLayer.frompil(cropped, psd, name, top=y0, left=x0, compression=Compression.RLE)
        if pl.has_mask():
            pl.remove_mask()  # The RGBA channel already contains the feathered alpha.
        parts_meta[name] = {
            "tag": name,
            "xyxy": [int(x0), int(y0), int(x1), int(y1)],
            "depth_median": depth_map.get(name, 0.5),
        }
        if name not in hidden_at_rest:
            rest_comp.alpha_composite(im)
        nz = int((arr[:, :, 3] > 20).sum())
        stats.append({"name": name, "bbox": [int(x0), int(y0), int(x1), int(y1)], "pixels": nz})

    psd.save(psd_path)
    (psd_path.parent / (psd_path.name + ".json")).write_text(
        json.dumps({"parts": parts_meta, "frame_size": [S, S]}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    rest_rgb = np.array(rest_comp.convert("RGB"))
    diff = np.abs(ref_rgb.astype(float) - rest_rgb.astype(float))
    mae = float(diff[ref_fg].mean())
    within8 = float((diff.max(axis=2)[ref_fg] <= 8.0).mean())
    rest_comp.convert("RGB").save(OUT_DIR / "portrait_preview.png")

    # Build 6-column layer QA board
    tw = 240
    cols = 6
    panels = [("Source", Image.fromarray(ref_rgb)), (f"Composite MAE={mae:.2f}", rest_comp.convert("RGB"))]
    for name, arr in layers:
        bg = Image.new("RGBA", (S, S), (218, 224, 230, 255))
        bg.alpha_composite(Image.fromarray(arr, mode="RGBA"))
        panels.append((name, bg.convert("RGB")))
    rows = (len(panels) + cols - 1) // cols
    board = Image.new("RGB", (cols * (tw + 10) + 10, rows * (tw + 36) + 10), (242, 240, 236))
    draw = ImageDraw.Draw(board)
    for idx, (lbl, pim) in enumerate(panels):
        r, c = divmod(idx, cols)
        px, py = 10 + c * (tw + 10), 10 + r * (tw + 36)
        draw.text((px, py), lbl, font=FONT, fill=(32, 30, 38))
        board.paste(pim.resize((tw, tw), Image.Resampling.LANCZOS), (px, py + 28))
    board.save(OUT_DIR / "layers.jpg", quality=92)

    (OUT_DIR / "layers.json").write_text(
        json.dumps(
            {
                "psd": str(psd_path),
                "layer_count": len(stats),
                "rest_mae": round(mae, 3),
                "within8": round(within8, 4),
                "layers": stats,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(
        f"Built {psd_path.name}: {len(stats)} layers | Rest-Composite MAE={mae:.3f} (within8={within8 * 100:.2f}%)"
    )


if __name__ == "__main__":
    main()
