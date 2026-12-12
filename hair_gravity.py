"""Add curved, roll-dependent settling to independent vertical locks."""

from itertools import product
import numpy as np

from editor import perform, tool

Z, BZ = "ParamAngleZ", "ParamBodyAngleZ"
# Parent rotation gets the root almost right. Integrate the residual along the lock.
ROOT_RATIO = {
    "side_hair_l": 0.052,
    "side_hair_r": 0.052,
    "back hair": 0.22,
    "bang_l": 0.046,
    "bang_c": 0.046,
    "bang_r": 0.046,
    "twintail_l": 1.05,
    "twintail_r": 1.05,
    "back_strand_l": 0.96,
    "back_strand_r": 0.96,
}


def smooth(start, end, x):
    t = np.clip((x - start) / (end - start), 0.0, 1.0)
    return t * t * (3 - 2 * t)


def displacement(name, uv, aspect, side, degrees):
    """Return local fractional vertex offsets. Side +1 is the viewer's left."""
    x, y = uv.T
    count = 512
    t = (np.arange(count) + 0.5) / count
    if name.startswith("side_hair"):
        # Delay the inside bend until below the cheek.
        start, end = (0.35, 0.68) if side * degrees > 0 else (0.11, 0.51)
        weight = 0.05 * smooth(0.04, 0.26, t) + 0.89 * smooth(start, end, t)
    elif name.startswith("bang"):
        weight = 0.087 * smooth(0.22, 0.79, t)
    elif name == "back hair":
        weight = 0.91 * smooth(0.17, 0.43, t)
    else:
        weight = 0.8 * smooth(0.20, 0.49, t)
    angle = np.radians(degrees) * weight

    def integrate(samples):
        return np.interp(y, np.linspace(0, 1, count + 1), np.r_[0, np.cumsum(samples) / count])

    dx = integrate(np.sin(angle)) * aspect
    dy = integrate(np.cos(angle) - 1)
    if name == "back hair":
        # Retain coverage behind the neck when the lifted edge swings inward.
        edge = smooth(0.03, 0.39, (0.5 - x) * np.sign(degrees))
        dx -= 0.17 * degrees / 25 * smooth(0.2, 0.65, y) * edge
        dy += 0.14 * abs(degrees / 27) * smooth(0.51, 1.0, y) * edge
    return dx, dy


def translations(values, axis):
    """Encode simultaneous per-vertex movement in at most 16 subset operations."""
    lo, span = values.min(), np.ptp(values)
    ops = []

    def add(indices, amount):
        if len(indices) and abs(amount) > 1e-9:
            delta = [0.0, 0.0]
            delta[axis] = float(amount)
            ops.append(dict(type="translate", delta=delta, selection=dict(indices=indices)))

    add(list(range(len(values))), lo)
    if span > 1e-9:
        codes = np.rint((values - lo) * 32767 / span).astype(int)
        for bit in range(15):
            mask = 1 << bit
            add(np.flatnonzero(codes & mask).tolist(), span * mask / 32767)
    return ops


def bind(rpc, mesh, name, box, face, head_deg, body_deg):
    target = "mesh:" + mesh
    if tool(rpc, "workspace_inspect", scope="objects", target=target)["data"]["axes"]:
        return "skipped: authored axes"
    rows = tool(rpc, "mesh_get_topology", target=target, section="vertices", limit=4096)["data"]["items"]
    if not rows or len(rows) >= 4096 or any(int(row[0]) != i for i, row in enumerate(rows)):
        raise ValueError(f"Incomplete topology for {name}")
    points = np.array(rows, dtype=float)[:, 1:]
    span = np.ptp(points, axis=0)
    w, h = box[2] - box[0], box[3] - box[1]
    if min(w, h, *span) <= 0:
        raise ValueError(f"Empty bounds for {name}")
    uv = (points - points.min(axis=0)) / span
    side = 1 if box[0] + box[2] < face[0] + face[2] else -1
    keys = [{Z: z, BZ: b} for z, b in product((-30, 0, 30), (-10, 0, 10))]
    perform(rpc, "keyform_apply", changes=[dict(op="seed", target=target, key=k) for k in keys])
    edits = []
    for key in keys:
        roll, body = key[Z] / 30, key[BZ] / 10
        angle = key[Z] + 3 * body - ROOT_RATIO[name] * (head_deg * roll + body_deg * body)
        dx, dy = displacement(name, uv, h / w, side, angle)
        if name.startswith(("back_strand", "twintail")):
            dy += 0.16 * max(0, roll * side) * smooth(0.29, 0.97, uv[:, 1])
        for axis, values in enumerate((dx, dy)):
            ops = translations(values, axis)
            if ops:
                edits.append(dict(target=target, key=key, operations=ops))
    diag = perform(rpc, "rig_deform", changes=edits)["data"]["geometry_diagnostics"]
    if not diag["safe"]:
        raise ValueError(f"Unsafe gravity deformation in {name}: {diag.get('violations', [])[:1]}")
    return "bound"
