"""Live2D production tools. Use python -m live_workflow or python autorig.py live."""
import argparse
import json
from pathlib import Path

from live_replay import read


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2)+"\n", "utf8")


def parser():
    ap = argparse.ArgumentParser(description=__doc__)
    commands = ap.add_subparsers(dest="cmd", required=True)
    def command(name, help_text, *, spec=True):
        p = commands.add_parser(name, help=help_text)
        if spec:
            p.add_argument("spec", type=Path)
        p.add_argument("--out", type=Path, required=True, help="Fresh output directory")
        return p
    p = commands.add_parser("rules", help="Search manual decisions and their counterexamples")
    p.add_argument("query", nargs="?", default="")
    p.add_argument("--limit", type=int, default=5)
    p.add_argument("--verdict")
    p.add_argument("--json", action="store_true")
    p = command("plan","Connect planned parts to trials and rollback conditions")
    p.add_argument("--layers", type=Path)
    p = command("inventory","Draft a semantic manifest from the entire PSD", spec=False)
    p.add_argument("--psd", required=True, type=Path)
    p = command("audit","Check every material and pair, including hidden layers")
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument("--psd", type=Path)
    source.add_argument("--parts", type=Path)
    p.add_argument("--cdi", type=Path)
    p.add_argument("--viewer", action="store_true", help="Include local isolated art for pair inspection")
    p = command("bind","Bind a prepared PSD with a mandatory semantic audit")
    p.add_argument("--psd", type=Path, required=True)
    for name in ("overrides","editor","ref","head-mode","flow"):
        p.add_argument("--"+name)
    command("attach","Transfer motion from a material triangle to a tapered child")
    p = command("solve","Estimate parameter inputs from a calibrated reference clip")
    p.add_argument("--video", required=True, type=Path)
    p = command("replay","Run the native model and measure a fixed input", spec=False)
    for name in ("spec","model","take","vendor"):
        p.add_argument("--"+name, type=Path, required=True)
    p.add_argument("--chrome", type=Path)
    p.add_argument("--frames", type=int, nargs="+", default=[])
    p.add_argument("--hide", nargs="+", default=[], help="Render each captured pose with one named part removed at a time")
    p.add_argument("--strict", action="store_true")
    p = command("compare","Compare two controlled replays", spec=False)
    p.add_argument("before", type=Path)
    p.add_argument("after", type=Path)
    p = command("gallery","Pair original video frames with the nearest replay samples", spec=False)
    for name in ("video","take","replay"):
        p.add_argument("--"+name, type=Path, required=True)
    return ap


def run(args):
    action = args.cmd
    if action == "rules":
        from live_rules import describe, search
        if args.limit < 1:
            raise ValueError("Use a positive result limit")
        rows = search(args.query, args.verdict)[:args.limit]
        print(json.dumps(rows, ensure_ascii=False, indent=2) if args.json else "\n\n".join(map(describe, rows)))
        return bool(rows)
    out = args.out
    if out.exists() and any(out.iterdir()):
        raise ValueError("Use an empty output directory")
    out.mkdir(parents=True, exist_ok=True)
    if action == "plan":
        from live_rules import plan, markdown
        result = plan(read(args.spec), read(args.layers) if args.layers else None)
        save(out/"plan.json", result)
        (out/"plan.md").write_text("\n".join(markdown(result))+"\n","utf8")
    elif action == "inventory":
        from semantic_audit import template
        save(out/"manifest.json", template(args.psd))
    elif action == "audit":
        from semantic_audit import audit
        result = audit(read(args.spec), psd=args.psd, parts=args.parts, cdi=args.cdi,
                       viewer=out if args.viewer else None)
        save(out/"semantic-audit.json", result)
        print("Parts", result["total"], "failed", len(result["failed"]), "review", len(result["review"]),
              "inventory gaps", len(result["inventory"]), "pair alerts", len(result["overlap"]["alerts"]))
        return result["passed"]
    elif action == "bind":
        import autorig
        argv = ["--psd",str(args.psd),"--out",str(out),"--semantic-manifest",str(args.spec)]
        for key in ("overrides","editor","ref","head_mode","flow"):
            value = getattr(args,key)
            if value:
                argv.extend(["--"+key.replace("_","-"),value])
        autorig.main(argv)
    elif action == "attach":
        from rig_lab.attach import attach
        result = attach(read(args.spec))
        save(out/"attachment.json", result)
        return result["passed"]
    elif action == "solve":
        from live_reference import solve
        from stress_motion import motion
        result = solve(args.video, read(args.spec))
        save(out/"reference.json", result)
        save(out/"solved.motion3.json", motion(result["rows"]))
        print(result["timebase"], result["source_frames"], "->", len(result["rows"]),
              "review",len(result["review_frames"]), "by point", result["review_by_point"],
              "outside range",len(result["clipped_frames"]), "anchor only",result["anchor_only"])
    elif action == "replay":
        from live_replay import replay
        result = replay(args,out)
        save(out/"report.json",result)
        print("Checks passed", result["passed"], "issues", len(result["issues"]))
        return result["passed"] or not args.strict
    elif action == "compare":
        from live_replay import compare
        save(out/"comparison.json",compare(read(args.before),read(args.after)))
    elif action == "gallery":
        from live_replay import gallery
        save(out/"pairs.json",gallery(args.video,args.take,args.replay,out))
    return True


def main(argv=None):
    ap = parser()
    args = ap.parse_args(argv)
    try:
        ok = run(args)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, ImportError) as exc:
        ap.error(str(exc))
    if not ok:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
