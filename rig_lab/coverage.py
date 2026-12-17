"""Test a reference cutout against the UV triangles of one or more drawables."""

from itertools import product

import numpy as np
from PIL import Image

from .fit import points
from .strand import triangles


def rasterize(shape, uv, faces):
    """Test pixel centers against either triangle winding, in tile-local pixels."""
    height, width = shape
    mask = np.zeros(shape, dtype=bool)
    for tri in uv[faces]:
        left, top = np.maximum(0, np.floor(tri.min(axis=0)).astype(int))
        right, bottom = np.minimum([width, height], np.ceil(tri.max(axis=0)).astype(int))
        if left >= right or top >= bottom:
            continue
        origin, b, c = tri
        ux, uy = b - origin
        vx, vy = c - origin
        det = ux * vy - uy * vx
        if abs(det) <= 1e-10:
            continue
        y, x = np.ogrid[top:bottom, left:right]
        x, y = x + 0.5 - origin[0], y + 0.5 - origin[1]
        s = (x * vy - y * vx) / det
        t = (y * ux - x * uy) / det
        mask[top:bottom, left:right] |= (s >= -1e-5) & (t >= -1e-5) & (s + t <= 1.00001)
    return mask


def check_tile(alpha, spec, geom, threshold):
    if (alpha.ndim != 2 or not alpha.size or not np.isfinite(alpha).all()
            or alpha.min() < 0 or alpha.max() > 255):
        raise ValueError("Expected a nonempty 8-bit alpha plane")
    size = np.asarray(geom["atlas_size"], dtype=float)
    origin = np.asarray(spec["origin"], dtype=float)
    if (size.shape != (2,) or origin.shape != (2,) or not np.isfinite([size, origin]).all()
            or np.any(origin < 0) or np.any(size < origin + alpha.shape[::-1])):
        raise ValueError("Tile outside atlas. Supply the unrotated cutout at atlas resolution")
    uv = points(geom["uv"], 2, "UV").copy()
    uv[:, 1] = 1 - uv[:, 1]
    covered = rasterize(alpha.shape, uv * size - origin, triangles(geom["triangles"], len(uv)))
    if not spec["regions"]:
        raise ValueError("Specify at least one region")
    report = {}
    for name, rect in spec["regions"].items():
        l, t, r, b = rect
        if not (0 <= l < r <= alpha.shape[1] and 0 <= t < b <= alpha.shape[0]):
            raise ValueError(f"Invalid region {name}")
        selected = alpha[t:b, l:r] > threshold
        if not selected.any():
            raise ValueError(f"No reference pixels selected in {name}")
        y, x = np.where(selected & ~covered[t:b, l:r])
        report[name] = dict(samples=int(selected.sum()), uncovered=len(x), first_missing=(
            [int(x[0]) + l, int(y[0]) + t] if len(x) else None))
    return report


# Read back the actual runtime buffers, before any camera or display transforms.
PROBE = """([names, poses]) => {
    const {raw, meta, pose, pids} = probe;
    const {drawables:d, parameters:p} = raw._model;
    const selected = names.map(name => {
        const found = meta.flatMap((m,i) => m.name === name || m.id === name ? [i] : []);
        if (found.length !== 1) throw Error("Missing or ambiguous drawable: " + name);
        return found[0];
    });
    function areas(i) {
        const a = d.indices[i], xy = d.vertexPositions[i], values = [];
        for (let k=0; k<a.length; k+=3) {
            const l=2*a[k], m=2*a[k+1], n=2*a[k+2];
            const area = (xy[m]-xy[l])*(xy[n+1]-xy[l+1]) - (xy[m+1]-xy[l+1])*(xy[n]-xy[l]);
            if (!Number.isFinite(area)) throw Error("Nonfinite triangle");
            values.push(area);
        }
        return values;
    }
    pose({},0,false);
    const neutral = selected.map(areas);
    const groups = (data, n) => Array.from({length:data.length/n}, (_,i) =>
        Array.from(data.subarray(i*n, (i+1)*n)));
    const result = selected.map(i => ({
        uv:groups(d.vertexUvs[i],2), triangles:groups(d.indices[i],3), texture:d.textureIndices[i]
    }));
    if (poses.length) {
        for (const g of result) g.sweep = {poses:poses.length, flips:0, collapsed:0, min_ratio:null};
        for (const keys of poses) {
            for (const [id,v] of Object.entries(keys)) {
                const j = pids.indexOf(id);
                if (j<0 || !Number.isFinite(v) || v<p.minimumValues[j] || v>p.maximumValues[j])
                    throw Error("Unknown parameter or out of range: "+id);
            }
            pose(keys,0,false);
            selected.forEach((i,n) => {
                const stats = result[n].sweep;
                areas(i).forEach((a,k) => {
                    const r = a / neutral[n][k];
                    if (!Number.isFinite(r)) throw Error("Degenerate rest triangle in "+names[n]);
                    if (r<0) stats.flips++;
                    if (r===0) stats.collapsed++;
                    if (stats.min_ratio===null || r<stats.min_ratio) {
                        stats.min_ratio=r; stats.worst_pose=keys; stats.triangle=k;
                    }
                });
            });
        }
    }
    return result;
}"""


def live_geometry(model, vendor, chrome, names, poses):
    from preview import model_page, sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=str(chrome) if chrome else None, headless=True)
        try:
            page = model_page(browser, vendor.resolve(), model.resolve())
            files = page.evaluate("probe.config.FileReferences.Textures")
            result = page.evaluate(PROBE, [names, poses])
        finally:
            browser.close()
    for geom in result:
        texture = (model.parent / files[geom["texture"]]).resolve()
        if not texture.is_relative_to(model.parent.resolve()):
            raise ValueError("Texture outside model directory")
        with Image.open(texture) as im:
            geom["atlas_size"] = im.size
    return dict(zip(names, result))


def audit(config, root, model=None, vendor=None, chrome=None):
    specs, threshold = config["layers"], config["alpha_gt"]
    if not specs or not 0 <= threshold < 255:
        raise ValueError("Expected layers and alpha_gt in [0,255)")
    grid = config.get("grid", {})
    poses = list(config.get("poses", []))
    if grid:
        if not all(grid.values()):
            raise ValueError("Empty grid axis")
        poses.extend(dict(zip(grid, values)) for values in product(*grid.values()))
    if poses and not model:
        raise ValueError("Pose sampling requires a runtime model")
    geometry = live_geometry(model, vendor, chrome, list(specs), poses) if model else specs
    report = {}
    for name, spec in specs.items():
        source = spec["alpha"]
        if isinstance(source, str):
            with Image.open(root / source) as im:
                if "A" not in im.getbands() and "transparency" not in im.info:
                    raise ValueError("Expected a transparent reference cutout")
                channel = im.convert("RGBA").getchannel("A")
                if spec.get("trim_transparent", False):
                    channel = channel.crop(channel.getbbox())
                alpha = np.array(channel)
        else:
            alpha = np.asarray(source)
        regions = check_tile(alpha, spec, geometry[name], threshold)
        sweep = geometry[name].get("sweep") if model else None
        ok = not any(region["uncovered"] for region in regions.values())
        if sweep:
            ok = ok and not (sweep["flips"] or sweep["collapsed"])
        report[name] = dict(regions=regions, sweep=sweep, passed=ok)
    return dict(layers=report, passed=all(row["passed"] for row in report.values()))
