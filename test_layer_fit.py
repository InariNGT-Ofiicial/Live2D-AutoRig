"""Defect and control cases for automatic layer finishing."""

from pathlib import Path
import tempfile
import unittest

import numpy as np
from PIL import Image
from psd_tools import PSDImage

from layer_fit import LayerFit
from planned_layers import assemble, make_jobs
from qa import run_qa_gate


class LayerFitTests(unittest.TestCase):
    def test_psd_applies_partial_alpha_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "parts").mkdir()
            tile = Image.new("RGBA", (48, 32), (16, 48, 104, 128))
            tile.paste((16, 48, 104, 64), (0, 0, 16, 32))
            tile.paste((16, 48, 104, 255), (32, 0, 48, 32))
            tile.save(work / "portrait.png")
            tile.save(work / "parts/veil.png")
            job = dict(name="veil", output="veil.png", size=tile.size, offset=(0, 0), rect=(0, 0, *tile.size))
            path = assemble({"layers": [{"name": "veil"}]}, work, [job], work / "layers")
            saved = PSDImage.open(path)[0].composite()
            self.assertEqual(saved.getchannel("A").tobytes(), tile.getchannel("A").tobytes())
            report = run_qa_gate(path, work / "qa", work / "portrait.png")
            self.assertEqual(report["diff_metrics"]["global_mae"], 0)

    def test_restore_keeps_hidden_paint_edges_and_alternate_pose(self):
        portrait = Image.new("RGBA", (30, 25), (115, 105, 108, 255))
        fit = LayerFit(portrait)
        rect = (0, 0, *portrait.size)
        overlay = Image.new("RGBA", (8, 7), (114, 107, 111, 96))
        fit.place("veil", "keep", overlay, rect, 5, 5)
        base = Image.new("RGBA", portrait.size, (100, 100, 100, 255))
        base.putpixel((23, 14), (13, 14, 15, 255))
        base.putpixel((23, 20), (106, 106, 106, 127))
        result, _, _ = fit.place("face", "restore", base, rect, 0, 0)
        self.assertEqual(result.getpixel((19, 5)), portrait.getpixel((19, 5)))
        for point in [(7, 7), (23, 14), (23, 20), (0, 0)]:
            self.assertEqual(result.getpixel(point), base.getpixel(point))
        self.assertEqual(result.getchannel("A").tobytes(), base.getchannel("A").tobytes())
        alt, x, y = LayerFit(portrait).place("mouth", "align_restore", base, rect, 0, 0, visible=False)
        self.assertEqual((alt.tobytes(), x, y), (base.tobytes(), 0, 0))

    def test_ambiguous_repetition_does_not_snap_to_a_neighbour(self):
        stripes = np.tile(np.array([0, 255] * 20, np.uint8), (40, 1))
        portrait = Image.fromarray(stripes).convert("RGBA")
        tile = portrait.crop((10, 10, 25, 25))
        fitted, x, y = LayerFit(portrait).place("trim", "align", tile, (0, 0, 40, 40), 11, 10)
        self.assertEqual((fitted.tobytes(), x, y), (tile.tobytes(), 11, 10))

    def test_small_defect_visible_in_regional_report_and_repaired_in_psd(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            portrait = Image.new("RGBA", (120, 100), "white")
            patch = Image.fromarray(np.random.default_rng(4).integers(60, 180, (13, 17, 3), dtype=np.uint8))
            portrait.paste(patch, (50, 38))
            portrait.save(work / "portrait.png")
            spec = {"layers": [
                {"name": "base", "box": [0, 0, 1000, 1000], "prompt": "underpaint"},
                {"name": "badge", "box": [300, 300, 700, 620], "prompt": "badge"},
            ]}
            jobs = make_jobs(spec, work)
            Image.new("RGBA", jobs[0]["size"], "white").save(work / "parts" / jobs[0]["output"])
            job = jobs[1]
            mask = Image.new("RGBA", job["size"])
            mask.paste(patch, (52 - job["rect"][0], 37 - job["rect"][1]))
            source = work / "parts" / job["output"]
            mask.save(source)
            before = source.read_bytes()
            path = assemble(spec, work, jobs, work / "before")
            report = run_qa_gate(path, work / "old_qa", work / "portrait.png")
            self.assertTrue(report["gate_passed"])
            worst = report["diff_metrics"]["visible_regions"][0]
            self.assertEqual(worst["name"], "badge")
            self.assertGreater(worst["mae"], 8)
            spec["layers"][1]["finish"] = "align"
            path = assemble(spec, work, jobs, work / "after")
            report = run_qa_gate(path, work / "new_qa", work / "portrait.png")
            self.assertEqual(report["diff_metrics"]["global_mae"], 0)
            self.assertEqual(report["layers"][1]["bbox"], [50, 38, 67, 51])
            self.assertEqual(source.read_bytes(), before)
