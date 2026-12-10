"""Offline NB3 workflow tests. No credentials or provider connection needed."""

from io import BytesIO
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

import nb3


def layer_bytes(size, opaque=False):
    image = Image.new("RGBA", size, (10, 20, 30, 255 if opaque else 0))
    image.putpixel((1, 1), (10, 20, 30, 255))
    buf = BytesIO()
    image.save(buf, format="PNG")
    return buf.getvalue()


class DecompositionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.image = self.root / "neutral.png"
        self.image.write_bytes(layer_bytes((128, 128)))
        self.out = self.root / "out"
        self.work = self.out / "nb3"

    @patch("nb3.request_layer")
    def test_offline_plan_and_mismatched_source(self, send):
        nb3.prepare_psd(self.image, self.out, False, True)
        with self.assertRaisesRegex(ValueError, "11 missing parts"):
            nb3.prepare_psd(self.image, self.out, False, False)
        self.image.write_bytes(layer_bytes((128, 128), opaque=True))
        with self.assertRaisesRegex(ValueError, "changed"):
            nb3.prepare_psd(self.image, self.out, True, False)
        send.assert_not_called()

    @patch.dict(os.environ, NB3_BASE_URL="https://example.invalid/v1", NB3_API_KEY="synthetic")
    @patch("nb3.request_layer")
    def test_failure_and_resume_without_rebilling_valid_parts(self, send):
        jobs = nb3.plan(self.image, self.work)
        first = layer_bytes((64, 64))
        send.side_effect = [first, RuntimeError("interrupted")]
        with self.assertRaisesRegex(ValueError, "interrupted"):
            nb3.fill_parts(self.work, jobs, True)
        self.assertEqual(len(list((self.work / "parts").glob("*.png"))), 1)
        send.reset_mock()
        send.side_effect = [first] * 5 + [layer_bytes((96, 64))] * 5
        nb3.fill_parts(self.work, jobs, True)
        self.assertEqual([c.args[2]["output"] for c in send.call_args_list], [j["output"] for j in jobs[1:]])
        send.reset_mock()
        nb3.fill_parts(self.work, jobs, False)
        send.assert_not_called()

    def test_invalid_masks_do_not_reach_assembly(self):
        job = {"input": "full.png"}
        with self.assertRaisesRegex(ValueError, "transparent background"):
            nb3.validate(layer_bytes((64, 64), opaque=True), job)
        with self.assertRaisesRegex(ValueError, "aspect ratio"):
            nb3.validate(layer_bytes((96, 64)), job)
