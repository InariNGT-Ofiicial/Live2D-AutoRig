"""Geometry of a two-segment strand in its current parent frame."""

from math import hypot


def vertical_tail_operations(rows, cols, bend, sign):
    """Preserve the authored vertical falloff of legacy semantic strands."""
    weights = [0, .05, .18, .40, .68, .88, 1] if rows == 6 else [0, .14, .42, .76, 1]
    stride = cols + 1
    return [dict(type="translate", delta=[sign * bend * weight, 0.0],
                 selection={"indices": list(range(row * stride, (row + 1) * stride))})
            for row, weight in enumerate(weights) if weight]


def infer_tip(pivot, width, height):
    """Choose the farther end of the long dimension if no tip was annotated."""
    u, v = pivot
    if width > height:
        return [float(u <= 0.5), v]
    return [u, float(v <= 0.5)]


def tail_operations(size, pad, pivot, tip, rows, cols, bend, sign):
    """Project grid points onto the root-tip axis. Bend across it in pixel space."""
    w, h = size
    dx, dy = (tip[0] - pivot[0]) * w, (tip[1] - pivot[1]) * h
    length = hypot(dx, dy)
    if length == 0 or min(w, h) <= 0:
        raise ValueError("A strand needs a nonempty mesh and distinct root and tip")
    nx, ny = dy / length, -dx / length
    gw, gh = w + 2 * pad, h + 2 * pad
    amplitude = sign * bend * min(w, h)
    ops = []
    for row in range(rows + 1):
        for col in range(cols + 1):
            x = col / cols * gw - pad - pivot[0] * w
            y = row / rows * gh - pad - pivot[1] * h
            t = min(1.0, max(0.0, (x * dx + y * dy) / length**2))
            if t:
                weight = t * t * (3 - 2 * t)
                ops.append(dict(type="translate", delta=[amplitude * weight * nx / gw,
                                                         amplitude * weight * ny / gh],
                                selection={"indices": [row * (cols + 1) + col]}))
    return ops
