"""Use field notes for diagnosis and plan a role-specific round of trials."""
from collections import Counter
import json
from pathlib import Path
import re

LIBRARY = Path(__file__).resolve().parent / "examples/live/decisions.json"
ALIASES = {
    "簪下": [46, 41, 26], "发根": [46, 45, 4], "发片": [40, 43, 57],
    "远眼": [10, 47], "后脑": [41, 12], "下颌": [11, 12, 48],
    "耳朵": [1, 39, 44], "侧发": [1, 6, 44], "睫毛": [10, 50],
    "果冻眼": [14, 49], "嘴型": [18, 19, 20, 52], "口型": [18, 19, 20, 52],
    "回弹": [7, 37, 43, 53], "跳变": [40, 45], "衣角": [32, 33],
    "袖子": [30, 56], "裙摆": [32, 33], "脚底": [31], "流苏": [33, 54],
    "透明度": [2, 24, 40, 45], "露缝": [3, 41, 46, 57], "转头": [9, 10, 40, 47],
    "挂点": [16, 26, 54], "布点": [6, 26, 56], "换手": [30, 42],
}


def library():
    return json.loads(LIBRARY.read_text("utf8"))


def cases():
    return json.loads(LIBRARY.with_name("cases.json").read_text("utf8"))


def search(text="", verdict=None):
    tokens = re.findall(r"[\w]+", text.lower())
    def rank(row):
        if verdict and verdict != row["verdict"]:
            return 0
        score = 0
        fields = [row[k].lower() for k in ("focus", "symptom", "topic", "action", "countercheck", "finding")]
        fields.append(" ".join(s for t in row.get("trials",[]) for s in t["parts"]).lower())
        for token in tokens:
            if token.isdecimal():
                if row["id"] != int(token):
                    return 0
                score += 100
                continue
            score += sum(w for w, f in zip((8, 6, 3, 2, 2, 3, 6), fields) if token in f)
            if "stage" in row and any(w in token for w in fields[0].split()):
                score += 16
            for keyword, ids in ALIASES.items():
                if keyword in token and row["id"] in ids:
                    score += 12-ids.index(row["id"])
        return score if tokens else 1
    scored = [(rank(row), row) for row in library()+cases()]
    return [row for score, row in sorted(scored, key=lambda item: -item[0]) if score]


def describe(row):
    if "stage" in row:
        return (f"#{row['id']} {row['symptom']}  [{row['stage']} · {row['verdict']}]\n"
                f"{row['action']}\n反查　{row['countercheck']}\n记录　{row['finding']}")
    source = row["source"]
    ref = f"https://www.bilibili.com/video/{source['bv']}/?p={source['part']}"
    links = "  ".join(f"{t:g}s {ref}&t={int(t)}" for t in source["seconds"])
    return (f"#{row['id']:02d} {row['symptom']}  [{row['verdict']}]\n"
            f"{row['action']}\n反查　{row['countercheck']}\n试模　{row['finding']}\n{links}")


def plan(spec, layers=None):
    route = spec["binding"]
    if route not in ("video", "standard", "existing"):
        raise ValueError("binding must be video, standard or existing")
    if not spec["framing"].strip() or not spec["parts"]:
        raise ValueError("Give a framing and the actual parts involved")
    parts = spec["parts"]
    rules = {r["id"]: r for r in library()+cases()}
    inventory = {}
    if layers is not None:
        for layer in layers["layers"]:
            name = layer["name"]
            if name in inventory:
                raise ValueError(f"Duplicate planned layer: {name}")
            inventory[name] = layer
    checks, gaps = [], []
    for name, part in parts.items():
        if not name.strip() or not all(part[k].strip() for k in ("motion", "root", "exposes", "rollback")):
            raise ValueError(f"{name}: incomplete material ownership")
        ids = part["rules"]
        if not ids or any(type(i) is not int or i not in rules for i in ids):
            raise ValueError(f"{name}: unknown or missing decision")
        if layers is not None and name not in inventory:
            raise ValueError(f"Missing planned layer: {name}")
        checks.append(dict(part=name, **{k:part[k] for k in ("motion","root","exposes","rollback")},
                           check=[{k:rules[i][k] for k in ("id","symptom","action","countercheck","verdict","finding")}
                                  for i in ids]))
    for name, layer in inventory.items():
        anchors = layer.get("integrity", {}).get("anchors", {})
        if len({tuple(v) for v in anchors.values()}) < 2:
            gaps.append(name)
    steps = ["选择原画与适用机位", "标注轮廓、遮挡和补画", "逐件检查并独立回拼"]
    steps.append({"video":"用视频轨迹替代常规绑定阶段，审查原时间轴与超限帧",
                  "standard":"按分层方案常规绑定", "existing":"从现有模型启动同帧回放"}[route])
    steps += ["固定输入和机位，单变量试验", "合并后复测，保留或撤回", "按用途记录人工结论与未测项"]
    return dict(framing=spec["framing"], binding=route, stages=steps, trials=checks,
                inventory_size=len(inventory) if layers is not None else None,
                review_missing_anchors=gaps if layers is not None else None,
                verdicts=dict(Counter(c["verdict"] for t in checks for c in t["check"])),
                art_review="requires human decision")


def markdown(report):
    yield "# " + report["framing"] + " · 制作与回放计划"
    for i, stage in enumerate(report["stages"], 1):
        yield f"{i}. {stage}"
    gaps = report["review_missing_anchors"]
    yield "\n材料锚点待查　" + ("未提供分层计划" if gaps is None else "、".join(gaps) or "无缺项，仍需看实际图层")
    for t in report["trials"]:
        yield f"\n## {t['part']}　{t['motion']}\n"
        yield f"挂点　{t['root']}。移开后检查　{t['exposes']}。撤回条件　{t['rollback']}。\n"
        for c in t["check"]:
            yield f"- #{c['id']:02d} {c['symptom']}　{c['action']} 反查　{c['countercheck']} 旧试验（{c['verdict']}）　{c['finding']}"
        yield "\n待填写　基线 / 变量 / 驱动与帧号 / 观察 / 去留 / 适用范围"
