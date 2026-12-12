"""Compare two local stress runs of the same character under identical inputs."""

import argparse
from pathlib import Path

from stress import read, write, failed
from stress_motion import STAGES


def observations(frames, key, start, stop):
    by_id = {}
    for k in range(start, stop):
        for label in frames[k][key]:
            by_id.setdefault(label, set()).add(k)
    return by_id


def differences(before, after):
    result = {}
    for label in sorted(before.keys() | after.keys()):
        a, b = before.get(label, set()), after.get(label, set())
        result[label] = dict(before=len(a), after=len(b), added=sorted(b - a), cleared=sorted(a - b))
    return result


def compare(before, after):
    a, b = [read(folder / "report.json") for folder in (before, after)]
    if "stages" not in a or "stages" not in b:
        raise ValueError("Comparison requires two measured replays")
    for key in ("fps", "schedule", "canvas", "mapping", "tracked_hair"):
        if a[key] != b[key]:
            raise ValueError("Mismatched replay setting: " + key)
    if read(before / "stress.motion3.json") != read(after / "stress.motion3.json"):
        raise ValueError("The applied motion differs. Check parameter ranges and speech inputs.")
    old, new = [read(folder / "samples.json")["frames"] for folder in (before, after)]
    if len(old) != STAGES[-1][2] or len(new) != len(old):
        raise ValueError("Incomplete replay")
    stages = {}
    for name, start, end in STAGES:
        stats = {
            key: differences(observations(old, key, start, end), observations(new, key, start, end))
            for key in ("bad", "flips", "limits")
        }
        stats["hair_px"] = {}
        for i, group in enumerate(a["tracked_hair"]):

            def sample(rows):
                values = [row["dx"][i] for row in rows[start:end]]
                return dict(peak_abs=max(map(abs, values)), end_signed=values[-1])

            stats["hair_px"][group] = dict(before=sample(old), after=sample(new))
        stats["seams"] = []
        for i, section in enumerate(a["mapping"].get("seams", [])):

            def issues(rows):
                gaps = {k: rows[k]["gaps"][i] for k in range(start, end)}
                return {
                    "missing": {k for k, v in gaps.items() if v is None},
                    "separated": {k for k, v in gaps.items() if v is not None and v > 0},
                }

            stats["seams"].append(dict(section=section, changes=differences(issues(old), issues(new))))
        stages[name] = stats

    def summary(report):
        return dict(physics_sha256=report.get("physics_sha256"), strict_pass=not failed(report["stages"]))

    return dict(before=summary(a), after=summary(b), stages=stages)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("before", type=Path)
    ap.add_argument("after", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    if args.out.exists():
        ap.error("Use a new JSON file")
    result = compare(args.before, args.after)
    args.out.parent.mkdir(exist_ok=True, parents=True)
    write(args.out, result)
    print(args.out)
