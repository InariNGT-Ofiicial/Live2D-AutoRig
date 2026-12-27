"""Sparse, labelled reference frames -> dense author controls. All timecodes are zero based."""
import hashlib
import math

import cv2 as cv
import numpy as np
from scipy.ndimage import gaussian_filter1d
from scipy.interpolate import PchipInterpolator


def parse_labels(spec):
    names = list(spec["ranges"])
    limits = np.asarray(list(spec["ranges"].values()), dtype=float)
    if (not names or limits.shape != (len(names), 2) or not np.isfinite(limits).all()
            or (limits[:, 0] >= limits[:, 1]).any()):
        raise ValueError("Declare each intended input and its [min,max] rig range")
    frames = spec["anchors"]
    ids = [row["frame"] for row in frames]
    if len(ids) < 2 or any(type(k) is not int for k in ids) or ids[0] != 0 or ids != sorted(set(ids)):
        raise ValueError("Mark at least the first and last frames, in strictly increasing order")
    if any(set(r["values"]) != set(names) for r in frames):
        raise ValueError("All anchors need exactly the declared input channels")
    values = np.asarray([[r["values"][n] for n in names] for r in frames], dtype=float)
    if not np.isfinite(values).all() or (values < limits[:, 0]).any() or (values > limits[:, 1]).any():
        raise ValueError("Anchor value outside the intended parameter range")
    points = np.asarray([r["points"] for r in frames], dtype=float)
    if points.ndim != 3 or not points.shape[1] or points.shape[2] != 2 or not np.isfinite(points).all():
        raise ValueError("Mark the same visible features in every anchor, in source-pixel [x,y]")
    fixed = spec.get("stabilizers", [])
    if (not isinstance(fixed, list) or any(type(i) is not int or i < 0 or i >= points.shape[1] for i in fixed)
            or len(set(fixed)) != len(fixed) or len(fixed) == points.shape[1]):
        raise ValueError("Stabilizers must leave at least one moving feature")
    return names, limits, ids, points, values, fixed


def walk(images, initial):
    pos = initial.astype(np.float32)
    out = [pos]
    ok = [np.ones(len(pos), bool)]
    for a, b in zip(images, images[1:]):
        q, good, _ = cv.calcOpticalFlowPyrLK(a, b, pos, None, winSize=(25, 25), maxLevel=3)
        valid = (good[:, 0] != 0) & np.isfinite(q).all(1) & (q >= 0).all(1) & (q < b.shape[::-1]).all(1)
        pos = np.where(valid[:, None], q, pos)
        out.append(pos)
        ok.append(ok[-1] & valid)
    return np.asarray(out, float), np.asarray(ok)


def segment(forward, backward, anchors, times, threshold):
    left, right = anchors
    f, a = forward
    b, c = backward
    b, c = b[::-1], c[::-1]
    t = ((times-times[0]) / (times[-1]-times[0]))[:, None, None]
    err = np.linalg.norm(f - b, axis=2)
    # A failed track cannot supply a displacement. Fall back to labelled interpolation.
    linear = (1-t)*left + t*right
    f += t*(right-f[-1])
    b += (1-t)*(left-b[0])
    w = np.where(a & c, 1 / (1 + (err / threshold)**2), 0)
    return linear + w[..., None]*((1-t)*f + t*b - linear), err, ~(a & c)


def track(video, keys, points, threshold, max_side=768):
    if not video.is_file():
        raise ValueError("Video must be a local file")
    cap = cv.VideoCapture(str(video))
    tracks, stamps = [], []
    try:
        fps = cap.get(cv.CAP_PROP_FPS)
        if not cap.isOpened() or not math.isfinite(fps) or fps <= 0:
            raise ValueError("Unreadable video or invalid frame rate")
        group = []
        for frame in range(keys[-1]+1):
            ok, image = cap.read()
            if not ok:
                raise ValueError(f"Missing source frame {frame}")
            h, w = image.shape[:2]
            if frame == 0:
                if (points < 0).any() or (points >= [w, h]).any():
                    raise ValueError("Anchor outside source frame")
                size = (w, h)
                scale = min(1., max_side/max(w, h))
                small = tuple(max(1, round(n*scale)) for n in size)
                ratio = np.asarray(small)/size
                scaled = points*ratio
            if size != (w, h):
                raise ValueError("Source dimensions changed")
            stamps.append(cap.get(cv.CAP_PROP_POS_MSEC)/1000.)
            gray = cv.cvtColor(image, cv.COLOR_BGR2GRAY)
            group.append(gray if scale == 1. else cv.resize(gray, small, interpolation=cv.INTER_AREA))
            if frame == keys[len(tracks)+1]:
                j = len(tracks)
                tracks.append((walk(group, scaled[j]), walk(group[::-1], scaled[j+1])))
                group = group[-1:]
        if cap.grab():
            raise ValueError("Unmarked tail. Add a measured last anchor or use a trimmed reference.")
    finally:
        cap.release()
    # A late invalid timestamp changes the clock for the entire clip. Keep
    # only the sparse tracks until we can blend every interval on that clock.
    times = np.array(stamps)
    measured = np.isfinite(times).all() and (np.diff(times) > 0).all()
    times = times-times[0] if measured else np.arange(len(stamps))/fps
    chunks, errs, missing = [], [], []
    for j, (forward, backward) in enumerate(tracks):
        interval = times[keys[j]:keys[j+1]+1]
        seq, err, bad = segment(forward, backward, scaled[j:j+2], interval, threshold*scale)
        start = int(j != 0)
        chunks.append(seq[start:]/ratio)
        errs.append(err[start:]/scale)
        missing.append(bad[start:])
    return times, fps, measured, np.vstack(chunks), np.vstack(errs), np.vstack(missing)


def fit_controls(times, tracked, keys, values, fixed, sigma):
    # Learn a joint, regularized image-space basis. Preserve labelled endpoints exactly.
    movement = tracked - tracked[0]
    if fixed:
        movement = movement - np.median(movement[:, fixed], axis=1, keepdims=True)
    features = np.delete(movement, fixed, axis=1).reshape(len(times), -1)
    anchors = features[keys]
    center = anchors.mean(0)
    z = anchors-center
    reg = max(1e-6, .002*np.sum(z*z))
    basis = np.linalg.solve(z.T@z + reg*np.eye(z.shape[1]), z.T@(values-values.mean(0)))
    solved = (features-center)@basis + values.mean(0)
    if sigma:
        solved = gaussian_filter1d(solved, sigma, axis=0, mode="nearest")
    residual = values-solved[keys]
    return solved+PchipInterpolator(times[keys], residual, axis=0)(times), np.linalg.matrix_rank(z)


def solve(video, spec):
    names, limits, keys, points, values, fixed = parse_labels(spec)
    threshold = float(spec.get("review_px", 6))
    sigma = float(spec.get("smoothing_frames", .7))
    if not (0 < threshold < math.inf and 0 <= sigma <= 8):
        raise ValueError("Use a positive review_px and 0..8 smoothing_frames")
    times, fps, pts, xy, errors, bad = track(video, keys, points, threshold)
    raw, rank = fit_controls(times, xy, keys, values, fixed, sigma)
    bounded = np.clip(raw, limits[:, 0], limits[:, 1])
    # Zero-based native indices are never replaced by a uniform-speed path.
    grid = np.arange(round(times[-1]*60)+1)/60
    if len(grid) < 2:
        raise ValueError("Motion is shorter than one 60 Hz interval")
    sample = PchipInterpolator(times, bounded, axis=0)(np.minimum(grid, times[-1]))
    as_rows = lambda a: [dict(zip(names, row)) for row in a.round(7).tolist()]
    warnings = np.flatnonzero((errors > threshold).any(1) | bad.any(1)).tolist()
    clipped = np.flatnonzero((np.abs(raw-bounded) > 1e-6).any(1)).tolist()
    with video.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    return dict(video_sha256=digest, fps=fps, timebase="pts" if pts else "fps",
                source_seconds=times.round(8).tolist(), source_frames=len(times), anchors=keys,
                source_inputs=as_rows(bounded), raw_inputs=as_rows(raw), basis_rank=int(rank),
                feature_xy=xy.round(3).tolist(), disagreement_px=errors.round(3).tolist(),
                lost=bad.tolist(), review_frames=warnings, clipped_frames=clipped,
                review_by_point=((errors > threshold) | bad).sum(axis=0).tolist(),
                anchor_only=bool(rank == 0), source_at_60hz=np.interp(grid, times, np.arange(len(times))).round(5).tolist(),
                rows=as_rows(sample))
