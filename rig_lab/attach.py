"""Follow a material point in a moving triangle while keeping the child's authored tip."""
import numpy as np

from .fit import points
from .strand import area_bounds, triangles


def locate(vertices, indices, point):
    target = np.asarray(point, float)
    if target.shape != (2,) or not np.isfinite(target).all():
        raise ValueError("Expected a finite attachment [x,y]")
    for face in indices:
        a, b, c = vertices[face]
        basis = np.column_stack((b-a, c-a))
        if abs(np.linalg.det(basis)) < 1e-10:
            continue
        u, v = np.linalg.solve(basis, target-a)
        w = np.array([1-u-v, u, v])
        if w.min() >= -1e-7:
            return face, w
    raise ValueError("Attachment outside every triangle, check the material or coordinate frame")


def attach(spec):
    meshes = [spec["parent"], spec["child"]]
    parent, child = [points(m["vertices"], 2, "vertices") for m in meshes]
    pi, ci = [triangles(m["triangles"], len(v)) for m, v in zip(meshes, [parent, child])]
    source, sw = locate(parent, pi, spec["anchor"])
    target, tw = locate(child, ci, spec["root"])
    strength = np.asarray(spec["weights"], dtype=float)
    if (strength.shape != (len(child),) or not np.isfinite(strength).all()
            or np.any((strength < 0) | (strength > 1)) or not np.isclose(tw @ strength[target], 1)):
        raise ValueError("One weight per child vertex in [0,1], full attachment at the root")
    axis = spec.get("axis", "xy")
    if axis not in ("x", "y", "xy"):
        raise ValueError("axis must be x, y or xy")
    mask = np.array(["x" in axis, "y" in axis])
    results = []
    margin = float(spec.get("min_area_ratio", .05))
    if not 0 < margin <= 1 or not spec["poses"]:
        raise ValueError("Require poses and min_area_ratio in (0,1]")
    prev_p, prev_c = parent, child
    for row in spec["poses"]:
        p, c = [points(row[key], 2, key) for key in ("parent", "child")]
        if p.shape != parent.shape or c.shape != child.shape:
            raise ValueError("Poses must retain the original vertex order and count")
        correction = ((sw @ (p-parent)[source]) - (tw @ (c-child)[target])) * mask
        moved = c + strength[:, None]*correction
        # Reject interval folds even if both endpoint windings happen to be positive.
        low = min(float(area_bounds(a, b-a, f)(1.).min())
                  for a,b,f in [(prev_p,p,pi), (prev_c,moved,ci), (parent,p,pi), (child,moved,ci)])
        results.append(dict(key=row["key"], vertices=moved.tolist(), correction=correction.tolist(),
                            min_ratio=low, passed=low >= margin))
        if low <= 0:
            break
        prev_p, prev_c = p, moved
    return dict(passed=all(r["passed"] for r in results), axis=axis,
                parent_triangle=source.tolist(), barycentric=sw.tolist(), poses=results)
