"""Offline regression checks for rigging, physics and the exported replay."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import wave

import numpy as np

import compare_stress
import detail_layers as layers
import hair_gravity as gravity
import hair_physics as hair
from head_motion import select_mode
from spherical_xy_rig import apply_xy_warp, merge_settings
import stress
import stress_motion as motion


class JointProjection(unittest.TestCase):
    def test_exclusive_mode_and_partial_overrides(self):
        self.assertEqual(select_mode({}, None), "native")
        self.assertEqual(select_mode({}, None, "spherical-xy"), "spherical-xy")
        for cfg, flow in [
            ({}, "flow.json"),
            ({"planar_lock_xy": True}, None),
            ({"enable_9axis_parallax": True}, None),
            ({"enable_cylindrical_x": True}, None),
        ]:
            with self.assertRaises(ValueError):
                select_mode(cfg, flow, "spherical-xy")
        defaults = {"cap": {"near": 1, "far": 2}}
        changed = merge_settings(defaults, {"cap": {"near": 0}})
        self.assertEqual(changed["cap"], {"near": 0, "far": 2})
        self.assertEqual(defaults["cap"]["near"], 1)

    def test_xy_has_rest_and_eight_offsets_and_rejects_fold(self):
        calls = []

        def invoke(rpc, method, **kwargs):
            calls.append((method, kwargs))
            return {"data": {"geometry_diagnostics": {"safe": rpc}}}

        def build(safe):
            apply_xy_warp(
                safe,
                invoke,
                "face",
                dict(x=5, y=10, w=320, h=160),
                2,
                2,
                lambda x, y, u, v, nx, ny: (nx * 32, ny * 16),
                meshes=["face"],
            )

        build(True)
        seeds = [d["changes"] for method, d in calls if method == "keyform_apply"][0]
        changed = [d["changes"][0] for method, d in calls if method == "rig_deform"]
        self.assertEqual(len(seeds), 9)
        self.assertEqual(len(changed), 8)
        self.assertTrue(all(any(f["key"].values()) for f in changed))
        self.assertEqual(changed[-1]["operations"][0]["delta"], [0.1, 0.1])
        with self.assertRaisesRegex(ValueError, "Unsafe XY"):
            build(False)


class Hair(unittest.TestCase):
    def test_mirrored_gravity_roots_and_subset_encoding(self):
        uv = np.column_stack([np.linspace(0, 1, 100), np.linspace(0, 1, 100)])
        x, y = gravity.displacement("side_hair_l", uv, 3, 1, 26)
        xx, yy = gravity.displacement("side_hair_r", uv, 3, -1, -26)
        np.testing.assert_allclose(x, -xx)
        np.testing.assert_allclose(y, yy)
        self.assertEqual((x[0], y[0]), (0, 0))
        self.assertGreater(x[-1], 0)
        for i, values in enumerate((x, y)):
            ops = gravity.translations(values, i)
            self.assertLessEqual(len(ops), 16)
            decoded = np.zeros_like(values)
            for op in ops:
                decoded[op["selection"]["indices"]] += op["delta"][i]
            np.testing.assert_allclose(decoded, values, atol=np.ptp(values) / 32767)

    def test_tuning_is_local_and_repeatable(self):
        def chain(pid):
            return {
                "Input": [],
                "Output": [
                    dict(Type="Angle", Destination={"Id": pid + s}, Reflect=False, Weight=100)
                    for s in ("", "Tail")
                ],
                "Vertices": [{"Radius": 0}],
            }

        source = {
            "Meta": {"Fps": 60},
            "PhysicsSettings": [chain("ParamEarL"), chain("ParamSideHairL"), chain("ParamSideHairR")],
        }
        tuned, changed = hair.tune(source)
        self.assertEqual(len(changed), 2)
        self.assertEqual(source["PhysicsSettings"][1]["Input"], [])
        self.assertEqual(tuned["PhysicsSettings"][0], source["PhysicsSettings"][0])
        left, right = tuned["PhysicsSettings"][1:]
        self.assertEqual([i["VertexIndex"] for i in left["Output"]], [1, 2])
        self.assertNotEqual(left["Input"][-1]["Reflect"], right["Input"][-1]["Reflect"])
        self.assertEqual(tuned["Meta"]["VertexCount"], 7)
        self.assertEqual(hair.tune(tuned)[0], tuned)
        with self.assertRaises(ValueError):
            hair.tune(source, {"ParamMissing": "side_l"})
        source["Meta"]["Fps"] = 30
        with self.assertRaises(ValueError):
            hair.tune(source)

    def test_runtime_update_preserves_ancillary_files_and_source(self):
        with TemporaryDirectory() as temp:
            base = Path(temp)
            model = base / "original" / "a.model3.json"
            model.parent.mkdir()
            model.write_text(json.dumps({"FileReferences": {"Physics": "a.physics3.json", "Moc": "a.moc3"}}))
            (model.parent / "a.moc3").write_bytes(b"mock")
            dest = model.with_name("a.physics3.json")
            dest.write_text(
                json.dumps(
                    {
                        "Meta": {"Fps": 60},
                        "PhysicsSettings": [
                            dict(
                                Output=[
                                    dict(
                                        Type="Angle",
                                        Destination={"Id": "ParamHairFront"},
                                        Reflect=False,
                                        Weight=100,
                                    )
                                ],
                                Input=[],
                                Vertices=[{}],
                            )
                        ],
                    }
                )
            )
            aux = model.with_name("a.vtube.json")
            aux.write_text(json.dumps({"ModelID": "old", "Hotkeys": [1]}))
            original = dest.read_bytes()
            hair.run(model, base / "variant")
            variant = base / "variant" / "runtime"
            self.assertEqual(dest.read_bytes(), original)
            self.assertNotEqual((variant / dest.name).read_bytes(), original)
            self.assertEqual(hair.read(variant / aux.name)["Hotkeys"], [1])
            self.assertNotEqual(hair.read(variant / aux.name)["ModelID"], "old")
            with self.assertRaises(ValueError):
                hair.run(model, model.parent / "new")


class PreparedLayers(unittest.TestCase):
    def test_blink_interpolation_preserves_gaze_keys(self):
        _, axes, alpha = next(layers.targets({"iris_cover": {"L": "veil"}}))
        eye = "ParamEyeLOpen"
        seeds, sets = layers.channel_plan("veil", {eye: [0, 0.09, 1], "gaze": [-1, 1]}, axes, alpha)
        self.assertEqual(len(seeds), 16)
        values = [s["channels"]["opacity"] for s in sets if s["key"][eye] == 0.09]
        np.testing.assert_allclose(values, [0.3, 0.3])
        self.assertTrue(all(set(s["channels"]) == {"opacity"} for s in sets))

    def test_separate_teeth_and_light_masks(self):
        _, axes, alpha = next(layers.targets({"teeth": "tooth"}))
        _, sets = layers.channel_plan("tooth", {}, axes, alpha)
        self.assertEqual(
            [s["key"] for s in sets if s["channels"]["opacity"]], [{layers.OPEN: 1, layers.FORM: 0.45}]
        )
        lights = list(layers.targets({"highlights": [{"layers": ["l", "c", "r"], "drivers": {"x": [10, 1]}}]}))
        for v in (-30, -5, 0, 4, 11):
            self.assertAlmostEqual(sum(f({"x": v}) for _, _, f in lights), 0.985)


class Stress(unittest.TestCase):
    def test_motion_counts_and_limits(self):
        rows = motion.sequence()
        self.assertEqual(len(rows), 1681)
        self.assertEqual(max(f["ParamAngleX"] for f in rows[420:1080]), 45)
        self.assertFalse(any(f["ParamMouthOpenY"] for f in rows[:1080]))
        limited, info = motion.fit(rows, {"ParamAngleX": [-30, 30], "ParamAngleY": [-30, 30]}, ["ParamAngleY"])
        self.assertIn("ParamAngleY", info["omitted"])
        self.assertEqual(max(r["ParamAngleX"] for r in limited), 30)
        m = motion.motion(limited)
        self.assertEqual(m["Meta"]["Duration"], 28)
        self.assertEqual(m["Meta"]["TotalPointCount"], 1681)
        self.assertEqual(m["Curves"][0]["Segments"][-2], 28)

    def test_silence_short_clips_and_invalid_cues(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "silence.wav"
            with wave.open(str(path), "wb") as f:
                f.setparams((1, 2, 16000, 0, "NONE", "NONE"))
                f.writeframes(bytes(32000))
            self.assertFalse(any(r["ParamMouthOpenY"] for r in motion.speech(path)))
        with self.assertRaises(ValueError):
            motion.speech(cues=[[0, 1, "A"], [0.9, 2, "E"]])
        frames = motion.sequence([dict(ParamMouthOpenY=1, ParamMouthForm=0.45, ParamMouthX=0.1)])
        self.assertEqual(frames[1080]["ParamMouthOpenY"], 1)
        self.assertEqual(frames[-1]["ParamMouthOpenY"], 0)
        with self.assertRaises(ValueError):
            motion.sequence([{}])

    def test_comparison_requires_identical_motion(self):
        clean = dict(bad=[], flips=[], limits=[], dx=[], gaps=[])
        with TemporaryDirectory() as temp:
            before, after = (Path(temp) / s for s in ("before", "after"))
            for folder in (before, after):
                folder.mkdir()
                rows = [clean] * 1680
                rows[490 if folder == before else 520] = dict(clean, limits=["lock"])
                stress.write(folder / "samples.json", dict(frames=rows))
                stress.write(
                    folder / "report.json",
                    dict(
                        stages=stress.summarize(rows, [], []),
                        fps=60,
                        schedule=motion.STAGES,
                        canvas=[800, 800],
                        mapping={},
                        tracked_hair=[],
                    ),
                )
                stress.write(folder / "stress.motion3.json", dict(Curves=[]))
            result = compare_stress.compare(before, after)
            lock = result["stages"]["whip"]["limits"]["lock"]
            self.assertEqual((lock["cleared"], lock["added"]), ([490], [520]))
            stress.write(after / "stress.motion3.json", dict(Curves=[1]))
            with self.assertRaisesRegex(ValueError, "motion differs"):
                compare_stress.compare(before, after)

    def test_missing_and_separated_sections_are_distinct(self):
        clean = dict(bad=[], flips=[], limits=["ear"], dx=[-3], gaps=[-2])
        rows = [clean] * 1680

        def report():
            return stress.summarize(rows, ["left"], [["left", "center", 0.6]])

        self.assertFalse(stress.failed(report()))
        rows[427] = dict(clean, gaps=[None])
        self.assertTrue(stress.failed(report()))
        rows[428] = dict(clean, gaps=[1])
        seam = report()["whip"]["seams"][0]
        self.assertEqual((seam["missing"], seam["separated"]), (1, [428]))
        self.assertTrue(stress.failed(report()))
        rows[427] = rows[428] = dict(clean, flips=["lip"])
        self.assertTrue(stress.failed(report()))
        rows.pop()
        with self.assertRaises(ValueError):
            report()


if __name__ == "__main__":
    unittest.main()
