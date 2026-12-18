"""Offline tests for variable plans, cost control and resumption."""

from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

import nb3
from planned_layers import make_jobs
from planner import prepare, validate_plan
from editor import inspect_all


def layer_bytes(size, opaque=False):
    image = Image.new("RGBA", size, (10, 20, 30, 255 if opaque else 0))
    image.putpixel((1, 1), (10, 20, 30, 255))
    buf = BytesIO()
    image.save(buf, format="PNG")
    return buf.getvalue()


def spec(names):
    return {
        "rationale": "Independent motion",
        "layers": [{"name": name, "box": [0, 0, 1000, 1000], "prompt": f"Isolate {name}",
                    "reason": "separate", "parent": "auto", "mesh": "auto", "physics": "auto"}
                   for name in names],
    }


class DecompositionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.image = self.root / "neutral.png"
        self.image.write_bytes(layer_bytes((128, 128)))
        self.work = self.root / "nb3"

    @patch("nb3.request_layer")
    def test_custom_plan_offline_and_no_silent_reuse(self, send):
        path = self.root / "draft.json"
        path.write_text(json.dumps(spec(["face", "scarf"])), encoding="utf8")
        plan = prepare(self.image, self.work, "blink", path, None)
        jobs = make_jobs(plan, self.work)
        self.assertEqual([j["name"] for j in jobs], ["face", "scarf"])
        with self.assertRaisesRegex(ValueError, "2 missing parts"):
            nb3.fill_parts(self.work, jobs, False, 10)
        with self.assertRaisesRegex(ValueError, "goal changed"):
            prepare(self.image, self.work, "dance", None, None)
        self.image.write_bytes(layer_bytes((128, 128), opaque=True))
        with self.assertRaisesRegex(ValueError, "Portrait"):
            prepare(self.image, self.work, "blink", None, None)
        send.assert_not_called()

    @patch("nb3.request_layer")
    def test_budget_and_resume(self, send):
        plan = prepare(self.image, self.work, "turn", None, lambda *_: spec(["face", "crown", "cape"]))
        jobs = make_jobs(plan, self.work)
        with self.assertRaisesRegex(ValueError, "exceed"):
            nb3.fill_parts(self.work, jobs, True, 2)
        send.assert_not_called()
        data = layer_bytes((64, 64))
        send.side_effect = [data, RuntimeError("interrupted")]
        with self.assertRaisesRegex(ValueError, "interrupted"):
            nb3.fill_parts(self.work, jobs, True, 3)
        self.assertEqual(len(list((self.work / "parts").glob("*.png"))), 1)
        send.reset_mock()
        send.side_effect = [data, data]
        prepare(self.image, self.work, "turn", None, lambda *_: self.fail("Cached plan should be reused"))
        nb3.fill_parts(self.work, jobs, True, 2)
        self.assertEqual([c.args[0]["name"] for c in send.call_args_list], ["crown", "cape"])
        send.reset_mock()
        nb3.fill_parts(self.work, jobs, False, 0)
        send.assert_not_called()

    def test_same_image_can_have_different_motion_plans(self):
        def respond(instructions, image):
            self.assertTrue(image.is_file())
            if "Requested use: blink only" in instructions:
                return spec(["face", "eyelash-l", "eyelash-r"])
            return spec(["face"] + [f"strand_{i}" for i in range(70)])

        for goal, count in (("blink only", 3), ("individual strand motion", 71)):
            work = self.root / goal
            plan = prepare(self.image, work, goal, None, respond)
            jobs = make_jobs(plan, work)
            self.assertEqual(len(jobs), count)
            self.assertEqual(jobs, json.loads((work / "requests.json").read_text("utf8")))
            self.assertTrue(all(len(job["offset"]) == 2 for job in jobs))

    def test_replan_reuses_only_unchanged_requests(self):
        plan = prepare(self.image, self.work, "blink", None, lambda *_: spec(["face", "hat", "pin"]))
        for i, job in enumerate(make_jobs(plan, self.work)):
            (self.work / "parts" / job["output"]).write_bytes(layer_bytes((64 + i, 64 + i)))
        new = self.root / "revised"
        revised = spec(["pin", "face", "hat", "scarf"])
        revised["layers"][0]["finish"] = "align_restore"
        revised["layers"][1]["prompt"] = "Show a smile"
        revised["layers"][2]["box"] = [50, 0, 1000, 1000]
        jobs = make_jobs(prepare(self.image, new, "turn", None, lambda *_: revised), new)
        nb3.reuse_parts(self.work, new, jobs)
        self.assertEqual(list((new / "parts").iterdir()), [new / "parts" / "001_pin.png"])
        self.assertEqual((new / "parts/001_pin.png").read_bytes(), layer_bytes((66, 66)))
        self.image.write_bytes(layer_bytes((128, 128), opaque=True))
        other = self.root / "different"
        prepare(self.image, other, "blink", None, None)
        with self.assertRaisesRegex(ValueError, "different portrait"):
            nb3.reuse_parts(self.work, other, jobs)

    def test_invalid_planner_output_is_rejected_before_generation(self):
        for change in ({"name": "../escape"}, {"name": "face"}, {"box": [600, 2, 400, 4]},
                       {"parent": "run"}, {"finish": "invent"}, {"physics": "strand", "pivot": [-1, 2]}):
            plan = spec(["face", "tip"])
            plan["layers"][1].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate_plan(plan)

    def test_invalid_masks_do_not_reach_assembly(self):
        job = {"size": [128, 128]}
        with self.assertRaisesRegex(ValueError, "transparent background"):
            nb3.validate(layer_bytes((64, 64), opaque=True), job)
        with self.assertRaisesRegex(ValueError, "aspect ratio"):
            nb3.validate(layer_bytes((96, 64)), job)

    def build_route(self, route, *flags):
        import autorig
        args = ["autorig.py", "--image", str(self.image), "--route", route, "--out", str(self.root / "run")]
        with patch("sys.argv", [*args, *map(str, flags)]), patch("sys.stderr"):
            autorig.main()

    def test_illustration_has_its_own_plan_and_loop(self):
        from illustration import loop_motion
        draft = {"rationale": "A hanging charm", "layers": [
            {"name": name, "box": [0, 0, 1000, 1000], "reason": "scene", "prompt": name}
            for name in ("background", "charm")]}
        draft["layers"][1]["motion"] = {"angle": 5, "pivot": [0.5, 0], "cycles": 2}
        with self.assertRaises(ValueError):
            validate_plan(draft)
        with patch("nb3.ask_planner", return_value=draft) as ask:
            self.build_route("illustration", "--llm", "--stop-after", "plan")
            self.assertIn("ORIGINAL composition", ask.call_args.args[0])
        work = self.root / "run/nb3"
        with self.assertRaisesRegex(ValueError, "goal changed"):
            prepare(self.image, work, "Fixed composition with a gentle seamless loop", None, None, "character")
        (work / "parts/001_background.png").write_bytes(layer_bytes((128, 128), opaque=True))
        (work / "parts/002_charm.png").write_bytes(layer_bytes((128, 128)))
        decisions = [dict(name=name, action="keep", reason="clear") for name in ("background", "charm")]
        with patch("nb3.ask_planner", side_effect=decisions), patch("autorig.editor_path") as editor:
            self.build_route("illustration", "--supervise", "--stop-after", "review")
            self.build_route("illustration", "--accept-review")
            editor.assert_not_called()
        self.assertIn("data:image/png;base64,", (work.parent / "illustration.html").read_text("utf8"))
        meta = json.loads((work.parent / "layers/portrait.psd.json").read_text("utf8"))
        self.assertEqual(meta["motion"], {"charm": draft["layers"][1]["motion"]})
        loop = loop_motion({2: "ParamScene2"})
        points = loop["Curves"][0]["Segments"]
        self.assertEqual((points[:2], points[-2:]), ([0, 0], [6, 0]))
        self.assertEqual(points[36:38], [0.75, 1])
        for bad in ({"angle": 1, "cycles": 0.5}, {"dy": 0}, {"dx": 3, "pivot": [1, -1]}):
            draft["layers"][1]["motion"] = bad
            with self.assertRaises(ValueError):
                validate_plan(draft)

    def test_shoulder_focus_follows_two_different_padded_crops(self):
        from review_boards import detail_box, pixels
        # One region on the canvas, two differently padded layers. The hair returned at 2x.
        focus = (552, 386, 568, 394)
        shoulder = dict(rect=[400, 300, 800, 500], offset=[0, 100], size=[400, 400])
        hair = dict(rect=[500, 100, 620, 500], offset=[40, 0], size=[200, 400])
        for job, scale, expected in [(shoulder, 1, (152, 186, 168, 194)), (hair, 2, (184, 572, 216, 588))]:
            raw = Image.new("RGBA", tuple(v * scale for v in job["size"]))
            self.assertEqual(pixels(detail_box(raw, job, focus), raw.size), expected)

    def test_coverage_finds_missing_ink_and_a_translucent_loop(self):
        from review_boards import coverage, layer_hints
        source = Image.new("RGBA", (200, 180))
        source.paste("white", (80, 60, 160, 150))
        rough = source.copy()
        rough.paste((0, 0, 0, 0), (80, 80, 86, 92))
        rough.paste((230, 180, 120, 35), (75, 70, 80, 71))
        rough.paste("black", (92, 70, 95, 71))
        rough.putpixel((6, 6), (0, 0, 0, 255))  # outside the requested area
        report = coverage(source, rough, (50, 40, 130, 120))
        self.assertEqual(report["missing"]["pixels"], 72)
        self.assertEqual(report["extra"]["pixels"], 5)
        self.assertEqual(report["contrast"]["pixels"], 3)
        job = dict(rect=[60, 40, 140, 120], offset=[10, 10], size=[100, 100])
        self.assertEqual(layer_hints(report, job), {"missing": [[300, 500, 360, 620]],
                                                   "extra": [[250, 400, 300, 410]],
                                                   "contrast": [[420, 400, 450, 410]]})

    @patch("nb3.request_layer")
    @patch("nb3.ask_planner")
    def test_review_localizes_a_connected_spike_and_preserves_raw(self, ask, send):
        from PIL import ImageDraw
        ask.return_value = spec(["shoulder", "hair"])
        self.build_route("character", "--llm", "--stop-after", "plan")
        work = self.root / "run/nb3"
        folder = work / "review"
        raw = work / "parts/002_hair.png"
        shoulder = Image.new("RGBA", (128, 128))
        ImageDraw.Draw(shoulder).ellipse((20, 70, 120, 115), "orange")
        shoulder.save(work / "parts/001_shoulder.png")
        hair = Image.new("RGBA", (128, 128))
        draw = ImageDraw.Draw(hair)
        draw.rectangle((20, 10, 66, 96), "black")
        draw.line((67, 78, 75, 78), "gray")
        hair.save(raw)
        original = raw.read_bytes()
        keep = dict(name="shoulder", action="keep", reason="Spike belongs to hair")
        fix = dict(name="hair", action="repair", box=[520, 595, 610, 630],
                   reason="Attached line over shoulder", instruction="Remove stray gray line")
        ask.reset_mock()
        ask.side_effect = [keep, fix]
        flags = ("--stop-after", "review")
        with self.assertRaises(SystemExit):
            self.build_route("character", *flags, "--supervise", "--max-reviews", 1)
        ask.assert_not_called()
        self.build_route("character", *flags, "--supervise", "--focus", 500, 550, 700, 700)
        self.assertIn("['hair']", ask.call_args_list[0].args[0])
        self.assertEqual(ask.call_args.args[1], folder / "boards/002_hair.png")
        with self.assertRaises(SystemExit):
            self.build_route("character", *flags, "--refine", "--max-requests", 0)
        send.assert_not_called()
        send.return_value = layer_bytes((128, 128))  # Deliberately wrong everywhere outside the box.
        self.build_route("character", *flags, "--refine")
        self.build_route("character", *flags, "--refine")
        send.assert_called_once()
        self.assertEqual(send.call_args.args[1], raw)
        self.assertEqual(raw.read_bytes(), original)
        with Image.open(next((work / "parts/reviewed").glob("*.png"))) as fixed:
            self.assertEqual(fixed.getpixel((73, 78))[3], 0)
            self.assertEqual(fixed.getpixel((66, 78)), hair.getpixel((66, 78)))
            self.assertEqual(fixed.getpixel((1, 1)), hair.getpixel((1, 1)))
        for stage in ("before", "after"):
            self.assertTrue((folder / stage / raw.name).is_file())
        extra = [json.loads((folder / f"{stage}-coverage.json").read_text("utf8"))["extra"]["pixels"]
                 for stage in ("rough", "after")]
        self.assertEqual(extra[0], extra[1])  # The opaque shoulder hides the change in coverage.
        with Image.open(folder / "after.png") as after, Image.open(folder / "rough.png") as before:
            self.assertEqual(before.getpixel((73, 78)), hair.getpixel((73, 78)))
            self.assertEqual(after.getpixel((73, 78)), shoulder.getpixel((73, 78)))
        raw.write_bytes(layer_bytes((128, 128)))
        with self.assertRaises(SystemExit):
            self.build_route("character", "--accept-review", "--stop-after", "psd")
        raw.write_bytes(original)
        self.build_route("character", "--accept-review", "--stop-after", "psd")
        self.assertTrue((work.parent / "layers/portrait.psd").exists())
        self.assertFalse((work.parent / "illustration.html").exists())

    def test_offline_review_requires_fresh_visual_selection(self):
        work = self.root / "run/nb3"
        plan = self.root / "manual.json"
        plan.write_text(json.dumps(spec(["face"])), encoding="utf8")
        self.build_route("character", "--plan", plan, "--stop-after", "plan")
        (work / "parts/001_face.png").write_bytes(layer_bytes((128, 128)))
        review = ("--stop-after", "review")
        finish = ("--accept-review", "--stop-after", "psd")
        self.build_route("character", *review)
        record = work / "review/decisions.json"
        data = json.loads(record.read_text("utf8"))
        row = data["layers"][0]
        row.update(action="manual", reason="Need another view")
        record.write_text(json.dumps(data), encoding="utf8")
        self.build_route("character", *review)
        with self.assertRaises(SystemExit):
            self.build_route("character", *finish)
        row.update(action="repair", reason="Edge", instruction="Restore", box=[0, 0, 200, 200])
        record.write_text(json.dumps(data), encoding="utf8")
        self.build_route("character", *review)
        edit = work / "review/edits/001_face.png"
        edit.write_bytes(layer_bytes((64, 64)))
        with self.assertRaises(SystemExit):
            self.build_route("character", *review)
        changed = Image.new("RGBA", (128, 128))
        changed.putpixel((5, 5), (45, 90, 180, 255))
        changed.save(edit)
        self.build_route("character", *review)
        edit.write_bytes(layer_bytes((128, 128)))
        with self.assertRaises(SystemExit):
            self.build_route("character", *finish)

    @patch("editor.tool")
    def test_editor_does_not_drop_later_meshes(self, get):
        items = [{"target": f"mesh:{i}"} for i in range(147)]
        get.side_effect = lambda *a, offset, limit, **kw: {"data": {"items": items[offset:offset + limit]}}
        self.assertEqual(inspect_all(None, "objects"), items)
