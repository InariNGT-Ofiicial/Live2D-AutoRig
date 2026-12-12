"""Export a four-stage stress motion, optionally test and record it with Cubism Web."""

import argparse
import base64
import hashlib
import json
from pathlib import Path
import subprocess
from stress_motion import FPS, STAGES, fit, motion, sequence, speech


def read(p):
    return json.loads(p.read_text(encoding="utf-8-sig"))


def write(p, value):
    p.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2), encoding="utf8")


def summarize(frames, hair, seams):
    if len(frames) != STAGES[-1][2]:
        raise ValueError("Incomplete replay")
    results = {}
    for name, start, end in STAGES:
        block = frames[start:end]
        stats = {k: [start + j for j, row in enumerate(block) if row[k]] for k in ("bad", "flips", "limits")}
        stats["frames"] = len(block)
        stats["peak_offset_px"] = {h: max(abs(r["dx"][i]) for r in block) for i, h in enumerate(hair)}
        stats["seams"] = []
        for i, pair in enumerate(seams):
            valid = [(start + j, r["gaps"][i]) for j, r in enumerate(block) if r["gaps"][i] is not None]
            stats["seams"].append(
                dict(
                    section=pair,
                    sampled=len(valid),
                    missing=len(block) - len(valid),
                    peak_gap_px=max((v for _, v in valid), default=None),
                    separated=[j for j, v in valid if v > 0],
                )
            )
        results[name] = stats
    return results


def failed(stages):
    return any(
        s["bad"] or s["flips"] or any(b["separated"] or b["missing"] for b in s["seams"])
        for s in stages.values()
    )


def record(page, args, count):
    cmd = [
        args.ffmpeg,
        "-v",
        "error",
        "-n",
        "-f",
        "image2pipe",
        "-framerate",
        str(FPS),
        "-c:v",
        "mjpeg",
        "-i",
        "pipe:0",
    ]
    if args.wav:
        cmd += [
            "-i",
            str(args.wav),
            "-af",
            "adelay=18000:all=1,apad",
            "-shortest",
            "-c:a",
            "aac",
            "-b:a",
            "160k",
        ]
    cmd += [
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "16",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(args.out / "stress.mp4"),
    ]
    with subprocess.Popen(cmd, stdin=subprocess.PIPE) as proc:
        for k in range(count):
            proc.stdin.write(base64.b64decode(page.evaluate("k=>stress.capture(k)", k)))
        proc.stdin.close()
        if proc.wait():
            raise RuntimeError("FFmpeg could not finish the recording")


def replay(args, rows, report):
    from preview import model_page, sync_playwright

    refs = read(args.model)["FileReferences"]
    mapping = read(args.mapping) if args.mapping else {}
    seams = mapping.get("seams", [])
    report["mapping"] = mapping
    outputs = []
    if refs.get("Physics"):
        path = (args.model.parent / refs["Physics"]).resolve()
        if not path.is_relative_to(args.model.parent.resolve()):
            raise ValueError("Physics file outside the runtime")
        report["physics_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
        phy = read(path)
        outputs = sorted({o["Destination"]["Id"] for s in phy["PhysicsSettings"] for o in s["Output"]})
        report["physics_fps"] = phy["Meta"].get("Fps")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=str(args.chrome) if args.chrome else None,
            args=["--use-angle=swiftshader", "--enable-unsafe-swiftshader"],
        )
        page = model_page(browser, args.vendor, args.model)
        report["canvas"] = page.evaluate("""()=>{
            const u=probe.raw._model.canvasinfo;
            return [u.CanvasWidth,u.CanvasHeight];
        }""")
        limits = page.evaluate("""()=>{
            const p=probe.raw._model.parameters;
            return Object.fromEntries(probe.pids.map((id,i)=>[id,[p.minimumValues[i],p.maximumValues[i]]]))
        }""")
        rows, report["adaptation"] = fit(rows, limits, outputs)
        js = Path(__file__).with_name("stress_probe.js").read_text("utf8")
        page.evaluate(
            js, dict(rows=rows[:-1], hair=mapping.get("hair"), seams=seams, outputs=outputs, video=args.video)
        )
        if args.video:
            record(page, args, len(rows) - 1)
        samples = page.evaluate("()=>({frames:stress.frames,hair:stress.hair})")
        browser.close()
    report["stages"] = summarize(samples["frames"], samples["hair"], seams)
    report["tracked_hair"] = samples["hair"]
    report["physics_outputs"] = outputs
    write(args.out / "samples.json", samples)
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--model", type=Path, help="Path to an exported model3.json")
    ap.add_argument("--vendor", type=Path, help="Same libraries as preview.py")
    ap.add_argument("--chrome", type=Path)
    ap.add_argument("--mapping", type=Path, help="Optional hair groups and seam scanlines")
    ap.add_argument("--wav", type=Path, help="PCM16 speech, up to 10 s")
    ap.add_argument("--cues", type=Path, help="Vowels as [start,end,letter] triples")
    ap.add_argument("--mouth-frames", type=Path, help="Existing aligned mouth samples at 60 Hz")
    ap.add_argument("--video", action="store_true")
    ap.add_argument("--ffmpeg", default="ffmpeg")
    ap.add_argument(
        "--strict", action="store_true", help="Fail on invalid geometry or separated/unobserved seam samples"
    )
    args = ap.parse_args()
    if (args.video or args.strict or args.mapping or args.vendor) and not args.model:
        ap.error("Replay options need --model")
    if args.model and not args.vendor:
        ap.error("--model needs --vendor")
    if args.mouth_frames and args.cues:
        ap.error("Use either --cues or --mouth-frames")
    if args.out.exists():
        ap.error("Use a new output directory")
    if args.mouth_frames:
        mouth = read(args.mouth_frames)
        if args.wav:
            from stress_motion import amplitude

            amplitude(args.wav)
    else:
        mouth = speech(args.wav, read(args.cues) if args.cues else None)
    rows = sequence(mouth)
    args.out.mkdir(parents=True)
    report = dict(
        fps=FPS,
        seconds=28,
        speech_start=18,
        video=args.video,
        schedule=[dict(name=n, start=a / FPS, end=b / FPS) for n, a, b in STAGES],
        speech="aligned"
        if args.mouth_frames
        else "cues"
        if args.cues
        else "energy"
        if args.wav
        else "vowel sweep",
    )
    if args.model:
        rows = replay(args, rows, report)
    else:
        rows, report["adaptation"] = fit(
            rows, {k: (-30, 30) if k == "ParamAngleX" else (-100, 100) for k in rows[0]}
        )
    write(args.out / "stress.motion3.json", motion(rows))
    write(args.out / "report.json", report)
    print(args.out / "report.json")
    if args.strict and failed(report["stages"]):
        raise SystemExit("Inspect geometry warnings in report.json")


if __name__ == "__main__":
    main()
