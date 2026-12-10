"""Inspect PSD layers, the sidecar and an optional neutral reference.

Pixel comparison and the amplified difference image were inspired by live2d-forge.
"""

from pathlib import Path
import argparse
import json
import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageOps
from psd_tools import PSDImage

SWAP_ONLY_LAYERS = {"smile_lash-l", "smile_lash-r"}


def run_qa_gate(psd_path: Path, out_dir: Path, ref_path: Path | None = None, mae_limit: float = 8.0) -> dict:
    if ref_path is not None and not ref_path.is_file():
        raise FileNotFoundError(ref_path)
    out_dir.mkdir(parents=True, exist_ok=True)
    doc = PSDImage.open(psd_path)
    W, H = doc.size

    layer_names = [l.name for l in doc]
    has_lip_closed = "lip_closed" in layer_names

    rest_comp = Image.new("RGBA", (W, H), (226, 230, 236, 255))
    owners = np.zeros((H, W), dtype=np.int32) if ref_path else None
    layer_reports = []
    unnamed_count = 0
    total_debris = 0

    for l in doc:
        name = l.name
        if not name or name.strip().lower() == "layer":
            unnamed_count += 1
        canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        comp = l.composite().convert("RGBA")
        canvas.paste(comp, (l.left, l.top))
        arr = np.array(canvas)
        alpha_mask = (arr[:, :, 3] > 24).astype(np.uint8)
        px_count = int(alpha_mask.sum())

        # Count isolated tiny debris islands (< 25 px) when main object > 500 px
        num_labels, _, stats, _ = cv2.connectedComponentsWithStats(alpha_mask, connectivity=8)
        debris_islands = 0
        if px_count > 500 and num_labels > 2:
            for lbl_id in range(1, num_labels):
                if stats[lbl_id, cv2.CC_STAT_AREA] < 25:
                    debris_islands += 1
        total_debris += debris_islands

        layer_reports.append(
            {
                "name": name,
                "bbox": [int(l.left), int(l.top), int(l.right), int(l.bottom)],
                "pixels": px_count,
                "debris_islands_lt25px": debris_islands,
            }
        )

        skip_rest = (name in SWAP_ONLY_LAYERS) or (has_lip_closed and name == "mouth")
        if not skip_rest:
            rest_comp.alpha_composite(canvas)
            if owners is not None:
                owners[alpha_mask != 0] = len(layer_reports)

    rest_rgb = rest_comp.convert("RGB")
    rest_rgb.save(out_dir / "QA_rest_composite.png")

    # Compute 5x amplified difference heatmap against reference if provided (else self-consistency check)
    diff_metrics = {}
    if ref_path and ref_path.is_file():
        with Image.open(ref_path) as original:
            ref_im = ImageOps.exif_transpose(original).convert("RGBA")
        if ref_im.size != (W, H):
            ref_im = ref_im.resize((W, H), Image.Resampling.LANCZOS)
        ref_bg = Image.new("RGBA", (W, H), (226, 230, 236, 255))
        ref_bg.alpha_composite(ref_im)
        ref_rgb = ref_bg.convert("RGB")

        a = np.array(ref_rgb, dtype=np.float32)
        b = np.array(rest_rgb, dtype=np.float32)
        diff = np.abs(a - b)
        diff_max = diff.max(axis=2)
        mae = float(diff.mean())
        p99 = float(np.percentile(diff_max, 99))
        pct_le8 = float((diff_max <= 8.0).mean() * 100.0)
        diff_metrics = {
            "ref_file": str(ref_path),
            "global_mae": round(mae, 3),
            "p99_max_channel_diff": round(p99, 2),
            "pct_pixels_le8": round(pct_le8, 2),
            "mae_gate_passed": mae <= mae_limit,
        }
        # Rank visible regions, not entire bounding boxes. A high regional error
        # is a review hint: the missing or displaced part may be a neighbour.
        ids = owners.ravel()
        counts = np.bincount(ids, minlength=len(layer_reports) + 1)
        totals = np.bincount(ids, weights=diff.mean(axis=2).ravel(), minlength=len(counts))
        regions = []
        for idx, layer in enumerate(layer_reports, 1):
            if counts[idx]:
                regions.append({"name": layer["name"], "visible_pixels": int(counts[idx]),
                                "mae": round(float(totals[idx] / counts[idx]), 3)})
        diff_metrics["visible_regions"] = sorted(regions, key=lambda row: -row["mae"])
        diff_metrics["unassigned_pixels"] = int(counts[0])
        diff_metrics["unassigned_mae"] = round(float(totals[0] / counts[0]), 3) if counts[0] else None
        review = [row for row in diff_metrics["visible_regions"] if row["mae"] > mae_limit]
        if review:
            print("Review local differences: " + ", ".join(f"{r['name']} ({r['mae']})" for r in review[:5]))

        # Build 5x amplified JET heatmap + 3-panel visual QA sheet
        amp = np.clip(diff_max * 5.0, 0, 255).astype(np.uint8)
        heat_bgr = cv2.applyColorMap(amp, cv2.COLORMAP_INFERNO)
        heat_rgb = Image.fromarray(cv2.cvtColor(heat_bgr, cv2.COLOR_BGR2RGB))

        tile = 340
        plate = Image.new("RGB", (tile * 3, tile + 32), (242, 240, 235))
        plate.paste(ref_rgb.resize((tile, tile), Image.Resampling.LANCZOS), (0, 0))
        plate.paste(rest_rgb.resize((tile, tile), Image.Resampling.LANCZOS), (tile, 0))
        plate.paste(heat_rgb.resize((tile, tile), Image.Resampling.LANCZOS), (tile * 2, 0))
        draw = ImageDraw.Draw(plate)
        draw.text((8, tile + 8), "Reference", fill=(30, 30, 30))
        draw.text((tile + 8, tile + 8), f"PSD Rest ({len(layer_reports)} layers)", fill=(30, 30, 30))
        draw.text(
            (tile * 2 + 8, tile + 8), f"5x Diff Heatmap (MAE={mae:.2f}, <=8:{pct_le8:.1f}%)", fill=(30, 30, 30)
        )
        plate.save(out_dir / "QA_5x_diff_heatmap.jpg", quality=93)

    companion_json = psd_path.parent / (psd_path.name + ".json")
    has_json = companion_json.is_file()
    sidecar = json.loads(companion_json.read_text(encoding="utf-8-sig")) if has_json else {}
    missing = sorted(set(layer_names) - set(sidecar.get("parts", {})))
    duplicates = sorted({n for n in layer_names if layer_names.count(n) > 1})
    dimensions_ok = sidecar.get("frame_size") == [W, H]

    passed = (
        bool(layer_reports)
        and all(layer["pixels"] > 0 for layer in layer_reports)
        and unnamed_count == 0
        and has_json
        and dimensions_ok
        and not missing
        and not duplicates
        and diff_metrics.get("mae_gate_passed", True)
    )
    report = {
        "psd": str(psd_path),
        "canvas_size": [W, H],
        "layer_count": len(layer_reports),
        "unnamed_layers": unnamed_count,
        "has_companion_json": has_json,
        "missing_part_metadata": missing,
        "duplicate_names": duplicates,
        "matching_canvas_size": dimensions_ok,
        "total_debris_islands_lt25px": total_debris,
        "diff_metrics": diff_metrics,
        "gate_passed": passed,
        "layers": layer_reports,
    }
    (out_dir / "QA_gate_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"QA Gate [{psd_path.name}]: passed={passed}, layers={len(layer_reports)}, "
          f"debris={total_debris}, MAE={diff_metrics.get('global_mae', 'not compared')}")
    return report


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--psd", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--ref", type=Path, default=None)
    ap.add_argument("--mae-limit", type=float, default=8.0)
    args = ap.parse_args()
    rep = run_qa_gate(args.psd, args.out, args.ref, args.mae_limit)
    if not rep["gate_passed"]:
        raise SystemExit(2)
