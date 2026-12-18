"""Synthetic regression cases for the opt-in geometry tools."""

import json
from pathlib import Path
import tempfile
import unittest

import numpy as np
from PIL import Image

from rig_lab import coverage, fit, review, sampling, strand, transfer


EXAMPLES = Path(__file__).parent / "examples" / "research"


def example(name):
    return json.loads((EXAMPLES / f"{name}.json").read_text(encoding="utf-8"))


class LocalGeometry(unittest.TestCase):
    def test_feature_shortfall_inside_sufficient_crop(self):
        result = sampling.sampling(example("sampling"), EXAMPLES)
        small, large = result["canvases"]
        self.assertEqual(small["needs_enlargement"], [])
        self.assertEqual(large["needs_enlargement"], ["coat"])
        eye = large["layers"]["eye"]
        self.assertEqual(eye["available"], [720, 480])
        self.assertEqual(eye["ratio"], 1.5)
        self.assertEqual(eye["features"]["highlight"]["ratio"], .75)
        self.assertIsNone(eye["features"]["lash"]["upscaled"])

    def test_raw_unpadding_and_shared_boundary(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pixels = np.arange(8 * 8 * 4, dtype=np.uint8).reshape(8, 8, 4)
            raw = Image.fromarray(pixels)
            raw.save(root / "raw.png")
            jobs = [dict(name=str(i), rect=[i, 0, i + 2, 4], size=[4, 4],
                         offset=[1, 0], output="raw.png") for i in (0, 2)]
            (root / "requests.json").write_text(json.dumps(jobs), encoding="utf-8")
            cfg = dict(source_size=[4, 4], long_edges=[7, 8], jobs="requests.json", parts=".")
            small, large = sampling.sampling(cfg, root, root / "out")["canvases"]
            left, right = small["layers"].values()
            self.assertEqual(left["rect"][2], right["rect"][0])
            self.assertEqual(left["target"][0] + right["target"][0], 7)
            with Image.open(root / "out" / large["layers"]["0"]["tile"]) as tile:
                np.testing.assert_array_equal(tile, pixels[:, 2:6])
            jobs[0]["offset"][0] = 3
            with self.assertRaisesRegex(ValueError, "offset"):
                sampling.sampling({**cfg, "jobs": jobs}, root)

    def test_resizing_excludes_color_and_transparency_in_padding(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            job = dict(name="patch", rect=[0, 0, 4, 4], offset=[2, 2], size=[8, 8], output="raw.png")
            cfg = dict(source_size=[4, 4], long_edges=[8, 2], jobs=[job], parts=".")
            raw = Image.new("RGBA", (8, 8))
            raw.paste((0, 0, 255, 255), (0, 2, 2, 6))
            raw.save(root / "raw.png")
            with self.assertRaisesRegex(ValueError, "empty tile"):
                sampling.sampling(cfg, root, root / "empty")

            red = (255, 0, 0, 255)
            raw.paste(red, (2, 2, 6, 6))
            raw.save(root / "raw.png")
            for canvas in sampling.sampling(cfg, root, root / "out")["canvases"]:
                with Image.open(root / "out" / canvas["layers"]["patch"]["tile"]) as tile:
                    self.assertEqual(tile.getcolors(), [(tile.width * tile.height, red)])

    def test_transfer_reversed_yaw_and_intermediate_pitch(self):
        cfg = example("transfer")
        report = transfer.transfer(cfg, EXAMPLES)
        self.assertEqual(len(report["poses"]), 15)
        for row in report["poses"]:
            expected = -row["pitch"] * (1 + row["yaw"] / 10)
            np.testing.assert_allclose(row["dy"], expected, atol=1e-11)
            if row["pitch"] == 0:
                np.testing.assert_array_equal(row["dy"], np.zeros((2, 2)))

    def test_joint_transfer_uses_frontal_origin_and_preserves_mixed_motion(self):
        cfg = example("transfer-xy")
        report = transfer.transfer(cfg, EXAMPLES)
        poses = {(p["yaw"], p["pitch"]): p for p in report["poses"]}
        self.assertEqual(len(poses), 9)
        for key in ("dx", "dy"):
            np.testing.assert_array_equal(poses[0, 0][key], np.zeros((2, 2)))
        self.assertGreater(np.min(poses[20, 0]["dx"]), 2)
        self.assertLess(poses[20, 0]["dy"][0][0], 0)
        check = report["validation"]
        self.assertEqual(check["held_out"], 16)
        self.assertAlmostEqual(check["coupled"]["shape_rms"], .167798, places=5)
        self.assertGreater(check["independent"]["shape_rms"], 1)
        self.assertGreater(check["pitch_only"]["shape_rms"], 1)

        # Perturb only a held-out reference pose. Controls must not learn from it.
        cfg["reference"]["poses"][1][1][0][0][0] += 40
        changed = transfer.transfer(cfg, EXAMPLES)
        self.assertEqual(report["poses"], changed["poses"])
        self.assertGreater(changed["validation"]["coupled"]["shape_rms"], 1)

    def test_xy_offsets_cancel_and_validation_requires_sampled_angles(self):
        cfg = example("transfer")
        cfg["mode"] = "xy"
        cfg["fit"] = {"yaw": [-10, 0, 10], "pitch": [-10, 0, 10]}
        with self.assertRaisesRegex(ValueError, "reference keys"):
            transfer.transfer(cfg, EXAMPLES)
        del cfg["fit"]
        # A static registration offset must not turn into a motion correction.
        ref = cfg["reference"]
        ref["poses"] = np.asarray(ref["poses"]) + [12, -6]
        result = transfer.transfer(cfg, EXAMPLES)
        self.assertNotIn("validation", result)
        for p in result["poses"]:
            np.testing.assert_allclose(p["dx"], 0, atol=1e-10)
            expected = p["yaw"] / 2 - p["pitch"] * (1 + p["yaw"] / 10)
            np.testing.assert_allclose(p["dy"], expected, atol=1e-10)

    def test_registered_grid_and_npz(self):
        cfg = example("transfer")
        ref, base = cfg["reference"], cfg["base"]
        with tempfile.TemporaryDirectory() as tmp:
            np.savez(Path(tmp) / "data.npz", grid=ref["rest"], keys=ref["poses"], mesh=base["poses"])
            ref.update(file="data.npz", rest="grid", poses="keys")
            base.update(file="data.npz", poses="mesh")
            self.assertEqual(transfer.transfer(cfg, tmp), transfer.transfer(example("transfer"), EXAMPLES))
            base["pitch"][-1] = 25
            with self.assertRaises(ValueError):
                transfer.transfer(cfg, tmp)
            base["pitch"][2] = 1
            with self.assertRaisesRegex(ValueError, "zero"):
                transfer.transfer(cfg, tmp)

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
