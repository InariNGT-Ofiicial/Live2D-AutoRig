"""Optional offline model check using Playwright and user-supplied Cubism Web libraries."""

import argparse
import base64
import json
from io import BytesIO
from pathlib import Path
from urllib.parse import unquote, urlsplit, quote

from PIL import Image, ImageDraw, ImageFont
from playwright.sync_api import sync_playwright

X, Y, Z = "ParamAngleX", "ParamAngleY", "ParamAngleZ"
BX, BZ = "ParamBodyAngleX", "ParamBodyAngleZ"
OPEN, FORM = "ParamMouthOpenY", "ParamMouthForm"
VENDOR = ("live2dcubismcore.min.js", "pixi.min.js", "cubism4.colors.min.js")


def font():
    for name in ("msyh.ttc", "NotoSansCJK-Regular.ttc"):
        try:
            return ImageFont.truetype(name, 16)
        except OSError:
            continue
    return ImageFont.load_default(size=15)


FONT = font()


def model_page(browser, vendor, model):
    page = browser.new_page()
    base = "http://127.0.0.1/"

    def serve(route):
        url = route.request.url
        key = unquote(urlsplit(url).path)
        if not url.startswith(base):
            return route.abort()
        if key == "/probe.html":
            return route.fulfill(path=str(Path(__file__).with_name("probe.html")))
        if key in {"/vendor/" + n for n in VENDOR}:
            return route.fulfill(path=str(vendor / Path(key).name))
        if key.startswith("/model/"):
            p = (model.parent / key[7:]).resolve()
            if p.is_relative_to(model.parent.resolve()) and p.is_file():
                return route.fulfill(path=str(p))
        return route.abort()

    page.route("**/*", serve)
    page.goto(base + "probe.html?model=" + quote("/model/" + model.name, safe=""))
    page.wait_for_function("!!(window.probe || window.failure)", timeout=90000)
    if error := page.evaluate("window.failure"):
        raise RuntimeError(error)
    return page


def pose(p, data=None, ticks=0):
    return p.evaluate("([values,n])=>probe.pose(values,n)", [data or {}, ticks])


def capture(p, only=None, hide=()):
    binary = p.evaluate("([only,hide])=>probe.inspect(only,hide)", [only, list(hide)])
    return Image.open(BytesIO(base64.b64decode(binary))).convert("RGBA")


def plate(images, columns, width=248, height=248):
    rows = (len(images) + columns - 1) // columns
    sheet = Image.new("RGB", (columns * width, rows * (height + 30)), "#eeece7")
    pen = ImageDraw.Draw(sheet)
    for i, (im, name) in enumerate(images):
        x = i % columns * width
        y = i // columns * (height + 30)
        back = Image.new("RGBA", im.size, "#dbe0e5")
        back.alpha_composite(im.convert("RGBA"))
        sheet.paste(back.convert("RGB").resize((width, height), Image.Resampling.LANCZOS), (x, y))
        pen.text((x + 5, y + height + 2), name, font=FONT, fill="#332f39")
    return sheet


def planar_checks(page, out_dir):
    """Inspect head lock separately from gaze, Z tilt and time-dependent physics."""
    pose(page)
    rest = capture(page)
    with Image.open(out_dir.parent / "qa_gate/QA_rest_composite.png") as flat:
        flat.thumbnail(rest.size, Image.Resampling.LANCZOS)
        canvas = Image.new("RGBA", rest.size)
        canvas.paste(flat, ((rest.width - flat.width) // 2, (rest.height - flat.height) // 2))
    plate([(canvas, "PSD 静止合成"), (rest, "运行包默认姿态")], 2, 360, 360).save(
        out_dir / "planar_rest.jpg", quality=94)
    pids = set(page.evaluate("probe.pids"))
    groups = {
        "planar_eyes.jpg": [
            ("正面", {}), ("半闭", {"ParamEyeLOpen": 0.5, "ParamEyeROpen": 0.5}),
            ("闭眼", {"ParamEyeLOpen": 0, "ParamEyeROpen": 0}),
            ("视线 X −1", {"ParamEyeBallX": -1}), ("视线 X +1", {"ParamEyeBallX": 1}),
            ("视线 Y +1", {"ParamEyeBallY": 1}),
        ],
        "planar_mouth.jpg": [
            (f"开度 {op}   嘴形 {form:+d}", {OPEN: op, FORM: form})
            for op in (0, 1) for form in (-1, 0, 1)
        ],
    }
    for name, group in groups.items():
        shots = []
        for label, params in group:
            if params.keys() <= pids:
                pose(page, params)
                shots.append((capture(page), label))
        if shots:
            plate(shots, 3).save(out_dir / name, quality=94)
    # Compare actual Cubism vertices with physics paused, using model coordinates.
    return page.evaluate("""() => {
        probe.pose({}, 0, false);
        const base = probe.metric(true);
        let maxDelta = 0;
        for (const x of [-30, 0, 30]) for (const y of [-30, 0, 30]) {
            probe.pose({ParamAngleX:x, ParamAngleY:y}, 0, false);
            probe.metric(true).forEach((d, i) => d.xy.forEach((v, j) => {
                maxDelta = Math.max(maxDelta, Math.abs(v - base[i].xy[j]));
            }));
        }
        probe.pose();
        return maxDelta;
    }""")


def turn_offsets(page, extra):
    """Measure the actual exported planes with gaze, body angles and physics held still."""
    return page.evaluate("""extra => {
        const units = probe.raw._model.canvasinfo.PixelsPerUnit;
        probe.pose({}, 0, false);
        const rest = probe.metric();
        const results = {};
        for (const angle of (extra ? [-60, -30, 30, 60] : [-30, 30])) {
            const x = Math.sign(angle) * 30;
            probe.pose({ParamAngleX:x, ...(extra ? {ParamAngleX2:angle-x} : {})}, 0, false);
            const row = {};
            probe.metric().forEach((part, i) => {
                row[part.name] = +((part.center[0] - rest[i].center[0]) * units).toFixed(3);
            });
            results[angle] = row;
        }
        probe.pose();
        return results;
    }""", extra)


def horizontal_checks(page, out_dir):
    pose(page)
    # Project the resting face into the current viewport. Use the same framing
    # for every shot so recentering does not hide drift during the turn.
    crop = page.evaluate("""() => {
        const face = probe.metric().find(d => d.name === 'face');
        if (!face) return [0, 0, 720, 720];
        const [l,t,r,b] = face.bounds, m = probe.model;
        const {PixelsPerUnit:s, CanvasOriginX:x, CanvasOriginY:y} = probe.raw._model.canvasinfo;
        const cx = m.x + m.scale.x * (x + (l+r)*s/2);
        const cy = m.y + m.scale.y * (y - (t+b)*s/2);
        const h = Math.max((r-l)*0.95,(b-t)*0.78)*s*m.scale.x;
        return [cx-h,cy-h,cx+h,cy+h].map(Math.round);
    }""")
    full, faces, expressions = [], [], []
    for ax in (-30, -15, 0, 15, 30):
        label = f"X={ax:+d}"
        pose(page, {X: ax})
        shot = capture(page)
        full.append((shot, label))
        faces.append((shot.crop(crop), label))
        pose(page, {X: ax, "ParamEyeLOpen": 0, "ParamEyeROpen": 0, OPEN: 0.75, FORM: 0.6})
        expressions.append((capture(page).crop(crop), label + "  闭眼开口"))
    for name, group in [("full", full), ("face", faces), ("blink_mouth", expressions)]:
        plate(group, 5, 280, 280).save(out_dir / f"cylindrical_{name}.jpg", quality=94)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--build", required=True, type=Path)
    ap.add_argument("--vendor", required=True, type=Path)
    ap.add_argument("--chrome", type=Path, help="Chromium executable. Uses Playwright Chromium by default")
    args = ap.parse_args()
    for name in VENDOR:
        (args.vendor / name).resolve(strict=True)
    summary = json.loads((args.build / "summary.json").read_text(encoding="utf-8"))
    diag = summary["diagnostics"]
    model = args.build / "runtime_4k" / summary["audit"]["manifest"]
    s_curve_ok = diag.get("s_curve_2seg_tails", [])
    side60_ok = any(name.startswith("Warp") for name in diag.get("side60_modules", []))
    planar = diag.get("head_mode") == "planar"
    cylindrical = diag.get("head_mode") == "cylindrical-x"
    out_dir = args.build / "preview"
    out_dir.mkdir(exist_ok=True)
    poses = [
        ("正面待机", {X: 0, Y: 0, BX: 0}),
        ("右转+身倾", {X: 30, Y: 0, Z: 6, BX: 10, BZ: 5, "ParamEyeBallX": -0.35}),
        ("左转+身倾", {X: -30, Y: 0, Z: -6, BX: -10, BZ: -5, "ParamEyeBallX": 0.35}),
        (
            "仰视+微笑",
            {
                X: 10,
                Y: 20,
                Z: 4,
                "ParamEyeLOpen": 0,
                "ParamEyeROpen": 0,
                "ParamEyeLSmile": 1,
                "ParamEyeRSmile": 1,
                FORM: 1,
                OPEN: 0.42,
            },
        ),
        ("俯视+开口", {X: -12, Y: -20, Z: -4, OPEN: 0.85, FORM: 0.0}),
        (
            "闭眼测试",
            {X: 0, Y: 0, "ParamEyeLOpen": 0, "ParamEyeROpen": 0, "ParamEyeLSmile": 0, "ParamEyeRSmile": 0},
        ),
    ]
    vb_poses = [
        ("默认冷淡", {}),
        ("左撇嘟嘴 MouthX=-1", {"ParamMouthX": -1.0, FORM: -0.6, OPEN: 0.0}),
        ("右撇嘟嘴 MouthX=+1", {"ParamMouthX": 1.0, FORM: -0.6, OPEN: 0.25}),
        (
            "鼓腮生气 CheekPuff+怒眉",
            {
                "ParamCheekPuff": 1.0,
                "ParamMouthX": -0.65,
                FORM: -0.8,
                "ParamBrowLForm": 1.0,
                "ParamBrowRForm": 1.0,
            },
        ),
        (
            "委屈低眉 BrowForm=-1",
            {
                "ParamBrowLForm": -1.0,
                "ParamBrowRForm": -1.0,
                "ParamEyeLOpen": 0.78,
                "ParamEyeROpen": 0.78,
                FORM: -0.9,
                OPEN: 0.25,
            },
        ),
        (
            "元气笑眼月牙",
            {
                "ParamEyeLOpen": 0,
                "ParamEyeROpen": 0,
                "ParamEyeLSmile": 1,
                "ParamEyeRSmile": 1,
                FORM: 1.0,
                OPEN: 0.45,
            },
        ),
    ]
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=str(args.chrome) if args.chrome else None,
            args=["--use-angle=swiftshader", "--enable-unsafe-swiftshader"],
        )
        p = model_page(browser, args.vendor, model)
        if planar:
            max_xy_delta = planar_checks(p, out_dir)
        elif cylindrical:
            horizontal_checks(p, out_dir)
        else:
            shots = []
            for lbl, vals in poses:
                pose(p, vals, ticks=30)
                shots.append((capture(p), lbl))
            plate(shots, 3).save(out_dir / "v21_live_6pose.jpg", quality=94)

        # Render M2 VBridger close-up expression plate (strict 1:1 crop)
        if {"ParamMouthX", "ParamCheekPuff", "ParamBrowLForm", "ParamBrowRForm"}.issubset(
            p.evaluate("probe.pids")
        ):
            vb_shots = []
            for lbl, vals in vb_poses:
                pose(p, vals, ticks=16)
                im = capture(p)
                w, h = im.size
                crop = im.crop((int(w * 0.16), int(h * 0.16), int(w * 0.84), int(h * 0.84)))
                vb_shots.append((crop, lbl))
            plate(vb_shots, 3).save(out_dir / "M2_vbridger_expressions.jpg", quality=94)

        # Render M2 2-segment S-curve step-turn physics series
        if s_curve_ok:
            pose(p, {X: -30, Z: -8, BX: -8, BZ: -5}, ticks=60)
            step_t = [0, 4, 10, 18, 30, 55]
            step_shots = []
            prev = 0
            for t in step_t:
                pose(p, {X: 30, Z: 8, BX: 8, BZ: 5}, ticks=t - prev)
                prev = t
                step_shots.append((capture(p), f"S形二段链 t={t / 60:.2f}s ({t}帧)"))
            plate(step_shots, 3).save(out_dir / "M2_2seg_hair_scurve_step.jpg", quality=94)

        # Render ±60° extreme side-profile 5-angle strip via ParamAngleX + ParamAngleX2
        if side60_ok:
            s60_shots = []
            for lbl, ax1, ax2 in [
                ("大侧颜 -60°", -30, -30),
                ("标准左转 -30°", -30, 0),
                ("正面 0°", 0, 0),
                ("标准右转 +30°", 30, 0),
                ("大侧颜 +60°", 30, 30),
            ]:
                tot = ax1 + ax2
                pose(p, {X: ax1, "ParamAngleX2": ax2, BX: tot / 6.0, "ParamEyeBallX": -tot / 120.0}, ticks=30)
                s60_shots.append((capture(p), lbl))
            plate(s60_shots, 5, width=260, height=260).save(out_dir / "M2_side60_turn_strip.jpg", quality=94)

        # Render M3.1 Full 3x3 9-Axis Head-Turn Verification Grid (X∈{-30,0,+30} × Y∈{+30,0,-30})
        if not planar and not cylindrical:
            g9_shots = []
            for ay in (30, 0, -30):
                for ax in (-30, 0, 30):
                    pose(p, {X: ax, Y: ay}, ticks=35)
                    g9_shots.append((capture(p), f"X={ax:+d}, Y={ay:+d}"))
            plate(g9_shots, 3).save(out_dir / "M2_9axis_3x3_grid.jpg", quality=94)

        # Render AngleZ + BodyAngleZ Earth-Gravity Hair Follow Verification Strip
        gz_shots = []
        for az in (-30, -15, 0, 15, 30):
            pose(p, {Z: az, BZ: az / 3.0}, ticks=55)
            gz_shots.append((capture(p), f"歪头 Z={az:+d} 身倾={az / 3.0:+.0f}"))
        plate(gz_shots, 5, width=260, height=260).save(out_dir / "M2_angleZ_gravity_strip.jpg", quality=94)

        meta = p.evaluate("probe.meta")
        pids = p.evaluate("probe.pids")
        if cylindrical or diag.get("head_mode") == "parallax":
            offsets = turn_offsets(p, side60_ok)

        browser.close()
    data = {"parts": len(meta), "masks": sum(v["maskCount"] > 0 for v in meta), "parameters": pids}
    if planar:
        data["planar_max_vertex_delta"] = max_xy_delta
        print(f"Maximum vertex change under isolated X/Y input: {max_xy_delta:.8g} model units")
    if cylindrical or diag.get("head_mode") == "parallax":
        data["turn_center_dx_px"] = offsets
    (out_dir / "runtime.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
    print(f"Rendered {len(meta)} drawables with {len(pids)} parameters to {out_dir}")


if __name__ == "__main__":
    main()
