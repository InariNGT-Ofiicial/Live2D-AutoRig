"""Read-only A/B inventory. A human reviewer decides what to keep."""

from hashlib import file_digest
from pathlib import Path


def fingerprint(root, name):
    path = Path(name)
    if path.is_absolute() or path.drive:
        raise ValueError("Use paths relative to the review file")
    with (root / path).open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def compare(spec, root):
    """Flag drift of controls. Different binaries alone do not prove a visual change."""
    if not spec["pairs"] or not spec["question"].strip():
        raise ValueError("Name a question and at least one file pair")
    rows = {}
    for role, pair in spec["pairs"].items():
        a, b = pair["files"]
        rule = pair["expect"]
        if rule not in ("fixed", "changed", "inspect"):
            raise ValueError(f"{role}: expected fixed, changed or inspect")
        left, right = fingerprint(root, a), fingerprint(root, b)
        same = left == right
        ok = rule == "inspect" or same == (rule == "fixed")
        rows[role] = dict(expect=rule, baseline=left, candidate=right, identical=same, matched=ok)
    mismatches = [name for name, row in rows.items() if not row["matched"]]
    return dict(question=spec["question"], labels=spec["labels"], pairs=rows,
                mismatches=mismatches, review=spec["review"], decision=None)
