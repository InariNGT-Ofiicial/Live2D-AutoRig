"""Corrections in drawing coordinates. The origin is at the top left."""

import numpy as np


def points(values, width, name):
    a = np.asarray(values, dtype=float)
    if a.ndim != 2 or not len(a) or a.shape[1] != width or not np.isfinite(a).all():
        raise ValueError(f"{name}: expected nonempty rows of {width} finite numbers")
    return a


def pitch(config):
    """Vertical residual relative to two neutral-pitch poses at the SAME yaw."""
    left, top, width, height = config["bounds"]
    rows, cols = config["cells"]
    stiffness = config["smooth"]
    if (not np.isfinite([left, top, width, height, stiffness]).all()
            or min(width, height, stiffness) <= 0 or min(rows, cols) < 1
            or not all(type(n) is int for n in (rows, cols))):
        raise ValueError("Expected positive bounds, integer grid dimensions and positive smoothness")
    samples = points(config["samples"], 7, "pitch samples")
    x, y, base0, base, ref0, ref, weight = samples.T
    u, v = (x - left) / width, (y - top) / height
    if np.any(weight <= 0) or min(u.min(), v.min()) < 0 or max(u.max(), v.max()) > 1:
        raise ValueError("Check landmark bounds and positive weights")
    # Each observation affects the four surrounding controls.
    wx = np.maximum(0, 1 - np.abs(u[:, None] * cols - np.arange(cols + 1)))
    wy = np.maximum(0, 1 - np.abs(v[:, None] * rows - np.arange(rows + 1)))
    basis = (wy[:, :, None] * wx[:, None, :]).reshape(len(x), -1)
    residual = (ref - ref0) - (base - base0)
    eye = np.eye(basis.shape[1]).reshape(rows + 1, cols + 1, -1)
    penalty = np.zeros((basis.shape[1], basis.shape[1]))
    for axis in (0, 1):
        for order, scale in [(1, 1), (2, 3)]:
            d = np.diff(eye, n=order, axis=axis).reshape(-1, basis.shape[1])
            penalty += scale * d.T @ d
    weighted = basis.T * (weight / weight.mean())
    dy = np.linalg.solve(weighted @ basis + stiffness * penalty, weighted @ residual)
    error = residual - basis @ dy
    return {"dy": dy.reshape(rows + 1, cols + 1).tolist(),
            "before_rms": float(np.sqrt(np.mean(residual ** 2))),
            "after_rms": float(np.sqrt(np.mean(error ** 2)))}


def contact(config):
    """Fit the visible bottom of a rotated outline, with a separate support weight."""
    from scipy.interpolate import PchipInterpolator

    floor, fps = config["floor"], config["fps"]
    if not np.isfinite([floor, fps]).all() or fps <= 0 or not config["tracks"]:
        raise ValueError("Expected a finite floor, positive fps and at least one track")
    result = {}
    for name, spec in config["tracks"].items():
        keys = points(spec["keys"], 7, name)
        t = keys[:, 0]
        if len(t) < 2 or np.any(np.diff(t) <= 0):
            raise ValueError(f"{name}: key times must increase")
        if np.any((keys[:, 5] < 0) | (keys[:, 5] > 1)) or np.any(keys[:, 6] <= 0):
            raise ValueError(f"{name}: lock must be in [0, 1] and scale positive")
        poses = sorted((float(k), points(p, 2, name)) for k, p in spec["outlines"].items())
        angles = np.array([k for k, _ in poses])
        if not len(poses) or not np.isfinite(angles).all() or np.any(np.diff(angles) <= 0):
            raise ValueError(f"{name}: provide distinct finite projection angles")
        if keys[:, 3].min() < angles[0] or keys[:, 3].max() > angles[-1]:
            raise ValueError(f"{name}: projected outlines do not cover the requested tilt")
        # Keep the last key even when the duration isn't a multiple of the sample interval.
        times = np.arange(int(np.ceil((t[-1] - t[0]) * fps))) / fps + t[0]
        times = np.append(times[times < t[-1] - 1e-10], t[-1])
        curve = PchipInterpolator(t, keys[:, 1:], axis=0)
        samples = []
        for time, (center, bottom, tilt, roll, lock, scale) in zip(times, curve(times)):
            angle, outline = poses[int(np.argmin(np.abs(angles - tilt)))]
            c, s = np.cos(np.radians(roll)), np.sin(np.radians(roll))
            x, y = (scale * outline).T
            if spec.get("mirror", False):
                x = -x
            rx, ry = c * x - s * y, s * x + c * y
            gap = max(0.0, floor - bottom) * (1 - np.clip(lock, 0, 1))
            offset = [center - (rx.min() + rx.max()) / 2, floor - gap - ry.max()]
            samples.append(dict(t=time, offset=offset, tilt=angle, roll=roll, scale=scale,
                                clearance=gap, lock=lock))
        result[name] = {"mirror": bool(spec.get("mirror", False)), "frames": samples}
    return {"floor": floor, "fps": fps, "tracks": result}
