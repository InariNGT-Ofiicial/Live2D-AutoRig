"""Fit vertical corrections from a registered pose grid to a tracked mesh."""

from pathlib import Path

import numpy as np
from scipy.interpolate import RegularGridInterpolator

from .fit import pitch


def arrays(spec, keys, folder):
    if "file" in spec:
        with np.load(Path(folder) / spec["file"], allow_pickle=False) as data:
            return [np.asarray(data[spec[k]], dtype=float) for k in keys]
    return [np.asarray(spec[k], dtype=float) for k in keys]


def axis(spec, key):
    values = np.asarray(spec[key], dtype=float)
    if (values.ndim != 1 or not np.isfinite(values).all() or 0 not in values or
            len(values) != len(np.unique(values))):
        raise ValueError(f"{key}: expected distinct finite keys including zero")
    return values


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
    sample = RegularGridInterpolator((rp, ry, ys, xs), keys[..., 1], bounds_error=True)
    neutral = list(bp).index(0)
    points = mesh[list(by).index(0), neutral]
    weights = np.asarray(config.get("weights", np.ones(len(points))), dtype=float)
    if weights.shape != (len(points),):
        raise ValueError("Expected one weight per tracked vertex")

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
