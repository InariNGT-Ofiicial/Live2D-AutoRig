"""Check the Windows export pipeline with synthetic data, without private artwork.

In the repository root, install requirements.txt, set PSD2LIVE_EXE to the
Windows 3.6.7 executable and run: python -X utf8 tools/reproduce.py
All generated inputs and exports live in a temporary directory.
"""

import base64
from contextlib import contextmanager
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Thread
from unittest.mock import patch

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
SIZE = 1280


def make_inputs(folder):
    """Draw simple test shapes in the coordinates of the 1280 px RGBA preset."""
    layers = folder / "parts"
    layers.mkdir()
    neutral = Image.new("RGBA", (SIZE, SIZE))

    def draw_part(name, shapes, crop=None, visible=True):
        layer = Image.new("RGBA", neutral.size)
        pen = ImageDraw.Draw(layer)
        for box, fill in shapes:
            pen.ellipse(box, fill=fill)
        if visible:
            neutral.alpha_composite(layer)
        (layer.crop(crop) if crop else layer).save(layers / f"nb3_{name}.png")

    ink, hair, skin = "#213446", "#466881", "#f7cfa3"
    draw_part("01_back_hair", [((246, 232, 1034, 1180), hair)])
    draw_part("03_neck_shoulders", [((386, 690, 894, 1140), skin)])
    draw_part("02_topwear_body", [((258, 925, 1022, 1320), "#49887b")])
    draw_part("05_face_clean", [((454, 310, 826, 766), skin)])
    draw_part("06_front_hair", [((394, 235, 886, 517), ink)])
    pieces = [((605, 795, 675, 898), "#e69640")]
    for x in (410, 870):
        pieces += [
            ((x - 33, 170, x + 33, 330), hair),
            ((x - 43, 405, x + 43, 504), "#f2af26"),
            ((x - 15, 505, x + 15, 672), "#c82d37"),
        ]
    draw_part("07_ears_pins_tie", pieces)

    eyes = (415, 440, 865, 740)
    for name, width, y0, y1, color in (
        ("08_eyewhite_v2", 46, 555, 621, "white"),
        ("09_irides", 20, 559, 615, "#217f7e"),
        ("10_eyelashes", 48, 550, 565, ink),
        ("11_eyebrows", 38, 524, 532, ink),
    ):
        pair = [((x - width, y0, x + width, y1), color) for x in (548, 732)]
        if name == "10_eyelashes":
            pair += [((x - 30, 615, x + 30, 621), ink) for x in (548, 732)]
        draw_part(name, pair, eyes)
    draw_part("12_mouth_open", [((616, 683, 664, 717), "#b04750")], (460, 580, 820, 820), False)
    pen = ImageDraw.Draw(neutral)
    pen.ellipse((636, 636, 644, 645), fill=ink)
    pen.ellipse((619, 695, 661, 703), fill=ink)
    neutral.save(folder / "neutral.png")

    grid = Image.new("RGB", (SIZE * 3, SIZE * 3), "white")
    head = neutral.crop((0, 0, SIZE, 790))
    body = neutral.crop((0, 790, SIZE, SIZE))
    for row in range(3):
        for col in range(3):
            left, top = col * SIZE, row * SIZE
            grid.paste(body, (left, top + 790), body)
            grid.paste(head, (left + (col - 1) * 25, top + (row - 1) * 14), head)
    grid.save(folder / "poses.png")


def run(script, *args):
    subprocess.run([sys.executable, "-X", "utf8", ROOT / script, *args], cwd=ROOT, check=True)


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


@contextmanager
def mock_nb3(folder):
    """Check the wire format and crops. Return fixtures, never call a paid service."""
    parts = sorted((folder / "parts").glob("*.png"))
    received = []
    neutral = Image.open(folder / "neutral.png")
    expected = [neutral] * 6 + [neutral.crop((415, 440, 865, 740))] * 4 + [neutral.crop((460, 580, 820, 820))]

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            i = len(received)
            if self.path != "/v1/chat/completions" or self.headers.get("Authorization") != "Bearer synthetic":
                return self.send_error(403)
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            text, image = body["messages"][0]["content"]
            raw = base64.b64decode(image["image_url"]["url"].split(",", 1)[1])
            with Image.open(BytesIO(raw)) as source:
                if i >= 11 or body["model"] != "Nano-Banana-3":
                    return self.send_error(400)
                if source.size != expected[i].size or source.convert("RGBA").tobytes() != expected[i].tobytes():
                    return self.send_error(400)
            received.append(text["text"])
            png = "data:image/png;base64," + base64.b64encode(parts[i].read_bytes()).decode("ascii")
            result = {"choices": [{"message": {"content": f"![layer]({png})"}}]}
            data = json.dumps(result).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with patch.dict(os.environ, NB3_BASE_URL=f"http://127.0.0.1:{server.server_port}/v1",
                            NB3_API_KEY="synthetic", NO_PROXY="127.0.0.1"):
                yield
        finally:
            server.shutdown()
            thread.join()
            neutral.close()
    if len(received) != 11 or len(set(received)) != 11:
        raise ValueError("Expected eleven distinct NB3 requests")
    print("PASS: 11 mock NB3 requests, six full frames, four eye crops and one mouth crop.")


def verify(folder):
    qa = read(folder / "export/qa_gate/QA_gate_report.json")
    flow = read(folder / "fit/flow.json")
    export = folder / "export"
    report = read(export / "summary.json")
    runtime = export / "runtime_4k"
    audit = report["audit"]
    refs = read(runtime / audit["manifest"])["FileReferences"]
    checks = read(export / "SHA256SUMS.json")
    if not qa["gate_passed"] or qa["layer_count"] != 38:
        raise ValueError("Expected 38 valid layers")
    if len(flow["fields"]) != 9 or not all(f["lattice"]["safe"] for f in flow["fields"].values()):
        raise ValueError("Expected nine valid control grids")
    if max(p["peak_px"] for p in flow["stats"].values()) < 1 or not report["diagnostics"]["head_flow_applied"]:
        raise ValueError("No measurable head deformation")
    if not (export / "portrait.psd2live").stat().st_size or (runtime / refs["Moc"]).read_bytes()[:4] != b"MOC3":
        raise ValueError("Invalid project or MOC3")
    if not (audit["single_4k_atlas"] and audit["vts_files_present"] and audit["physics_setting_count"] > 0):
        raise ValueError("Incomplete texture, mapping or physics export")
    if not refs.get("Expressions") or not checks or refs["Moc"] not in checks:
        raise ValueError("Missing expressions or runtime manifest")
    for name, item in checks.items():
        data = (runtime / name).read_bytes()
        if len(data) != item["bytes"] or hashlib.sha256(data).hexdigest() != item["sha256"]:
            raise ValueError(f"Checksum mismatch: {name}")
    message = (
        f"PASS: 11 mock NB3 responses, {qa['layer_count']} layers, 9 poses, editable project, MOC3, "
        f"4096 x 4096 atlas, {audit['physics_setting_count']} physics groups, "
        f"{len(refs['Expressions'])} expressions, {len(checks)} verified runtime files."
    )
    print(message)
    if os.environ.get("GITHUB_ACTIONS") == "true":
        with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf8") as output:
            print("### Synthetic export\n\n" + message, file=output)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="autorig-check-") as tmp:
        folder = Path(tmp)
        make_inputs(folder)
        run("fit_grid.py", "--grid", folder / "poses.png", "--size", "1280", "--out", folder / "fit")
        with mock_nb3(folder):
            run("autorig.py", "--image", folder / "neutral.png", "--nb3", "--ref", folder / "neutral.png",
                "--flow", folder / "fit/flow.json", "--out", folder / "export")
        verify(folder)
