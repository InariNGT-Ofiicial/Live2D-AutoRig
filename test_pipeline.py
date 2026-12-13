"""Offline regression tests. No editor, graphics card or artwork required."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image
from psd_tools import PSDImage
from psd_tools.api.layers import PixelLayer

from qa import run_qa_gate
from autorig import bind_brow_form, brow_tracking, run_pipeline
from head_motion import Parallax, neutral_keys, select_mode
from cylindrical_x_rig import cyl_proj_dx


class HeadMotionTests(unittest.TestCase):
    def test_modes_keep_existing_inputs_and_reject_conflicting_drivers(self):
        self.assertEqual(select_mode({}, None), "native")
        self.assertEqual(select_mode({"enable_9axis_parallax": True}, "grid.json"), "flow")
        self.assertEqual(select_mode({"planar_lock_xy": True}, None), "planar")
        for mode in ("parallax", "planar", "cylindrical-x"):
            with self.assertRaises(ValueError):
                select_mode({}, "grid.json", mode)
        with self.assertRaisesRegex(ValueError, "face"):
            Parallax(None, {})

    def test_cylinder_preserves_padded_edges_and_swaps_near_and_far(self):
        points = np.linspace(-220, 220, 441)
        def turn(sign):
            return points + [cyl_proj_dx(x, 0, 165, sign * 0.244, sign * 13.5) for x in points]
        left, rest, right = map(turn, (-1, 0, 1))
        np.testing.assert_allclose(rest, points, atol=1e-8)
        np.testing.assert_allclose(left, -right[::-1], atol=1e-8)
        self.assertTrue((np.diff(right) > 0).all())
        self.assertAlmostEqual(right[160] - right[110], 50 * 1.022)
        self.assertLess(right[330] - right[280], 50)

    def test_neutralizing_turn_leaves_gaze_and_blink_independent(self):
        axes = {"ParamAngleX": [-30, 0, 30], "ParamEyeLOpen": [0, 1], "ParamEyeBallX": [-1, 0, 1]}
        edits = neutral_keys("warp:DeformEyeShapeL", axes, True)
        self.assertEqual(len(edits), 12)
        for edit in edits:
            self.assertEqual(edit["from"], dict(edit["key"], ParamAngleX=0))

    def test_depth_scales_with_face_and_jaw_stays_ordered(self):
        depth = Parallax([200, 100, 600, 600], {})
        larger = Parallax([500, 200, 1300, 1200], {})
        nose = depth.feature("nose")
        self.assertGreater(nose(1, 0)[0], depth.feature("eyes")(1, 0)[0])
        self.assertLess(depth.strand("back hair", [0, 0, 900, 800])(1, 0)[0], 0)
        self.assertAlmostEqual(larger.feature("nose")(1, 0)[0], 2 * nose(1, 0)[0])
        rest = np.stack(np.meshgrid(np.linspace(0, 1, 5), np.linspace(0, 1, 5)), axis=-1)
        for x in (-1, 0, 1):
            for y in (-1, 0, 1):
                ops = depth.jaw({"w": 472, "h": 572}, x, y)
                grid = rest + np.array([op["delta"] for op in ops]).reshape(5, 5, 2)
                self.assertTrue((np.diff(grid[:, :, 0], axis=1) > 0).all())
                self.assertTrue((np.diff(grid[:, :, 1], axis=0) > 0).all())
                if x == y == 0:
                    np.testing.assert_array_equal(grid, rest)


class BrowTests(unittest.TestCase):
    def test_tracking_uses_height_only_for_present_brows(self):
        def mapping(*layers):
            return {inp: out for inp, out, *_ in brow_tracking(layers)}
        self.assertEqual(mapping("face"), {})
        self.assertEqual(mapping("eyebrow-l"), {"BrowLeftY": "ParamBrowLY"})
        self.assertEqual(mapping("eyebrow-r"), {"BrowRightY": "ParamBrowRY"})

    def test_tilt_mirrors_corners_and_leaves_the_center_fixed(self):
        for side in ("L", "R"):
            param = f"ParamBrow{side}Form"
            with self.subTest(side=side), patch("autorig.perform") as edit, \
                    patch("autorig.get_mesh_bounds", return_value=(0.15, 0.15, 0.85, 0.85)):
                bind_brow_form(None, "Brow", side, param, 0.12)
                calls = {call.args[1]: call.kwargs for call in edit.call_args_list}
                self.assertTrue(calls["rig_create_warp"]["fit_local"])
                grid = calls["warp_set_topology"]
                poses = {}
                for change in calls["rig_deform"]["changes"]:
                    self.assertEqual(change["target"], f"warp:WarpVBBrow{side}")
                    dy = np.zeros((grid["rows"] + 1, grid["columns"] + 1))
                    for op in change["operations"]:
                        dy.flat[op["selection"]["indices"]] = op["delta"][1]
                    poses[change["key"][param]] = dy if side == "L" else dy[:, ::-1]
                np.testing.assert_allclose(poses[-1], [[-0.12, 0, 0.084]] * 3)
                np.testing.assert_allclose(poses[1], [[0.132, 0, -0.072]] * 3)

    def test_rejects_brow_outside_parent_before_writing_keys(self):
        with patch("autorig.perform") as edit, patch("autorig.get_mesh_bounds", return_value=(-3, -6, -2, -5)):
            with self.assertRaisesRegex(ValueError, "WarpVBBrowL"):
                bind_brow_form(None, "Brow", "L", "ParamBrowLForm", 0.12)
            self.assertNotIn("keyform_apply", [call.args[1] for call in edit.call_args_list])


class PipelineTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def make_psd(self):
        path = self.root / "layers.psd"
        psd = PSDImage.new("RGBA", (100, 100))
        parts = {}
        for i in range(10):
            name = f"part_{i}"
            tile = Image.new("RGBA", (10, 100), (10, 20, 30, 255))
            psd.append(PixelLayer.frompil(tile, psd, name, left=10 * i, top=0))
            parts[name] = {"tag": name, "xyxy": [10 * i, 0, 10 * i + 10, 100]}
        psd.save(path)
        path.with_suffix(".psd.json").write_text(
            json.dumps({"parts": parts, "frame_size": [100, 100]}), encoding="utf-8"
        )
        return path

    def test_correct_reference_and_broken_sidecar(self):
        psd = self.make_psd()
        ref = self.root / "neutral.png"
        Image.new("RGB", (100, 100), (10, 20, 30)).save(ref)
        report = run_qa_gate(psd, self.root / "qa", ref)
        self.assertTrue(report["gate_passed"])
        self.assertEqual(report["diff_metrics"]["global_mae"], 0)
        Image.new("RGB", (100, 100), "white").save(ref)
        self.assertFalse(run_qa_gate(psd, self.root / "qa", ref)["gate_passed"])
        sidecar = psd.with_suffix(".psd.json")
        data = json.loads(sidecar.read_text(encoding="utf-8"))
        del data["parts"]["part_3"]
        sidecar.write_text(json.dumps(data), encoding="utf-8")
        report = run_qa_gate(psd, self.root / "qa")
        self.assertFalse(report["gate_passed"])
        self.assertEqual(report["missing_part_metadata"], ["part_3"])

    def test_no_motion_for_repeated_reference(self):
        noise = np.random.default_rng(17).integers(0, 256, (160, 160), dtype=np.uint8)
        grid = self.root / "grid.png"
        Image.fromarray(np.tile(noise, (3, 3))).save(grid)
        subprocess.run(
            [
                sys.executable,
                str(Path(__file__).with_name("fit_grid.py")),
                "--grid",
                str(grid),
                "--size",
                "160",
                "--out",
                str(self.root),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
        )
        data = json.loads((self.root / "flow.json").read_text(encoding="utf-8"))
        self.assertEqual(len(data["fields"]), 9)
        for entry in data["fields"].values():
            self.assertTrue(entry["lattice"]["safe"])
            self.assertLess(np.abs(entry["displacement_px"]).max(), 0.05)

    def test_existing_export_is_preserved(self):
        psd = self.make_psd()
        folder = self.root / "runtime_4k"
        folder.mkdir()
        marker = folder / "existing.moc3"
        marker.write_bytes(b"existing model")
        with self.assertRaises(FileExistsError):
            run_pipeline(psd, self.root, Path(__file__).with_name("rig.json"))
        self.assertEqual(marker.read_bytes(), b"existing model")


if __name__ == "__main__":
    unittest.main()
