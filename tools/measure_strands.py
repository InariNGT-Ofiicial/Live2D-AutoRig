"""Measure planned strands in an exported MOC3 with user-supplied local Web libraries."""
import argparse
import json
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from preview import model_page, sync_playwright


def measure(page, name, spec):
    index = page.evaluate("name=>probe.meta.findIndex(o=>o.name===name)", name)
    if index < 0:
        raise ValueError(f"Missing runtime drawable {name}")
    unit, triangles = page.evaluate("""i=>[probe.raw._model.canvasinfo.PixelsPerUnit,
        Array.from(probe.raw._model.drawables.indices[i])]""", index)
    triangles = np.array(triangles).reshape(-1, 3)

    def sample(values):
        data = page.evaluate("""([i,values])=>{probe.pose(values,0,false);
            return Array.from(probe.raw.getDrawableVertexPositions(i))}""", [index, values])
        xy = np.array(data).reshape(-1, 2) * [unit, -unit]
        if not np.isfinite(xy).all():
            raise ValueError(f"Nonfinite vertex on {name}")
        return xy

    def areas(xy):
        a, b, c = (xy[triangles[:, i]] for i in range(3))
        return (b[:,0]-a[:,0])*(c[:,1]-a[:,1]) - (c[:,0]-a[:,0])*(b[:,1]-a[:,1])

    rest = sample({})
    def nearest(uv):
        anchor = rest.min(axis=0) + np.ptp(rest, axis=0) * uv
        return np.argsort(np.linalg.norm(rest-anchor, axis=1))[:max(1, len(rest)//10)]
    root, tip = nearest(spec["pivot_uv"]), nearest(spec["tip_uv"])
    original = areas(rest)
    usable = abs(original) > 1e-7
    if not usable.any():
        raise ValueError(f"No nondegenerate triangles on {name}")
    rows = []
    for yaw in (-30, 0, 30):
        for kind, suffix in (("joint", ""), ("tail", "Tail")):
            def pose(v):
                return sample({"ParamAngleX": yaw, spec["parameter"] + suffix: v})
            low, high = pose(-1), pose(1)
            span = np.linalg.norm(high-low, axis=1)
            ratio = np.minimum(areas(low)[usable]/original[usable], areas(high)[usable]/original[usable])
            rows.append(dict(yaw=yaw, driver=kind, root_px=round(float(np.median(span[root])), 4),
                             tip_px=round(float(np.median(span[tip])), 4),
                             flipped=int((ratio < 0).sum()), min_area_ratio=round(float(ratio.min()), 5)))
    return dict(vertices=len(rest), reset_px=float(np.linalg.norm(sample({})-rest, axis=1).max()), poses=rows)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--export", type=Path, required=True)
    ap.add_argument("--vendor", type=Path, required=True)
    ap.add_argument("--chrome", type=Path)
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--max-root-ratio", type=float, help="Optional upper bound for root span / tip span")
    args = ap.parse_args()
    report = json.loads((args.export / "summary.json").read_text("utf-8-sig"))
    specs = {n:s for n,s in report["diagnostics"]["planned_physics"].items() if "tip_uv" in s}
    if not specs:
        ap.error("The export needs at least one planned two-segment strand with tip diagnostics")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=args.chrome, args=["--use-angle=swiftshader",
                                      "--enable-unsafe-swiftshader"])
        page = model_page(browser, args.vendor, args.export / "runtime_4k" / report["audit"]["manifest"])
        result = {n: measure(page, n, s) for n,s in specs.items()}
        browser.close()
    args.output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    for name, item in result.items():
        for row in item["poses"]:
            ratio = args.max_root_ratio
            if (row["min_area_ratio"] < 0.01 or item["reset_px"] > 0.01 or
                    (ratio is not None and (row["tip_px"] <= 0 or row["root_px"] > ratio * row["tip_px"]))):
                raise ValueError(f"{name} failed the motion check: {row}, reset={item['reset_px']}")
    print(f"Measured {len(result)} planned strands in Cubism Web: {args.output}")


if __name__ == "__main__":
    main()
