"""Transfer pitch or joint yaw/pitch motion from a registered grid to a tracked mesh."""

from pathlib import Path

import numpy as np
from scipy.interpolate import RegularGridInterpolator

from .fit import fit_grid, grid_basis, pitch


def arrays(spec, keys, folder):
    if "file" in spec:
        with np.load(Path(folder) / spec["file"], allow_pickle=False) as data:
            return [np.asarray(data[spec[k]], dtype=float) for k in keys]
    return [np.asarray(spec[k], dtype=float) for k in keys]


def axis(spec, key):
    if not isinstance(spec, dict) or key not in spec:
        raise ValueError(f"Missing pose axis: {key}")
    values = np.asarray(spec[key], dtype=float)
    if (values.ndim != 1 or not np.isfinite(values).all() or 0 not in values or
            len(values) != len(np.unique(values))):
        raise ValueError(f"{key}: expected distinct finite keys including zero")
    return values


def rms(vectors):
    return float(np.sqrt(np.mean(np.sum(vectors ** 2, axis=-1))))


def validate_xy(config, axes, controls, angles, vertices, target):
    """Interpolate controls in angle space, then evaluate at the held-out mesh."""
    ix, iy = [list(keys).index(0) for keys in axes]
    joint = controls[..., :2]
    separate = joint[:, iy:iy + 1] + joint[ix:ix + 1]
    vertical = np.zeros_like(joint)
    vertical[..., 1] = controls[..., 2]
    result = {"held_out": len(angles)}
    for name, grid in (("pitch_only", vertical), ("independent", separate), ("coupled", joint)):
        interpolated = RegularGridInterpolator(axes, grid)(angles)
        predicted = np.stack([grid_basis(config, pose) @ c.reshape(-1, 2)
                              for pose, c in zip(vertices, interpolated)])
        error = predicted - target
        result[name] = {"rms": rms(error), "shape_rms": rms(error - error.mean(axis=1, keepdims=True))}
    return result


def transfer_xy(config, by, bp, mesh, reference, weights):
    """Anchor both components at the frontal pose, retaining mixed-angle motion."""
    front = (list(by).index(0), list(bp).index(0))
    residual = (reference - reference[front]) - (mesh - mesh[front])
    fit = config.get("fit", config["base"])
    axes = [np.sort(axis(fit, key)) for key in ("yaw", "pitch")]
    for keys, source in zip(axes, (by, bp)):
        if not np.isin(keys, source).all() or keys[0] != source.min() or keys[-1] != source.max():
            raise ValueError("fit axes must be subsets of base axes including both endpoints")

    held = np.ones(mesh.shape[:2], dtype=bool)
    poses, controls = [], []
    yaw_index = {yaw: i for i, yaw in enumerate(by)}
    pitch_index = {tilt: j for j, tilt in enumerate(bp)}
    for yaw in axes[0]:
        i = yaw_index[yaw]
        row = []
        for tilt in axes[1]:
            j = pitch_index[tilt]
            held[i, j] = False
            # The third column is the original same-yaw pitch baseline for comparison.
            delta = residual[i, j]
            targets = np.column_stack((delta, delta[:, 1] - residual[i, front[1], :, 1]))
            grid, error = fit_grid(config, mesh[i, j], targets, weights)
            row.append(grid)
            poses.append({"yaw": float(yaw), "pitch": float(tilt),
                          "dx": grid[..., 0].tolist(), "dy": grid[..., 1].tolist(),
                          "before_rms": rms(delta), "after_rms": rms(error[:, :2])})
        controls.append(row)
    result = {"mode": "xy", "bounds": config["bounds"], "cells": config["cells"],
              "vertices": mesh.shape[2], "poses": poses}
    if held.any():
        i, j = np.nonzero(held)
        angles = np.column_stack((by[i], bp[j]))
        result["validation"] = validate_xy(config, axes, np.asarray(controls), angles,
                                           mesh[held], residual[held])
    return result


def transfer(config, folder):
    """Reference poses are pitch-major, tracking samples yaw-major. Use canvas pixels."""
    ref, base = config["reference"], config["base"]
    ry, rp = axis(ref, "yaw"), axis(ref, "pitch")
    by, bp = axis(base, "yaw"), axis(base, "pitch")
    rest, keys = arrays(ref, ["rest", "poses"], folder)
    mesh, = arrays(base, ["poses"], folder)
    if rest.ndim != 3 or rest.shape[-1] != 2 or min(rest.shape[:2]) < 2:
        raise ValueError("rest must be a grid of [x, y] points")
    if keys.shape != (len(rp), len(ry), *rest.shape):
        raise ValueError("reference poses require [pitch, yaw, row, column, xy]")
    if (mesh.ndim != 4 or mesh.shape[:2] != (len(by), len(bp)) or
            mesh.shape[2] == 0 or mesh.shape[-1] != 2):
        raise ValueError("base poses require [yaw, pitch, vertex, xy]")
    if not all(np.isfinite(a).all() for a in (rest, keys, mesh)):
        raise ValueError("Expected finite coordinates")
    xs, ys = rest[0, :, 0], rest[:, 0, 1]
    if not (np.allclose(rest[..., 0], xs, rtol=0) and np.allclose(rest[..., 1], ys[:, None], rtol=0)):
        raise ValueError("Reference rest grid must be rectilinear")
    # Read the same material point at every pose. The reference may store reversed yaw.
    neutral = list(bp).index(0)
    points = mesh[list(by).index(0), neutral]
    weights = np.asarray(config.get("weights", np.ones(len(points))), dtype=float)
    if weights.shape != (len(points),):
        raise ValueError("Expected one weight per tracked vertex")

    mode = config.get("mode", "pitch")
    if mode == "xy":
        if "fit" in config and (not np.isin(by, ry).all() or not np.isin(bp, rp).all()):
            raise ValueError("Validation needs measured reference keys at every base angle")
        sample = RegularGridInterpolator((rp, ry, ys, xs), keys, bounds_error=True)
        reference = sample((bp[None, :, None], by[:, None, None], points[:, 1], points[:, 0]))
        return transfer_xy(config, by, bp, mesh, reference, weights)
    if mode != "pitch" or "fit" in config:
        raise ValueError("Expected mode pitch or xy. Only xy accepts fit axes")
    sample = RegularGridInterpolator((rp, ry, ys, xs), keys[..., 1], bounds_error=True)

    def at(yaw, tilt):
        return sample((tilt, yaw, points[:, 1], points[:, 0]))

    frames = []
    for i, yaw in enumerate(by):
        ref0 = at(yaw, 0)
        base0 = mesh[i, neutral, :, 1]
        for j, tilt in enumerate(bp):
            current = mesh[i, j]
            rows = np.column_stack((current, base0, current[:, 1], ref0, at(yaw, tilt), weights))
            result = pitch({**config, "samples": rows})
            frames.append({"yaw": float(yaw), "pitch": float(tilt), **result})
    return {"bounds": config["bounds"], "cells": config["cells"], "vertices": len(points),
            "poses": frames}
