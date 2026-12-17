"""Run an offline part or motion experiment with a fresh output directory."""
import argparse
import json
from pathlib import Path

from . import fit, strand


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("task", choices=("sampling", "transfer", "bend", "contact", "pitch", "coverage", "review"))
    ap.add_argument("config", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--project", type=Path, help="bend: use an unkeyed mesh in a PSD2Live project")
    ap.add_argument("--model", type=Path, help="coverage: read UVs from an exported model3.json")
    ap.add_argument("--vendor", type=Path, help="Same Web libraries as preview.py")
    ap.add_argument("--chrome", type=Path)
    ap.add_argument("--tiles", action="store_true", help="sampling: write unpadded target-size RGBA parts")
    args = ap.parse_args()
    if args.tiles and args.task != "sampling":
        ap.error("--tiles is only valid for sampling")
    if args.project and args.task != "bend":
        ap.error("--project is only valid for bend")
    if (args.model or args.vendor or args.chrome) and not (
            args.task == "coverage" and args.model and args.vendor):
        ap.error("Live coverage requires both --model and --vendor")
    try:
        config = json.loads(args.config.read_text("utf-8-sig"))
        if args.out.exists():
            ap.error("Use a new --out directory")
        if args.task == "sampling":
            from .sampling import sampling
            if args.tiles:
                args.out.mkdir(parents=True)
            result = sampling(config, args.config.parent, args.out if args.tiles else None)
        elif args.task == "transfer":
            from .transfer import transfer
            result = transfer(config, args.config.parent)
        elif args.task == "bend":
            if args.project:
                args.out.mkdir(parents=True)
                result = strand.patch_project(args.project, config, args.out)
            else:
                result = strand.bend(config["mesh"], config)
        elif args.task == "coverage":
            from .coverage import audit
            result = audit(config, args.config.parent, args.model, args.vendor, args.chrome)
        elif args.task == "review":
            from .review import compare
            result = compare(config, args.config.parent)
        elif args.task == "pitch":
            result = fit.pitch(config)
        else:
            result = fit.contact(config)
        report = args.out / (args.task + ".json")
        rendered = json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False)
        args.out.mkdir(parents=True, exist_ok=True)
        with report.open("x", encoding="utf-8") as stream:
            stream.write(rendered + "\n")
        print(report)
        if result.get("passed") is False or result.get("mismatches"):
            raise SystemExit(1)
    except (ValueError, KeyError, TypeError, OSError, RuntimeError, ImportError) as exc:
        ap.error(str(exc))


if __name__ == "__main__":
    main()
