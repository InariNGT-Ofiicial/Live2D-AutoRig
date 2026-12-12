"""Head motion for a planar check or a depth-based turn without a reference grid."""

from itertools import product


def select_mode(config, flow, mode=None):
    if mode == "spherical-xy" or config.get("enable_spherical_xy"):
        if mode not in (None, "spherical-xy") or flow or any(
            config.get(k) for k in ("enable_cylindrical_x", "enable_spherical_y", "enable_9axis_parallax", "planar_lock_xy")
        ):
            raise ValueError("Unified XY needs one head driver, without flow or another turn mode")
        return "spherical-xy"
    if config.get("enable_cylindrical_x") or mode == "cylindrical-x":
        if mode not in (None, "cylindrical-x") or config.get("enable_9axis_parallax"):
            raise ValueError("Cylindrical X conflicts with another head mode")
        mode = "cylindrical-x"
    elif config.get("planar_lock_xy"):
        if mode == "parallax" or config.get("enable_9axis_parallax"):
            raise ValueError("planar_lock_xy conflicts with parallax")
        mode = "planar"
    if mode and flow:
        raise ValueError("Use --head-mode or --flow separately")
    if mode:
        return mode
    if flow:
        return "flow"
    return "parallax" if config.get("enable_9axis_parallax") else "native"


def neutral_keys(target, axes, lock_xy, gravity=True):
    """Keep independent blink, gaze and expression keys when replacing native turns."""
    neutral = {"ParamAngleX", "ParamAngleY"} if lock_xy else set(axes)
    if gravity and target == "warp:DeformHairBackFollow":
        neutral.add("ParamAngleZ")
    changes = []
    for values in product(*axes.values()):
        key = dict(zip(axes, values))
        src = {axis: 0.0 if axis in neutral else val for axis, val in key.items()}
        if key != src:
            changes.append({"op": "copy", "target": target, "key": key, "channels": ["geometry"], "from": src})
    return changes


class Parallax:
    """Compute screen-space displacements from the actual face bounds."""

    def __init__(self, box, config):
        if not box:
            raise ValueError("Parallax needs a face layer to measure the head")
        l, t, r, b = box
        self.w, self.h = r - l, b - t
        self.cx, self.cy = (l + r) / 2, (t + b) / 2
        self.cfg = config
        self.x = self.w * config.get("base_amp_x_ratio", 0.125)
        self.y = self.h * config.get("base_amp_y_ratio", 0.075)
        self.extra = config.get("side60_mult", 0.32)
        self.chin_x = config.get("face_chinlock_x", [1, 1, 0.96, 0.88, 0.72])
        self.chin_y = config.get("face_chinlock_y", [1, 0.95, 0.84, 0.66, 0.42])
        if len(self.chin_x) != 5 or len(self.chin_y) != 5:
            raise ValueError("Face chin weights must cover all five control rows")

    def jaw(self, bounds, nx, ny):
        """Translate a 5x5 lattice, tapering motion towards the chin."""
        cfg = self.cfg
        dx = nx * self.x * cfg.get("face_depth_x", 0.50)
        dy = -ny * self.y * cfg.get("face_depth_y", 0.36)
        compress = abs(nx) * self.w * cfg.get("face_foreshort_x", 0.07)
        follow = nx * self.w * cfg.get("face_chin_follow", 0.03)
        ops = []
        for row, col in product(range(5), repeat=2):
            u = (col - 2) / 4
            x = dx * self.chin_x[row] - u * compress
            y = dy * self.chin_y[row]
            if row == 4:
                x += follow * (1 - 2 * abs(u))
                y += 0.018 * self.h * max(0, -ny)
            if row == 0:
                y += 0.020 * self.h * max(0, ny)
            if row >= 3 and col in (0, 4):
                x -= 2 * u * 0.014 * self.w * max(0, -ny)
            ops.append(dict(type="translate", selection={"indices": [row * 5 + col]},
                            delta=[round(x / bounds["w"], 6), round(y / bounds["h"], 6)]))
        return ops

    def feature(self, name, extra=False):
        # Brows share the eye transform. Compression acts on the receding half only.
        cfg = self.cfg
        dx, dy, far, near, pitch = {
            "eyes": (0.76, 0.76, cfg.get("eyes_far_compress", 0.13),
                     -cfg.get("eyes_near_expand", 0.01), cfg.get("eyes_pitch_compress", 0.045)),
            "mouth": (0.80, 0.72, 0.07, 0.02, 0),
            "nose": (0.94, 0.90, 0, 0, 0),
            "front_hair": (0.82, 0.82, 0.06, 0.01, 0),
            "face": (0.50, 0.36, 0.05, 0, 0),
        }[name]
        dx = self.x * cfg.get(name + "_depth_x", dx)
        dy = self.y * cfg.get(name + "_depth_y", dy)
        if extra:
            dx *= self.extra
            # The first warp already handles foreshortening. Scaling a second time
            # in a nested frame can pull both eyes to one side of the face.
            near = far = 0

        def pose(nx, ny):
            left, right = (far, near) if nx < 0 else (near, far)
            sy = 1 - pitch * abs(ny)
            return nx * dx, -ny * dy, 1 - left * abs(nx), 1 - right * abs(nx), sy, sy, 0

        return pose

    def strand(self, name, box):
        """Keep rotations and tail physics intact by translating the parent without scaling."""
        l, t, r, b = box
        side = -1 if (l + r) / 2 < self.cx else 1
        kind = name.removesuffix("_l").removesuffix("_r")
        if kind in ("bow", "ribbon"):
            kind = "ornament"
        elif name in ("ears-l", "ears-r"):
            if (t + b) / 2 >= self.cy - (b - t) / 4:
                return None
            kind = "top_ear"
        elif name == "back hair":
            kind = "back_hair"
        depths = {
            "bang": (0.82, 0.70, 0.83),
            "bang_c": (0.84, 0.84, 0.83),
            "side_hair": (0.72, 0.42, 0.48),
            "ornament": (0.76, 0.22, 0.40),
            "top_ear": (-0.28, -0.44, -0.44),
            "back_hair": (-0.50, -0.50, -0.46),
            "back_strand": (-0.42, -0.42, -0.40),
            "twintail": (-0.34, -0.34, -0.34),
        }
        if kind not in depths:
            return None
        near, far, vertical = depths[kind]
        if near == far:
            near = far = self.cfg.get(kind + "_depth_x", near)
        else:
            near = self.cfg.get(kind + "_near_depth_x", near)
            far = self.cfg.get(kind + "_far_depth_x", far)
        vertical = self.cfg.get(("bang" if kind == "bang_c" else kind) + "_depth_y", vertical)

        def pose(nx, ny):
            receding = side * nx > 0
            dx = nx * self.x * (far if receding else near)
            dy = -ny * self.y * vertical * (0.65 if kind == "ornament" and receding else 1)
            return dx, dy, 1, 1, 1, 1, 0

        return pose
