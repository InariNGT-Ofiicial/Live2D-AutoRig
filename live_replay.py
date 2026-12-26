"""Same-time native Cubism replay, declarative probes and controlled comparisons."""
import base64
import hashlib
import json
import math
from pathlib import Path


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def read(path):
    return json.loads(path.read_text("utf-8-sig"))


def check_rows(rows):
    if not isinstance(rows, list) or len(rows) < 2 or not rows[0]:
        raise ValueError("Need at least two nonempty frames")
    for r in rows:
        if (not isinstance(r, dict) or r.keys() != rows[0].keys()
                or not all(type(v) in (int, float) and math.isfinite(v) for v in r.values())):
            raise ValueError("Require the same finite numeric inputs in every frame")
    return rows


def dense_motion(doc):
    """Accept only sampled, 60 Hz, linear or stepped parameter curves."""
    if doc["Meta"]["Fps"] != 60:
        raise ValueError("Expected dense 60 Hz motion")
    rows = [{} for _ in range(round(doc["Meta"]["Duration"]*60)+1)]
    for curve in doc["Curves"]:
        v, key = curve["Segments"], curve["Id"]
        if (curve["Target"] != "Parameter" or key in rows[0] or v[0] != 0
                or len(v) != 3*len(rows)-1):
            raise ValueError("Use unique dense parameter curves beginning at zero")
        rows[0][key] = v[1]
        for i, row in enumerate(rows[1:],1):
            code, t, y = v[3*i-1:3*i+2]
            if code not in (0,2) or not math.isclose(t,i/60,abs_tol=1e-5):
                raise ValueError("Sparse or Bezier motion needs prior sampling")
            row[key] = y
    return check_rows(rows)


def peak(values):
    return None if not values else dict(zip(("frame","value"),max(values,key=lambda item:item[1])))


def summarize(frames, config, count):
    if len(frames) != count + config["hold"]:
        raise ValueError("Incomplete native replay")
    issues, metrics = [], {}
    for key in ("bad","flips"):
        for k,r in enumerate(frames):
            if r[key]:
                issues.append(dict(frame=k, check=key, parts=r[key]))
    for name, rule in config["watch"].items():
        values = [r["watch"][name] for r in frames]
        report = metrics[name] = {}
        for measure in ("alpha","drift","effect","accel","step"):
            use = [(k,r[measure]) for k,r in enumerate(values)
                   if measure=="alpha" or r["visible"]]
            if measure=="step":
                use = [(k,v) for k,v in use if k>=len(values)-min(12,config["hold"])]
            report[measure] = peak(use)
        for field, kind in [("alpha_max","alpha"),("drift_px","drift"),("response_px","effect"),
                            ("accel_px","accel"),("settle_px","step")]:
            if field not in rule:
                continue
            obs = report[kind]
            if obs is None or (obs["value"] < rule[field] if field=="response_px" else obs["value"]>rule[field]):
                issues.append(dict(check=field, part=name, expected=rule[field],
                                   **(obs or dict(frame=None, value=None))))
    for j, names in enumerate(config["switches"]):
        for k,row in enumerate(frames):
            total, overlap = row["switches"][j]
            if total<.999 or overlap>.001:
                issues.append(dict(frame=k, check="gesture_gap_or_overlap", parts=names))
    layer_pairs = []
    for j,rule in enumerate(config.get("layer_pairs",[])):
        live = [(i,r["layers"][j]) for i,r in enumerate(frames) if min(r["layers"][j][:2])>=.01]
        reversed_order = [i for i,v in live if v[2]<=0]
        mode = rule.get("mode","observe")
        wrong = reversed_order if mode=="top" else [i for i,v in live] if mode=="exclusive" else []
        layer_pairs.append(dict(**rule, both=len(live), before_hold=sum(i<count for i,v in live),
                                first_both=live[0][0] if live else None, reversed_or_equal=len(reversed_order)))
        if wrong:
            issues.append(dict(check=mode,parts=[rule["top"],rule["base"]],frame=wrong[0],count=len(wrong)))
    return dict(metrics=metrics, layer_pairs=layer_pairs, issues=issues, passed=not issues)


def settings(spec):
    watch = spec["watch"]
    if not isinstance(watch,dict) or not watch:
        raise ValueError("Name at least one drawable to watch")
    for name, rule in watch.items():
        if not name or not isinstance(rule,dict):
            raise ValueError("Each measured drawable needs a rule object")
        for key, value in rule.items():
            if key=="box":
                if len(value)!=4 or not 0<=value[0]<value[2]<=1 or not 0<=value[1]<value[3]<=1:
                    raise ValueError("box uses normalized left, top, right, bottom")
            elif (key not in ("alpha_max","drift_px","response_px","accel_px","settle_px")
                  or type(value) not in (float,int) or not math.isfinite(value) or value<0):
                raise ValueError(f"Invalid threshold {key} for {name}")
    switches = spec.get("switches", [])
    if any(len(s)!=3 or len(set(s))!=3 for s in switches):
        raise ValueError("Switches are [down,up,blur] triples")
    cam = spec.get("camera",[.5,.5,1.65])
    if len(cam)!=3 or not all(math.isfinite(x) for x in cam) or cam[2]<=0:
        raise ValueError("Camera needs center x,y and a positive span")
    pairs = spec.get("layer_pairs",[])
    for pair in pairs:
        if (set(pair)-{"top","base","mode"} or pair["top"]==pair["base"]
                or pair.get("mode","observe") not in ("observe","exclusive","top")):
            raise ValueError("Use distinct top/base and observe, exclusive or top")
    return dict(watch=watch, switches=switches, camera=cam, layer_pairs=pairs, warmup=180, hold=120)


def replay(args, out):
    from preview import model_page, sync_playwright
    config = settings(read(args.spec))
    take = read(args.take)
    if isinstance(take,list):
        rows = check_rows(take)
    elif "Curves" in take:
        rows = dense_motion(take)
    else:
        rows = check_rows(take["rows"])
    refs = read(args.model)["FileReferences"]
    def local(key):
        p = (args.model.parent/key).resolve()
        if not p.is_relative_to(args.model.parent.resolve()):
            raise ValueError("Runtime reference outside model directory")
        return p
    physics = read(local(refs["Physics"])) if refs.get("Physics") else {}
    outputs = sorted({o["Destination"]["Id"] for s in physics.get("PhysicsSettings",[]) for o in s["Output"]})
    if set(outputs) & rows[0].keys():
        raise ValueError("Input drives a passive physics output")
    capture = sorted(set(args.frames))
    hide = list(dict.fromkeys(args.hide))
    if hide and not capture:
        raise ValueError("--hide requires --frames")
    if any(k<0 or k>=len(rows) for k in capture):
        raise ValueError("Requested frame outside the input sequence")
    script = Path(__file__).with_name("live_probe.js")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=str(args.chrome) if args.chrome else None,
                                     args=["--use-angle=swiftshader","--enable-unsafe-swiftshader"])
        try:
            page = model_page(browser,args.vendor,args.model)
            result = page.evaluate(script.read_text("utf8"),dict(rows=rows, outputs=outputs, capture=capture, hide=hide, **config))
        except Exception as exc:
            raise RuntimeError(str(exc)[:800]) from exc
        finally:
            browser.close()
    removed = ablation(out,result["photos"],hide)
    frames = result["frames"]
    (out/"samples.json").write_text(json.dumps(frames,allow_nan=False),"utf8")
    signature = hashlib.sha256(json.dumps(rows,sort_keys=True,allow_nan=False).encode()).hexdigest()
    controls = dict(**config, input_sha256=signature, fps=60, count=len(rows), canvas=result["canvas"],
                    probe=sha(script), page=sha(script.with_name("probe.html")),
                    vendor={n:sha(args.vendor/n) for n in ("live2dcubismcore.min.js","pixi.min.js","cubism4.colors.min.js")})
    return dict(controls=controls, model_sha256=sha(local(refs["Moc"])), sample_counts=result["sample_counts"],
                physics_sha256=sha(local(refs["Physics"])) if physics else None,
                physics_outputs=outputs, capture=capture, removed=removed, **summarize(frames,config,len(rows)))


def ablation(out, photos, names):
    from html import escape
    import numpy as np
    from PIL import Image
    lines = ['<!doctype html><meta charset=utf-8><title>同帧关层</title>',
             '<style>body{font:16px system-ui;background:#eff3f7}section{display:flex;overflow:auto}',
             'figure{margin:6px}img{width:390px;background:#dee9f6}figcaption{padding:8px}</style>',
             '<h1>同帧逐层关闭</h1><p>每栏仅关一层。计数采用预乘 RGBA，任一通道变化超过 8。像素变化说明图层参与成像，需结合画面判断去留。</p>']
    counts = {}
    for k,items in photos.items():
        lines.append(f'<h2>F{int(k)}</h2><section>')
        counts[k] = {}
        for j,v in enumerate(items):
            path = out/(f"F{int(k):05d}" + (f"-off{j}" if j else "") + ".png")
            path.write_bytes(base64.b64decode(v))
            if not names:
                continue
            with Image.open(path) as im:
                image = np.asarray(im.convert("RGBa"),dtype=np.int16)
            if j:
                count = int(np.any(np.abs(image-base)>8,axis=2).sum())
                counts[k][names[j-1]] = count
                label = f'关 {escape(names[j-1])}　{count} px'
            else:
                base = image
                label = '原样'
            lines.append(f'<figure><figcaption>{label}</figcaption><img src="{path.name}"></figure>')
        lines.append('</section>')
    if names:
        (out/"ablation.html").write_text("\n".join(lines),"utf8")
    return counts


def compare(a,b):
    if not a.get("controls") or a["controls"] != b["controls"]:
        raise ValueError("Input, camera, timing, library or measurement configuration differs")
    deltas = {}
    for name in a["controls"]["watch"]:
        diff = deltas[name] = {}
        for m,x in a["metrics"][name].items():
            y = b["metrics"][name][m]
            diff[m] = None if x is None or y is None else round(y["value"]-x["value"],6)
    return dict(peak_changes=deltas, before=a["issues"], after=b["issues"],
                same_frames=sorted(set(a["capture"]) & set(b["capture"])),
                changed_samples=a["sample_counts"]!=b["sample_counts"], decision="human review")


def gallery(video,take,folder,out):
    """Make the time quantization and every fall-back visible to a reviewer."""
    import cv2
    import shutil
    data = read(take)
    report = read(folder/"report.json")
    signature = hashlib.sha256(json.dumps(data["rows"],sort_keys=True,allow_nan=False).encode()).hexdigest()
    if signature != report["controls"]["input_sha256"] or sha(video)!=data["video_sha256"]:
        raise ValueError("The source clip or replay does not match the solved controls")
    if not report["capture"]:
        raise ValueError("Replay with --frames first")
    times = data["source_seconds"]
    pairs = []
    for k in report["capture"]:
        f = min(range(len(times)),key=lambda j: abs(times[j]-k/60))
        pairs.append(dict(source=f,replay=k,delta_ms=round((k/60-times[f])*1000,3),
                          review=f in data["review_frames"], clipped=f in data["clipped_frames"]))
    wanted = {item["source"] for item in pairs}
    cap = cv2.VideoCapture(str(video))
    try:
        for f in range(max(wanted)+1):
            ok,frame = cap.read()
            if not ok:
                raise ValueError(f"Missing source frame {f}")
            if f in wanted:
                (out/f"source{f}.png").write_bytes(cv2.imencode(".png",frame)[1].tobytes())
    finally:
        cap.release()
    html = ['<!doctype html><meta charset=utf-8><title>参考与回放</title>',
            '<style>body{max-width:1140px;background:#18232b;color:white;font:17px system-ui;margin:auto;padding:2%}',
            'section{display:flex;gap:1%}img{object-fit:contain;width:49%;background:#e3ebf5;max-height:650px}</style>',
            '<h1>原视频与模型回放</h1><p>左为原始帧，右为 60 Hz 回放。时间差按右减左计算。相机与构图未作空间配准。</p>']
    for row in pairs:
        f,k = row["source"],row["replay"]
        shutil.copyfile(folder/f"F{k:05d}.png",out/f"replay{k}.png")
        tags = ("　跟踪待查" if row["review"] else "") + ("　超出参数范围" if row["clipped"] else "")
        html.append(f'<h3>F{f}　{times[f]:.4f} s　/　F{k}　差 {row["delta_ms"]:+g} ms{tags}</h3>'
                    f'<section><img src="source{f}.png"><img src="replay{k}.png"></section>')
    (out/"index.html").write_text("\n".join(html),"utf8")
    return pairs
