"""Synthetic regression cases for the opt-in geometry tools."""

import json
from pathlib import Path
import tempfile
import unittest

import numpy as np
from PIL import Image

from rig_lab import coverage, fit, review, strand


EXAMPLES = Path(__file__).parent / "examples" / "research"


def example(name):
    return json.loads((EXAMPLES / f"{name}.json").read_text(encoding="utf-8"))


class LocalGeometry(unittest.TestCase):
    def test_rest_and_same_yaw_cancel(self):
        cfg = example("pitch")
        for row in cfg["samples"]:
            row[3] = row[2]
            row[5] = row[4]
        np.testing.assert_array_equal(fit.pitch(cfg)["dy"], np.zeros((3, 4)))
        cfg["cells"] = [1, 1]
        for row in cfg["samples"]:
            row[5] += 5
            row[3] += 2
        np.testing.assert_allclose(fit.pitch(cfg)["dy"], 3., atol=1e-10)

    def test_mirrored_contact_uses_rotated_outline(self):
        cfg = example("contact")
        track = cfg["tracks"]["support"]
        track["mirror"] = True
        frames = fit.contact(cfg)["tracks"]["support"]["frames"]
        self.assertEqual(len(frames), 76)
        self.assertEqual(frames[0]["clearance"], 80)
        for f in frames:
            x, y = np.array(track["outlines"][str(int(f["tilt"]))]).T
            roll = np.radians(f["roll"])
            bottom = f["scale"] * (y * np.cos(roll) - x * np.sin(roll)).max() + f["offset"][1]
            self.assertLessEqual(bottom, cfg["floor"] + 1e-8)
            if .35 <= f["t"] <= .9:
                self.assertAlmostEqual(bottom, cfg["floor"])
        track["keys"][1][0] = 0
        with self.assertRaises(ValueError):
            fit.contact(cfg)

    def test_area_can_collapse_between_two_positive_keys(self):
        for indices in [[0, 1, 2], [2, 1, 0]]:
            xy = np.array([[0., 0.], [1., 0.], [0., 1.]])
            # A 180 degree endpoint has positive area, but halfway all points coincide.
            _, scale, ratio = strand.limit_bend(xy, -2 * xy, np.array([indices]), .25)
            self.assertAlmostEqual(scale, .25)
            self.assertGreaterEqual(ratio, .25)

    def test_batched_editor_offsets_are_relative_to_each_changed_box(self):
        spec = example("bend")
        xy = np.array([[x, y] for x in np.linspace(0, 1, 25) for y in (0., 1.)])
        faces = [[i, i + 1, i + 2] for i in range(len(xy) - 2)]
        result = strand.bend(dict(vertices=xy, triangles=faces), spec)
        operations = strand.edits("mesh:fixture", spec, result, xy)
        positions = {-1: xy.copy(), 1: xy.copy()}
        for op in operations:
            if op["operation"] != "rig_deform":
                continue
            for change in op["request"]["changes"]:
                current = positions[change["key"][spec["parameter"]]]
                span = np.ptp(current, axis=0)
                for move in change["operations"]:
                    current[move["selection"]["indices"]] += move["delta"] * span
        for sign, key in [(-1, "negative"), (1, "positive")]:
            np.testing.assert_allclose(positions[sign], xy + result[key]["delta"], atol=1e-12)
            np.testing.assert_array_equal(positions[sign][-2:], xy[-2:])
        self.assertTrue(operations[-1]["request"]["inputs"][0]["reflect"])
        self.assertFalse(operations[-1]["request"]["inputs"][1]["reflect"])

    def test_uv_coordinates_alpha_threshold_and_missing_pixels(self):
        cfg = example("coverage")
        spec = cfg["layers"]["patch"]
        spec["triangles"][0].reverse()
        self.assertTrue(coverage.audit(cfg, EXAMPLES)["passed"])
        spec["triangles"].pop()
        bad = coverage.audit(cfg, EXAMPLES)
        self.assertFalse(bad["passed"])
        self.assertGreater(bad["layers"]["patch"]["regions"]["edge"]["uncovered"], 0)
        spec["regions"] = {"transparent": [0, 0, 1, 1]}
        with self.assertRaisesRegex(ValueError, "No reference"):
            coverage.audit(cfg, EXAMPLES)
        spec["regions"] = {"opaque": [1, 0, 2, 1]}
        cfg["alpha_gt"] = 180
        with self.assertRaisesRegex(ValueError, "No reference"):
            coverage.audit(cfg, EXAMPLES)

    def test_external_alpha_and_controls(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = example("coverage")
            spec = cfg["layers"]["patch"]
            tile = Image.new("RGBA", (8, 9))
            tile.putalpha(Image.new("L", tile.size))
            tile.paste((0, 0, 0, 255), (2, 3, 6, 6))
            tile.save(root / "patch.png")
            spec.update(alpha="patch.png", trim_transparent=True)
            self.assertTrue(coverage.audit(cfg, root)["passed"])
            review_cfg = example("review")
            a, b = root / "a", root / "b"
            a.write_bytes(b"A")
            b.write_bytes(b"B")
            review_cfg["pairs"] = {"subject": {"files": ["a", "b"], "expect": "changed"},
                                   "camera": {"files": ["a", "b"], "expect": "fixed"}}
            report = review.compare(review_cfg, root)
            self.assertEqual(report["mismatches"], ["camera"])
            self.assertIsNone(report["decision"])
