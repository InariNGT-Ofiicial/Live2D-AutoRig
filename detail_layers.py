"""Bind opacity curves to prepared *separate* highlight, tooth and iris-cover meshes."""

import argparse
from itertools import product
from math import prod
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from editor import inspect_all, isolated_editor, perform, tool

OPEN = "ParamMouthOpenY"
FORM = "ParamMouthForm"
BLINK = {
    0: 0,
    0.06: 0,
    0.12: 0.60,
    0.22: 1.0,
    0.44: 1.0,
    0.53: 0.95,
    0.63: 0.75,
    0.74: 0.36,
    0.89: 0.026,
    1.0: 0.0,
}


def targets(recipe):
    """Yield layer, key axes, opacity function. Keep unrelated channels untouched."""
    for side, name in recipe.get("iris_cover", {}).items():
        if side not in ("L", "R"):
            raise ValueError("Eye sides must be L or R")
        pid = f"ParamEye{side}Open"
        yield name, {pid: list(BLINK)}, lambda k, p=pid: BLINK[k[p]]
    if recipe.get("teeth"):
        axes = {
            OPEN: [0.0, 0.055, 0.12, 0.35, 0.5, 0.65, 0.82, 1.0],
            FORM: [-1.0, -0.45, -0.35, 0.0, 0.45, 0.65, 1.0],
        }
        yield recipe["teeth"], axes, lambda k: float(k[OPEN] == 1.0 and k[FORM] == 0.45)
    for panel in recipe.get("highlights", []):
        if len(panel["layers"]) != 3 or not panel["drivers"]:
            raise ValueError("Highlights need three layers and at least one driver")
        drivers = panel["drivers"]
        axes = {p: [-span, 0.0, span] for p, (span, gain) in drivers.items()}
        if any(span <= 0 for span, gain in drivers.values()):
            raise ValueError("Use a positive half-range for every light driver")
        for i, name in enumerate(panel["layers"]):

            def opacity(key, center=i - 1, mix=drivers, bias=panel.get("bias", 0)):
                angle = bias + sum(key[p] / span * gain for p, (span, gain) in mix.items())
                return round(0.985 * max(0.0, 1 - abs(max(-1.0, min(1.0, angle)) - center)), 6)

            yield name, axes, opacity


def channel_plan(target, existing, axes, opacity):
    """Preserve a prepared mesh's authored geometry and secondary axes."""
    grid = {p: sorted(set(vals) | set(axes.get(p, []))) for p, vals in existing.items()}
    grid.update({p: vals for p, vals in axes.items() if p not in grid})
    count = prod(map(len, grid.values()))
    if count > 512:
        raise ValueError(f"{target} needs {count} keys. Reduce the driver set.")
    keys = [dict(zip(grid, values)) for values in product(*grid.values())]

    def alpha(k):
        # Existing eye keys can be between two samples of the iris curve.
        pid = next(iter(axes))
        if axes[pid] != list(BLINK) or k[pid] in axes[pid]:
            return opacity(k)
        samples = axes[pid]
        x = k[pid]
        if not samples[0] < x < samples[-1]:
            return 0.0
        hi = next(i for i, t in enumerate(samples) if t > x)
        a, b = samples[hi - 1 : hi + 1]
        return (opacity({pid: a}) * (b - x) + opacity({pid: b}) * (x - a)) / (b - a)

    return (
        [
            dict(op="seed", target=target, key=k)
            for k in keys
            if any(value not in existing.get(p, []) for p, value in k.items())
        ],
        [dict(op="set", target=target, key=k, channels=dict(opacity=alpha(k))) for k in keys],
    )


def apply(rpc, recipe):
    meshes = [m for m in inspect_all(rpc, "objects") if m["target"].startswith("mesh:")]
    pids = {p["id"] for p in inspect_all(rpc, "parameters")}
    plans = {}
    for name, axes, opacity in targets(recipe):
        hits = [m["target"] for m in meshes if m["name"] == name]
        if len(hits) != 1 or name in plans:
            raise ValueError(f"Expected one unique prepared layer: {name}")
        if not axes.keys() <= pids:
            raise ValueError(f"Missing drivers for {name}: {axes.keys() - pids}")
        target = hits[0]
        info = tool(rpc, "workspace_inspect", scope="objects", target=target)["data"]
        plans[name] = channel_plan(target, info["axes"], axes, opacity)
    if not plans:
        raise ValueError("Empty detail recipe")
    for batches in plans.values():
        for edits in batches:
            for offset in range(0, len(edits), 100):
                perform(rpc, "keyform_apply", changes=edits[offset : offset + 100])
    return {name: len(sets) for name, (_, sets) in plans.items()}


def bind(project, out, recipe):
    out = out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    with TemporaryDirectory() as tmp, isolated_editor() as rpc:
        src = shutil.copyfile(project, Path(tmp) / project.name)
        perform(rpc, "project_open", path=str(src))
        counts = apply(rpc, recipe)
        perform(rpc, "project_save_as", path=str(out / project.name))
        runtime = out / "runtime"
        runtime.mkdir()
        perform(rpc, "project_export_model", output_directory=str(runtime))
    return counts


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--project", required=True, type=Path)
    ap.add_argument("--recipe", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    args = ap.parse_args()
    print(bind(args.project, args.out, json.loads(args.recipe.read_text(encoding="utf-8-sig"))))
