"""Add a local bend below the existing parent hierarchy of an unkeyed mesh."""

import numpy as np

from .fit import points


def triangles(values, count):
    idx = np.asarray(values)
    if (idx.ndim != 2 or idx.shape[1] != 3 or not len(idx)
            or idx.dtype.kind not in "iu" or idx.min() < 0 or idx.max() >= count):
        raise ValueError("Expected nonempty triangles of three valid vertex indices")
    return idx


def cross(a, b):
    return a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]


def area_bounds(xy, delta, faces):
    """Return the worst signed area ratios per triangle along a linear displacement."""
    a, b, c = xy[faces].transpose(1, 0, 2)
    da, db, dc = delta[faces].transpose(1, 0, 2)
    u, v, du, dv = b - a, c - a, db - da, dc - da
    area = cross(u, v)
    if np.any(np.abs(area) <= 1e-12):
        raise ValueError("Degenerate triangle in the rest mesh")
    linear = (cross(du, v) + cross(u, dv)) / area
    quadratic = cross(du, dv) / area
    stationary = np.divide(-linear, 2 * quadratic, out=np.zeros_like(area), where=quadratic > 0)

    def worst(end):
        t = np.clip(stationary, 0, end)
        return np.minimum(1., np.minimum(1 + end * (linear + end * quadratic),
                                         1 + t * (linear + t * quadratic)))

    return worst


def limit_bend(xy, delta, faces, minimum):
    """Bound signed area over the entire linear interpolation, including interior minima."""
    if not 0 < minimum < 1:
        raise ValueError("min_area_ratio must lie strictly between zero and one")
    bounds = area_bounds(xy, delta, faces)

    def worst(end):
        return float(bounds(end).min())

    scale = 1.
    if worst(scale) < minimum:
        scale, high = 0., 1.
        for _ in range(40):
            mid = (scale + high) / 2
            if worst(mid) >= minimum:
                scale = mid
            else:
                high = mid
    return delta * scale, scale, worst(scale)


def bend(mesh, spec):
    """Mesh inputs and displacements use fractions of the mesh's own bounding box."""
    xy = points(mesh["vertices"], 2, "vertices")
    idx = triangles(mesh["triangles"], len(xy))
    span = np.asarray(spec["size"], dtype=float)
    anchors = points([spec["root"], spec["tip"]], 2, "root/tip")
    if span.shape != (2,) or not np.isfinite(span).all() or min(span) <= 0:
        raise ValueError("Expected positive width and height")
    if np.any(anchors < 0) or np.any(anchors > 1) or np.any(xy < 0) or np.any(xy > 1):
        raise ValueError("Anchors and vertices must be normalized to [0,1]")
    root, tip = anchors * span
    arm = xy * span - root
    axis = tip - root
    hold, power, degrees = spec["hold"], spec["power"], spec["degrees"]
    if (not np.isfinite([hold, power, degrees]).all() or not 0 <= hold < 1
            or power <= 0 or not 0 < abs(degrees) < 180 or not axis.any()):
        raise ValueError("Check hold, power, bend angle and distinct anchors")
    weight = np.clip(((arm @ axis) / (axis @ axis) - hold) / (1 - hold), 0, 1) ** power
    endpoints = {}
    for name, sign in (("negative", -1), ("positive", 1)):
        theta = np.deg2rad(degrees * sign) * weight
        perpendicular = np.column_stack((-arm[:, 1], arm[:, 0]))
        shift = (np.cos(theta) - 1)[:, None] * arm + np.sin(theta)[:, None] * perpendicular
        delta, factor, ratio = limit_bend(xy, shift / span, idx, spec["min_area_ratio"])
        if not np.any(np.abs(delta) > 1e-9):
            raise ValueError("No moving vertices. Check the root and tip")
        endpoints[name] = dict(delta=delta.tolist(), scale=factor, min_area_ratio=ratio)
    return endpoints


def spring(spec, parameter):
    weights = spec["drivers"]
    inputs = [dict(parameter=k, weight=abs(v), type="x", reflect=v > 0)
              for k, v in weights.items()]
    if not np.isclose(sum(abs(v) for v in weights.values()), 100., rtol=0., atol=1e-6):
        raise ValueError("Absolute driver weights must sum to 100")
    scale = spec["scale"]
    segment = {k: spec[k] for k in ("length", "delay", "mobility", "acceleration")}
    if (not np.isfinite([scale, *segment.values()]).all() or not scale or spec["length"] <= 0
            or spec["acceleration"] < 0 or not 0 <= spec["mobility"] <= 1 or not 0 <= spec["delay"] <= 1):
        raise ValueError("Invalid segment or scale")
    return dict(id=spec["id"], name=spec["id"], enabled=True, inputs=inputs,
                normalization=dict(position=dict(min=-10., max=10., default=0.)),
                outputs=[dict(parameter=parameter, vertex=1, scale=abs(scale), weight=100., reflect=scale < 0)],
                segments=[segment])


def edits(target, spec, endpoints, vertices):
    parameter = spec["parameter"]
    keys = [{parameter: v} for v in (0., -1., 1.)]
    requests = [
        dict(operation="parameter_create", request=dict(parameter_id=parameter, name=spec["name"],
                                                       min=-1., max=1., default=0.)),
        dict(operation="keyform_apply", request=dict(changes=[
            dict(op="seed", target=target, key=k) for k in keys])),
    ]
    moves = []
    for k, side in zip(keys[1:], ("negative", "positive")):
        # PSD2Live 3.6.7 interprets each change in the bounds left by the
        # preceding change on that key. Keep the solver in rest coordinates.
        current = np.array(vertices, dtype=float, copy=True)
        delta = np.asarray(endpoints[side]["delta"])
        active = np.flatnonzero(np.any(delta, axis=1))
        for start in range(0, len(active), 16):
            batch = active[start:start + 16]
            span = np.ptp(current, axis=0)
            if np.any(span <= 0):
                raise ValueError("Zero extent while applying bend")
            ops = [dict(type="translate", selection=dict(indices=[int(i)]),
                        delta=(delta[i] / span).tolist()) for i in batch]
            moves.append(dict(target=target, key=k, operations=ops))
            current[batch] += delta[batch]
    for start in range(0, len(moves), 64):
        requests.append(dict(operation="rig_deform", request=dict(changes=moves[start:start + 64])))
    if "physics" in spec:
        requests.append(dict(operation="physics_put", request=spring(spec["physics"], parameter)))
    return requests


def patch_project(project, spec, out):
    from editor import inspect_all, isolated_editor, perform, tool

    with isolated_editor() as rpc:
        perform(rpc, "project_open", path=str(project.resolve(strict=True)))
        matches = [o["target"] for o in inspect_all(rpc, "objects")
                   if o["target"].startswith("mesh:") and o["name"] == spec["layer"]]
        if len(matches) != 1:
            raise ValueError("Expected exactly one mesh with the specified layer name")
        target = matches[0]
        params = {p["id"] for p in inspect_all(rpc, "parameters")}
        if spec["parameter"] in params:
            raise ValueError("Choose a new bend parameter")
        if "physics" in spec:
            ph = spec["physics"]
            if set(ph["drivers"]) - params:
                raise ValueError("Unknown physics driver")
            groups = tool(rpc, "workspace_inspect", scope="physics")["data"]["groups"]
            if any(g["id"] == ph["id"] for g in groups):
                raise ValueError("Choose a new physics group ID")
        obj = tool(rpc, "workspace_inspect", scope="objects", target=target)["data"]
        if obj["axes"] or obj["forms"] != 1:
            raise ValueError("Use a mesh without local keyforms. Parent bindings are fine")

        def topology(section, count):
            data = tool(rpc, "mesh_get_topology", target=target, section=section, limit=4096)["data"]
            rows = data["items"]
            if [r[0] for r in rows] != list(range(data[count])):
                raise ValueError("Incomplete topology or unexpected vertex order")
            return np.asarray([r[1:] for r in rows])

        xy = topology("vertices", "vertex_count")
        if np.any(np.ptp(xy, axis=0) == 0):
            raise ValueError("Mesh has zero extent")
        mesh = {"vertices": (xy - xy.min(axis=0)) / np.ptp(xy, axis=0),
                "triangles": topology("triangles", "triangle_count")}
        result = bend(mesh, spec)
        perform(rpc, "workspace_apply_edits", summary="Local bend",
                edits=edits(target, spec, result, mesh["vertices"]))
        after = tool(rpc, "workspace_inspect", scope="objects", target=target)["data"]
        if after["forms"] != 3 or after["axes"].get(spec["parameter"]) != [-1., 0., 1.]:
            raise RuntimeError("Unexpected bend keyforms")
        perform(rpc, "project_save_as", path=str(out.resolve() / "bend.psd2live"))
        runtime = out.resolve() / "runtime"
        runtime.mkdir()
        perform(rpc, "project_export_model", output_directory=str(runtime))
        return result
