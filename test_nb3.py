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

    @patch("editor.tool")
    def test_editor_does_not_drop_later_meshes(self, get):
        items = [{"target": f"mesh:{i}"} for i in range(147)]
        get.side_effect = lambda *a, offset, limit, **kw: {"data": {"items": items[offset:offset + limit]}}
        self.assertEqual(inspect_all(None, "objects"), items)
