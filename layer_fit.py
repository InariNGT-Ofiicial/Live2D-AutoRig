"""Fit planned RGBA layers to the portrait without touching cached model outputs."""

import cv2
import numpy as np
from PIL import Image


MODES = ("keep", "align", "restore", "align_restore")


def find_shift(tile, ref, clear, left, top, radius):
    """Score bounded integer translations on a fixed set of high-opacity samples."""
    y, x = np.nonzero(tile[:, :, 3] >= 248)
    if len(x) < 48:
        return (0, 0), "too_few_samples"
    if len(x) > 2048:
        index = np.linspace(0, len(x) - 1, 2048, dtype=int)
        y, x = y[index], x[index]
    colors = tile[y, x, :3].astype(np.int16)
    if np.max(colors.std(axis=0)) < 5:
        return (0, 0), "flat"
    h, w = tile.shape[:2]
    x, y = x + left, y + top
    # Occupied pixels cannot earn a better score by sliding behind another layer.
    def score(dx, dy):
        visible = clear[y + dy, x + dx]
        error = np.abs(ref[y + dy, x + dx, :3] - colors).mean(axis=1)
        return float(np.where(visible, np.minimum(error, 48), 48).mean())

    if clear[y, x].mean() < 0.55:
        return (0, 0), "occluded"
    baseline = score(0, 0)
    if baseline < 1:
        return (0, 0), "already_aligned"
    scores = sorted(
        (score(dx, dy), dx, dy)
        for dy in range(max(-top, -radius), min(ref.shape[0] - top - h, radius) + 1)
        for dx in range(max(-left, -radius), min(ref.shape[1] - left - w, radius) + 1)
    )
    best, dx, dy = scores[0]
    if baseline - best < max(1.0, baseline * 0.15) or best > 22:
        return (0, 0), "weak_match"
    if any(value - best < 0.5 and (u, v) != (dx, dy) for value, u, v in scores):
        return (0, 0), "ambiguous"
    return (dx, dy), "aligned"


class LayerFit:
    """Process front to back so an opaque or translucent overlay protects pixels below."""

    def __init__(self, portrait):
        self.source = np.asarray(portrait.convert("RGBA"))
        self.clear = self.source[:, :, 3] == 255
        self.radius = min(8, max(2, round(max(portrait.size) / 160)))
        self.report = {}

    def place(self, name, mode, tile, rect, left, top, visible=True):
        if mode not in MODES:
            raise ValueError(f"{name}: unknown finish mode {mode!r}")
        info = self.report[name] = {"mode": mode, "shift": [0, 0], "restored_pixels": 0}
        if not visible:
            info["status"] = "alternate_pose"
            return tile, left, top
        x0, y0, x1, y1 = rect
        if mode in ("align", "align_restore"):
            shift, info["status"] = find_shift(
                np.asarray(tile), self.source[y0:y1, x0:x1], self.clear[y0:y1, x0:x1],
                left - x0, top - y0, self.radius,
            )
            info["shift"] = list(shift)
            left, top = left + shift[0], top + shift[1]
        else:
            info["status"] = "position_kept"
        region = np.s_[top:top + tile.height, left:left + tile.width]
        rgba = np.asarray(tile)
        if mode in ("restore", "align_restore"):
            ref = self.source[region][:, :, :3]
            delta = np.abs(rgba[:, :, :3].astype(np.int16) - ref).max(axis=2)
            # Require the entire 3x3 neighbourhood to be opaque, unobstructed and
            # similar. Keep painted continuations, edge antialiasing and alpha.
            safe = self.clear[region] & (rgba[:, :, 3] == 255) & (delta <= 24)
            interior = cv2.erode(safe.astype(np.uint8), np.ones((3, 3), np.uint8),
                                 borderType=cv2.BORDER_CONSTANT, borderValue=0)
            replace = (interior != 0) & (delta > 0)
            info["restored_pixels"] = int(replace.sum())
            if info["restored_pixels"]:
                rgba = rgba.copy()
                rgba[replace, :3] = ref[replace]
                tile = Image.fromarray(rgba)
        self.clear[region] &= rgba[:, :, 3] == 0
        return tile, left, top
