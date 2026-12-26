"""Publish only authored decisions and public source locators from the local study database."""
import argparse
import json
from pathlib import Path
import re
import sqlite3


def source(bv, part, times=()):
    if not re.fullmatch(r"BV[0-9a-zA-Z]{10}", bv) or int(part) < 1:
        raise ValueError(f"Invalid Bilibili locator {bv}, P{part}")
    return dict(bv=bv, part=int(part), seconds=list(times))


def distill(db):
    result = []
    for i, topic, symptom, action, alternate in db.execute("SELECT * FROM 准则 ORDER BY 序号"):
        focus, status, first, second, note, bv, part = db.execute("""
            SELECT 看点题.看点,判断,片段甲,片段乙,题解,BV,P FROM 转头题解 AS 看点题
            JOIN 看片 ON 主片=编号 WHERE 序号=?""", (i,)).fetchone()
        refs = [source(b, p) for b, p in db.execute("""
            SELECT BV,P FROM 对读 INNER JOIN 看片 USING(编号)
            WHERE 序号=? ORDER BY 编号""", (i,))]
        tests = []
        for key, change, layers, same, frame, x, y, way, px in db.execute("""
            SELECT t.试验号,改动,部件,端点均无差异,峰值帧,X,Y,方向,像素
            FROM 转头试验 t JOIN 转头采样 s ON t.试验号=s.试验号 AND t.峰值帧=s.帧
            WHERE t.序号=? ORDER BY t.试验号""", (i,)):
            tests.append(dict(id=key, change=change, parts=layers.split(","),
                              endpoints_equal=bool(same), peak_frame=frame, x=x, y=y,
                              direction=way, changed_pixels=px))
        if not tests or not refs:
            raise ValueError(f"Rule {i} has missing evidence")
        result.append(dict(id=i, topic=topic, focus=focus, symptom=symptom, action=action,
                           countercheck=alternate, verdict=status, finding=note,
                           source=source(bv, part, [first, second]), related=refs, trials=tests))
    if not result or len({r["id"] for r in result}) != len(result):
        raise ValueError("Empty or duplicate decisions")
    return result


def url(ref):
    return f"https://www.bilibili.com/video/{ref['bv']}/?p={ref['part']}"


def book(rows):
    yield "# 直播模型的手工审美判断库\n"
    yield ("[工作流](live.md) · [机器可读原表](../examples/live/decisions.json) · "
           "[版本与取舍](live-history.md)\n")
    yield ("每条先给症状和可逆试验，再列反查方法。题解基于八千代 S26 的独立试件，"
           "只适用于当时的角度、图层与取景。状态描述这次试验，不代表对教程或作者的评分。"
           "坐标左右以观众为准，X、Y 是模型参数。主片的两个时间点用于回看，可能属于不同操作。"
           "题解和操作建议是研究者的归纳，原作者没有为这些改法背书。\n")
    yield ("**找问题**　[耳前遮挡](#r01) · [远眼](#r10) · [下颌与低头](#r12) · "
           "[元音](#r20) · [拆件](#r23) · [站姿](#r31) · [换向](#r40) · "
           "[刘海接缝](#r57)\n")
    for r in rows:
        ref = r['source']
        links = " · ".join(f"[{t:g} 秒]({url(ref)}&t={int(t)})" for t in ref["seconds"])
        yield f'<a id="r{r["id"]:02d}"></a>\n'
        yield f'### {r["id"]:02d}　{r["symptom"]}\n'
        yield f'{r["action"]}\n'
        yield f'**反查**　{r["countercheck"]}\n'
        yield f'**{r["verdict"]}**　{r["finding"]}\n'
        yield f'{r["topic"]} / {r["focus"]}　{links}\n'


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("database", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    with sqlite3.connect(args.database.resolve().as_uri() + "?mode=ro", uri=True) as db:
        records = distill(db)
    args.out.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(records, ensure_ascii=False, allow_nan=False, indent=2)
    if re.search(r"(?i)([a-z]:[/\\]|file:|/users/|cookie|token=|vd_source|session_id)", payload):
        raise ValueError("Unexpected local or private identifier, review the source.")
    for name, text in [("decisions.json", payload), ("decisions.md", "\n".join(book(records)))]:
        with (args.out / name).open("x", encoding="utf8", newline="\n") as stream:
            stream.write(text.rstrip() + "\n")
    print(len(records), "rules;", sum(len(r["trials"]) for r in records), "trials")
