"""Generate a continuous, input-only Cubism stress motion at 60 Hz."""

import json
import math
from math import pi, sin, cos
from pathlib import Path
import wave

import numpy as np

FPS = 60
STAGES = (("blink", 0, 180), ("turn", 180, 420), ("whip", 420, 1080), ("speech", 1080, 1680))
VOWELS = {"A": (0.95, 0.45), "E": (0.62, 0.65), "I": (0.34, 1.0), "U": (0.42, -0.45), "O": (0.82, -0.35)}
poses = json.loads(Path(__file__).with_name("stress_poses.json").read_text("utf8"))
guide, gaze = poses["turn"], poses["gaze"]


def sm(x):
    t = min(1.0, max(0.0, x))
    return t * t * (3 - 2 * t)


def curve(k, pts):
    i = next((i for i in range(1, len(pts)) if k <= pts[i][0]), len(pts) - 1)
    a, u = pts[i - 1]
    b, v = pts[i]
    return u + (v - u) * sm((k - a) / (b - a))


def pulse(k, start, up, hold, down):
    return sm((k - start) / up) * (1 - sm((k - start - up - hold) / down))


def lid(k, side):
    # Independent asymmetric lids, short double blinks, a partial hold and reverse winks.
    both = [
        (22, 4, 3, 10),
        (42, 3, 2, 8),
        (111, 5, 5, 12),
        (157, 8, 5, 16),
        (238, 4, 3, 9),
        (316, 4, 3, 8),
        (386, 5, 2, 10),
        (457, 4, 2, 10),
        (587, 3, 2, 9),
        (602, 4, 3, 9),
        (725, 5, 2, 10),
        (807, 4, 3, 9),
        (921, 4, 4, 11),
    ]
    singles = {
        "L": [(62, 5, 9, 11), (276, 5, 3, 9), (646, 5, 8, 13), (879, 3, 5, 12)],
        "R": [(85, 5, 8, 10), (345, 4, 4, 14), (521, 4, 7, 11), (829, 4, 6, 14)],
    }
    return 1 - max([pulse(k, *p) for p in both + singles[side]] + [0.65 * pulse(k, 130, 5, 10, 11)])


# Frame, head XYZ, body XYZ. A few long holds expose the secondary dynamics.
names = ["ParamAngleX", "ParamAngleY", "ParamAngleZ", "ParamBodyAngleX", "ParamBodyAngleY", "ParamBodyAngleZ"]


def axis(arr, i, k):
    return curve(k, [(row[0], row[i]) for row in arr])


def performance(frames):
    output = []
    for k in range(1021):
        t = k / 60
        part = frames[max(0, min(len(frames) - 1, k - 420))]
        x, y, z, bx, by, bz = [axis(guide, i, k) for i in range(1, 7)]
        gx, gy = (
            [axis(gaze, i, k) for i in [1, 2]]
            if k <= 177
            else [-0.019 * x + 0.115 * sin(4 * t), -0.014 * y + 0.09 * sin(6 * t)]
        )
        settle = 1 - sm((k - 955) / 42)
        gx *= settle
        gy *= settle
        m = part["ParamMouthOpenY"]
        f = part["ParamMouthForm"]
        u = part["ParamMouthX"]
        if k < 420:
            m = 0
            f = (
                0.14
                + 0.8 * pulse(k, 48, 15, 36, 14)
                - 0.62 * pulse(k, 236, 12, 20, 18)
                + 0.65 * pulse(k, 314, 14, 26, 18)
            )
            u = 0.25 * sin(6 * t) * pulse(k, 232, 16, 120, 22)
        else:
            u += 0.19 * sin(4 * t) * m
        smile = 0.78 * pulse(k, 50, 12, 39, 10) + 0.6 * pulse(k, 627, 20, 29, 20) + 0.8 * sm((k - 943) / 40)
        high = 0.48 * pulse(k, 24, 10, 18, 6) + 0.55 * pulse(k, 700, 20, 33, 20)
        row = dict(zip(names, [x, y, z, bx, by, bz]))
        row.update(
            ParamEyeLOpen=lid(k, "L"),
            ParamEyeROpen=lid(k, "R"),
            ParamEyeBallX=gx,
            ParamEyeBallY=gy,
            ParamEyeLSmile=smile,
            ParamEyeRSmile=smile,
            ParamBrowLY=high + 0.32 * sin(5 * t) * settle,
            ParamBrowRY=high - 0.32 * sin(5 * t) * settle,
            ParamCheekPuff=0.9 * pulse(k, 231, 9, 14, 18),
            ParamBreath=0.43 - 0.39 * cos(2 * pi * t / 2.9),
            ParamMouthOpenY=m,
            ParamMouthForm=f,
            ParamMouthX=u,
        )
        output.append({key: round(float(v), 6) for key, v in row.items()})
    return output


def whip(neutral):
    # Frame, head X Y Z, body X Y Z. Isolate the three axes and then combine.
    guide = poses["whip"]
    seq = []
    for k in range(661):
        row = neutral.copy()
        for j, s in enumerate(names, 1):
            row[s] = round(curve(k, [(r[0], r[j]) for r in guide]), 6)
        row["ParamBreath"] = round(0.13 - 0.11 * math.cos(k * math.pi / 90), 5)
        row["ParamEyeBallX"] = round(-0.009 * row["ParamAngleX"], 5)
        op = 1 - max(pulse(k, i, 4, 2, 9) for i in [34, 111, 218, 313, 360, 464, 532, 581])
        for s in "RL":
            row["ParamEye" + s + "Open"] = round(op, 5)
        seq.append(row)
    return seq


def amplitude(path):
    """Robust energy envelope. Silence never receives a synthetic minimum opening."""
    with wave.open(str(path), "rb") as f:
        if f.getsampwidth() != 2 or f.getnframes() > f.getframerate() * 10 or f.getframerate() < FPS:
            raise ValueError("Use a PCM16 WAV of at most 10 seconds")
        rate = f.getframerate()
        samples = np.frombuffer(f.readframes(f.getnframes()), "<i2").astype(float).reshape(-1, f.getnchannels())
    if not samples.size:
        raise ValueError("Empty speech file")
    power = np.mean((samples / 32768.0) ** 2, axis=1)
    window = max(1, int(rate * 0.025))
    rms = np.sqrt(
        [
            np.mean(power[max(0, i - window) : i + window]) if i < len(power) else 0.0
            for i in (np.arange(601) * rate // FPS)
        ]
    )
    high = max(0.002, float(np.percentile(rms, 95)))
    return np.clip((rms - 0.001) / high, 0.0, 1.0) ** 0.65


def speech(wav=None, cues=None):
    """Cues are [start, end, vowel] triples in seconds from the start of the speech section."""
    if cues is None:
        cues = (
            [[j * 0.9 + 0.12, j * 0.9 + 0.81, v] for j, v in enumerate("AEIUOAEIUO")]
            if not wav
            else [[0, 10, "A"]]
        )
    if not cues:
        raise ValueError("Supply at least one vowel cue")
    level = amplitude(wav) if wav else np.ones(601)
    op = np.zeros(601)
    form = np.zeros(601)
    end = 0.0
    for a, b, v in cues:
        if not end <= a < b <= 10 or v not in VOWELS:
            raise ValueError(f"Invalid or overlapping vowel cue: {(a, b, v)}")
        end = b
        start, stop = round(a * FPS), round(b * FPS)
        if start >= stop:
            raise ValueError("Cue is shorter than a frame")
        o, f = VOWELS[v]
        op[start:stop] = o
        form[start:stop] = f
    kernel = np.array([1, 2, 3, 2, 1]) / 9
    op = np.convolve(op * level, kernel, "same")
    form = np.convolve(form, kernel, "same")
    return [dict(ParamMouthOpenY=float(o), ParamMouthForm=float(f), ParamMouthX=0.0) for o, f in zip(op, form)]


def sequence(mouth=None):
    """Use pre-aligned samples when available. Only the three mouth channels are read."""
    if mouth is None:
        mouth = speech()
    if not 1 <= len(mouth) <= 601:
        raise ValueError("Expected 1 to 601 speech samples at 60 Hz")
    for frame in mouth:
        for channel in ("ParamMouthOpenY", "ParamMouthForm", "ParamMouthX"):
            if not isinstance(frame.get(channel), (int, float)) or not math.isfinite(frame[channel]):
                raise ValueError(f"Missing or invalid sample for {channel}")
    # Retain the final expression while easing short clips back to a closed mouth.
    if len(mouth) < 601:
        last = mouth[-1]
        mouth = mouth + [
            {
                **last,
                "ParamMouthOpenY": last["ParamMouthOpenY"] * (1 - sm(i / 4)),
                "ParamMouthX": last["ParamMouthX"] * (1 - sm(i / 4)),
            }
            for i in range(1, min(5, 602 - len(mouth)))
        ]
    a = performance(mouth)
    b = whip(a[0])
    # Preserve the original commands on both sides of the insert. Crossfade only at rest.
    inserts = []
    for j, row in enumerate(b[:-1]):
        u = sm(min(j / 16, (660 - j) / 28))
        boundary = a[419 if j < 16 else 420]
        inserts.append({k: round(v * u + boundary[k] * (1 - u), 6) for k, v in row.items()})
    return a[:420] + inserts + a[420:]


def fit(rows, limits, outputs=()):
    """Adapt to the actual parameter ranges, retaining timing and avoiding physics feedback."""
    selected = [k for k in rows[0] if k in limits and k not in outputs]
    if not selected:
        raise ValueError("No compatible input parameters")
    factors = {}
    for k in selected:
        low, high = limits[k]
        if not low <= 0 <= high:
            raise ValueError(f"Zero outside parameter range for {k}")
        values = [f[k] for f in rows]
        factors[k] = min(
            1.0, low / min(values) if min(values) < 0 else 1.0, high / max(values) if max(values) > 0 else 1.0
        )
    adapted = [{k: round(f[k] * factors[k], 6) for k in selected} for f in rows]
    return adapted, dict(
        omitted=sorted(set(rows[0]) - set(selected)), scaled={k: v for k, v in factors.items() if v < 1}
    )


def motion(rows):
    curves = []
    for pid in rows[0]:
        samples = [0, rows[0][pid]]
        for i, f in enumerate(rows[1:], 1):
            samples.extend([0, round(i / FPS, 7), f[pid]])
        curves.append(dict(Target="Parameter", Id=pid, Segments=samples))
    n = len(rows) - 1
    meta = dict(
        Duration=n / FPS,
        Fps=FPS,
        Loop=False,
        AreBeziersRestricted=True,
        CurveCount=len(curves),
        TotalSegmentCount=n * len(curves),
        TotalPointCount=(n + 1) * len(curves),
        UserDataCount=0,
        TotalUserDataSize=0,
        FadeInTime=0,
        FadeOutTime=0,
    )
    return dict(Version=3, Meta=meta, Curves=curves, UserData=[])
