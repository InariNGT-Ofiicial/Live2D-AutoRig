"""Align a 3x3 reference grid and fit nine DIS displacement fields.

Rows correspond to Y = +30, 0, -30 and columns to X = -30, 0, +30.
The central pose is the unwarped reference.
"""

from pathlib import Path
import argparse
import json
import cv2
import numpy as np
from PIL import Image

GRID_KEYS = [
    (-30, 30),
    (0, 30),
    (30, 30),
    (-30, 0),
    (0, 0),
    (30, 0),
    (-30, -30),
    (0, -30),
    (30, -30),
]


def smoothstep(a: float, b: float, x: np.ndarray) -> np.ndarray:
    t = np.clip((x - a) / max(1e-6, b - a), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def lattice_safe(rest: np.ndarray, disp: np.ndarray) -> dict:
    pts = rest + disp
    min_area = 1e9
    for r in range(pts.shape[0] - 1):
        for c in range(pts.shape[1] - 1):
            p00, p10, p11, p01 = pts[r, c], pts[r, c + 1], pts[r + 1, c + 1], pts[r + 1, c]
            a1 = 0.5 * ((p10[0] - p00[0]) * (p11[1] - p00[1]) - (p10[1] - p00[1]) * (p11[0] - p00[0]))
            a2 = 0.5 * ((p11[0] - p00[0]) * (p01[1] - p00[1]) - (p11[1] - p00[1]) * (p01[0] - p00[0]))
            min_area = min(min_area, float(a1), float(a2))
    return {"safe": min_area > 50.0, "min_tri_area": round(min_area, 2)}


def tag(x: int, y: int) -> str:
    return f"x{x:+d}_y{y:+d}".replace("+0", "0")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--grid", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--size", type=int, default=1280)
    args = ap.parse_args()

    out_dir = args.out
    out_dir.mkdir(parents=True, exist_ok=True)
    audit_dir = out_dir / "aligned_cells"
    audit_dir.mkdir(parents=True, exist_ok=True)

    S = args.size
    if S < 128:
        ap.error("--size must be at least 128")
    im = Image.open(args.grid).convert("RGB")
    gw, gh = im.size
    cw, ch = gw / 3.0, gh / 3.0

    # Extract 9 cells, normalize each to SxS
    cells = {}
    for idx, (ax, ay) in enumerate(GRID_KEYS):
        r, c = divmod(idx, 3)
        box = (int(round(c * cw)), int(round(r * ch)), int(round((c + 1) * cw)), int(round((r + 1) * ch)))
        crop = im.crop(box).resize((S, S), Image.Resampling.LANCZOS)
        cells[(ax, ay)] = np.array(crop)

    neutral = cells[(0, 0)]
    n_gray = cv2.cvtColor(neutral, cv2.COLOR_RGB2GRAY).astype(np.float32)

    # Collar/torso registration ROI: bottom 28% of canvas (y=0.72..0.98, x=0.18..0.82)
    y0, y1 = int(S * 0.72), int(S * 0.98)
    x0, x1 = int(S * 0.18), int(S * 0.82)
    win = cv2.createHanningWindow((x1 - x0, y1 - y0), cv2.CV_32F)
    # Odd DFT dimensions can shift OpenCV's correlation peak by half a pixel.
    # Measure that offset on the neutral patch for this resolution.
    anchor = n_gray[y0:y1, x0:x1] * win
    (bias_x, bias_y), _ = cv2.phaseCorrelate(anchor, anchor)

    # Attenuate head motion over the torso at 71 to 81 percent of canvas height.
    taper_a, taper_b = int(S * 0.71), int(S * 0.81)
    xs = np.linspace(0, S - 1, 9)
    ys = np.linspace(0, S - 1, 9)
    gx, gy = np.meshgrid(xs, ys)
    rest = np.stack([gx, gy], axis=-1)

    dis = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM)
    dis.setFinestScale(1)
    dis.setVariationalRefinementIterations(5)
    raw_flows = {}
    reg_shifts = {}

    for ax, ay in GRID_KEYS:
        s = tag(ax, ay)
        img = cells[(ax, ay)]
        gray = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY).astype(np.float32)
        if (ax, ay) == (0, 0):
            dx, dy, resp = 0.0, 0.0, 1.0
        else:
            (dx, dy), resp = cv2.phaseCorrelate(anchor, gray[y0:y1, x0:x1] * win)
            dx, dy = dx - bias_x, dy - bias_y
            if resp <= 0 or abs(dx) > S * 0.08 or abs(dy) > S * 0.08:
                dx, dy = 0.0, 0.0
        reg_shifts[(ax, ay)] = (dx, dy)
        reg = cv2.warpAffine(img, np.float32([[1, 0, -dx], [0, 1, -dy]]), (S, S), borderValue=(255, 255, 255))
        Image.fromarray(reg).save(audit_dir / f"{s}.jpg", quality=92)
        reg_gray = cv2.cvtColor(reg, cv2.COLOR_RGB2GRAY)
        n_u8 = cv2.cvtColor(neutral, cv2.COLOR_RGB2GRAY)

        if (ax, ay) == (0, 0):
            flow = np.zeros((S, S, 2), np.float32)
        else:
            flow = dis.calc(n_u8, reg_gray, None)
            head_mean = flow[int(S * 0.24) : int(S * 0.62), int(S * 0.34) : int(S * 0.66)].mean(axis=(0, 1))
            wing_y = (1.0 - smoothstep(S * 0.52, S * 0.72, np.arange(S)))[:, None]
            wing_x = np.maximum(
                1.0 - smoothstep(S * 0.16, S * 0.34, np.arange(S)), smoothstep(S * 0.66, S * 0.84, np.arange(S))
            )[None, :]
            wing_blend = (wing_y * wing_x)[:, :, None] * 0.45
            flow = flow * (1.0 - wing_blend) + head_mean[None, None, :] * wing_blend
            # Smooth local displacement before sampling the coarse control lattice.
            flow = cv2.GaussianBlur(flow, (0, 0), 26)
            flow *= (1.0 - smoothstep(taper_a, taper_b, np.arange(S)))[:, None, None]
        raw_flows[(ax, ay)] = flow

    def mirror_flow_x(fl: np.ndarray) -> np.ndarray:
        m = fl[:, ::-1, :].copy()
        m[:, :, 0] *= -1.0
        return m

    # Enforce exact left-right bilateral symmetry across (-30, y) <-> (+30, y) and (0, ±30)
    sym_flows = {}
    for ay in (30, 0, -30):
        fl_l = raw_flows[(-30, ay)]
        fl_r = raw_flows[(30, ay)]
        sym_l = 0.5 * (fl_l + mirror_flow_x(fl_r))
        sym_flows[(-30, ay)] = sym_l
        sym_flows[(30, ay)] = mirror_flow_x(sym_l)
        fl_c = raw_flows[(0, ay)]
        sym_flows[(0, ay)] = 0.5 * (fl_c + mirror_flow_x(fl_c)) if ay != 0 else np.zeros((S, S, 2), np.float32)

    fields = {}
    stats = {}
    for ax, ay in GRID_KEYS:
        s = tag(ax, ay)
        flow = sym_flows[(ax, ay)]
        dx, dy = reg_shifts[(ax, ay)]
        grid = flow[
            np.clip(rest[..., 1].astype(int), 0, S - 1), np.clip(rest[..., 0].astype(int), 0, S - 1)
        ].astype(float)
        factor = 1.0
        while not lattice_safe(rest, grid * factor)["safe"] and factor > 0.1:
            factor *= 0.9
        grid *= factor
        if not lattice_safe(rest, grid)["safe"]:
            raise ValueError(f"Fold detected in pose {s}")

        fields[s] = {
            "key": {"ParamAngleX": float(ax), "ParamAngleY": float(ay)},
            "displacement_px": np.round(grid, 4).tolist(),
            "lattice": lattice_safe(rest, grid),
        }
        stats[s] = {
            "reg_shift_px": [round(float(dx), 2), round(float(dy), 2)],
            "fold_factor": round(factor, 3),
            "peak_px": round(float(np.linalg.norm(grid, axis=-1).max()), 2),
        }

    out_json = out_dir / "flow.json"
    out_json.write_text(
        json.dumps(
            {
                "grid_cells": [8, 8],
                "canvas_size": S,
                "taper_y": [taper_a, taper_b],
                "stats": stats,
                "fields": fields,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"Fitted 3x3 optical flow -> {out_json}")
    for k, v in stats.items():
        print(f"  {k}: peak={v['peak_px']}px, shift={v['reg_shift_px']}, fold_factor={v['fold_factor']}")


if __name__ == "__main__":
    main()
