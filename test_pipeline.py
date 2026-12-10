"""Offline regression tests. No editor, graphics card or artwork required."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import numpy as np
from PIL import Image
from psd_tools import PSDImage
from psd_tools.api.layers import PixelLayer

from qa import run_qa_gate
from autorig import run_pipeline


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
