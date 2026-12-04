#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""趋势分析：推荐节奏、评分演化、关键词簇演化、回音壁检测。

数据源：data/papers.jsonl
输出：reports/trend/trend_latest.md（可用 --out 指定路径，也可 --date 生成日期版本）

用法
    python scripts/trend.py                       # 生成 reports/trend/trend_latest.md
    python scripts/trend.py --include-sample      # 含 0806 模板样例
    python scripts/trend.py --top 15              # 高分榜条数
"""
import argparse
import os
import re
import sys
from collections import Counter, defaultdict
from datetime import date

sys.path.insert(0, os.path.dirname(__file__))

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

from store import ROOT, load_papers  # noqa: E402

TREND_DIR = os.path.join(ROOT, "reports", "trend")
CLUSTER_ZH = {
    "magnetic_tactile": "磁触觉感知",
    "dexterous_hand": "灵巧手与机器人手指",
    "sensor_array": "传感器阵列与电子皮肤",
    "tactile_deep_learning": "触觉深度学习",
    "magnetic_modeling": "磁场建模与仿真",
    "hand_control": "灵巧手控制与抓取",
    "sensor_calibration": "传感器标定/噪声/域自适应",
    "novel_tactile": "新型触觉感知范式",
}
DIMS = [("relevance", "相关度 REL"), ("innovation", "创新启发 INN"),
        ("experiment_generation", "实验生成 EG"), ("reproducibility", "可复现 REP"),
        ("practicality", "实用性 PRA"), ("engineering_feasibility", "工程可行 ENG")]


def _bigrams(text: str) -> set:
    t = re.sub(r"[^a-z0-9]", "", (text or "").lower())
    return {t[i:i + 2] for i in range(len(t) - 1)}


def _jaccard(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    u = len(a | b)
    return len(a & b) / u if u else 0.0


def avg(vals) -> str:
    vals = [v for v in vals if isinstance(v, (int, float))]
    return f"{sum(vals)/len(vals):.2f}" if vals else "—"


def main():
    ap = argparse.ArgumentParser(description="生成趋势分析报告")
    ap.add_argument("--out", default=None, help="输出路径，默认 reports/trend/trend_latest.md")
    ap.add_argument("--include-sample", action="store_true", help="包含 0806 模板样例")
    ap.add_argument("--top", type=int, default=10, help="高分榜条数")
    args = ap.parse_args()

    recs = load_papers()
    if not args.include_sample:
        recs = [r for r in recs if not r.get("is_sample")]
    if not recs:
        print("data/papers.jsonl 为空，请先运行 backfill_jsonl.py 或 daily_rec.py")
        return 1

    recs.sort(key=lambda r: r.get("date") or "")
    dates = sorted({r.get("date") for r in recs if r.get("date")})
    months = sorted({d[:7] for d in dates})

    by_month = defaultdict(list)
    for r in recs:
        if r.get("date"):
            by_month[r["date"][:7]].append(r)

    lines = ["# 论文推荐趋势分析", "",
             f"> 数据范围：{dates[0]} — {dates[-1]}　推荐日：{len(dates)}　论文：{len(recs)} 篇",
             f"> 生成时间：{date.today().isoformat()}　数据源：data/papers.jsonl", ""]

    # 一、推荐节奏
    lines += ["## 一、推荐节奏", "", "| 月份 | 推荐日 | 篇数 | 日均篇数 | 均分 |", "|---|---|:--:|:--:|:--:|"]
    for m in months:
        rs = by_month[m]
        days = len({r.get("date") for r in rs})
        totals = [r.get("score_total") for r in rs if isinstance(r.get("score_total"), (int, float))]
        avg_total = f"{sum(totals)/len(totals):.0f}" if totals else "—"
        lines.append(f"| {m} | {days} | {len(rs)} | {len(rs)/days:.1f} | {avg_total} |")
    lines.append("")

    # 二、评分演化
    lines += ["## 二、评分维度演化（按月均值）", "",
              "| 月份 | " + " | ".join(zh for _, zh in DIMS) + " |",
              "|---|" + "|".join([":--:"] * len(DIMS)) + "|"]
    for m in months:
        rs = by_month[m]
        cells = []
        for key, _zh in DIMS:
            vals = [(r.get("scores") or {}).get(key) for r in rs]
            cells.append(avg(vals))
        lines.append(f"| {m} | " + " | ".join(cells) + " |")
    lines.append("")

    # 三、关键词簇演化
    cluster_by_month = defaultdict(Counter)
    total_clusters = Counter()
    for r in recs:
        if not r.get("date"):
            continue
        for cid in (r.get("cluster_ids") or []):
            cluster_by_month[r["date"][:7]][cid] += 1
            total_clusters[cid] += 1
    if total_clusters:
        top_clusters = [c for c, _ in total_clusters.most_common(8)]
        lines += ["## 三、关键词簇演化（篇次）", "",
                  "| 关键词簇 | " + " | ".join(months) + " | 合计 |",
                  "|---|" + "|".join([":--:"] * (len(months) + 1)) + "|"]
        for cid in top_clusters:
            cells = [str(cluster_by_month[m].get(cid, 0)) for m in months]
            lines.append(f"| {CLUSTER_ZH.get(cid, cid)} | " + " | ".join(cells) +
                         f" | {total_clusters[cid]} |")
    else:
        lines += ["## 三、关键词簇演化", "", "_暂无簇命中数据。_", ""]
    lines.append("")

    # 四、来源与行动项
    src_counter = Counter(r.get("source") or "未知" for r in recs)
    lines += ["## 四、来源与行动项分布", "", "**来源**", "", "| 来源 | 篇数 |", "|---|---|"]
    for k, v in src_counter.most_common():
        lines.append(f"| {k} | {v} |")
    lines.append("")

    act_counter = Counter()
    for r in recs:
        act = r.get("action") or {}
        if act.get("checked") and act.get("label"):
            act_counter[f"{act.get('emoji','')} {act['label']}"] += 1
        else:
            act_counter["未标注"] += 1
    lines += ["**下一步行动**", "", "| 行动 | 篇数 |", "|---|---|"]
    for k, v in act_counter.most_common():
        lines.append(f"| {k} | {v} |")
    lines.append("")

    # 五、高分榜
    scored = [r for r in recs if isinstance(r.get("score_total"), (int, float))]
    lines += [f"## 五、高分榜 Top{args.top}", "",
              "| # | 日期 | 论文 | 总分 | EG | INN |", "|:--:|---|---|:--:|:--:|:--:|"]
    for i, r in enumerate(sorted(scored, key=lambda x: -x["score_total"])[:args.top], 1):
        s = r.get("scores") or {}
        title = (r.get("title") or "")[:58]
        lines.append(f"| {i} | {r.get('date','')} | {title} | {int(r['score_total'])} | "
                     f"{s.get('experiment_generation','?')} | {s.get('innovation','?')} |")
    lines.append("")

    # 六、回音壁检测
    lines += ["## 六、回音壁检测（标题高度相似）", ""]
    dup_pairs = []
    for i in range(len(recs)):
        for j in range(i + 1, len(recs)):
            a, b = recs[i], recs[j]
            if (a.get("date") or "")[:7] != (b.get("date") or "")[:7]:
                continue
            sim = _jaccard(_bigrams(a.get("title", "")), _bigrams(b.get("title", "")))
            if sim > 0.30:
                dup_pairs.append((sim, a, b))
    if dup_pairs:
        lines += ["| 相似度 | 论文 A | 论文 B |", "|:--:|---|---|"]
        for sim, a, b in sorted(dup_pairs, key=lambda x: -x[0])[:10]:
            lines.append(f"| {sim:.2f} | {(a.get('title','')[:45])}（{a.get('date','')}） | "
                         f"{(b.get('title','')[:45])}（{b.get('date','')}） |")
    else:
        lines.append("_未发现同月内标题高度相似（Jaccard > 0.30）的重复推荐。_")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("_由 scripts/trend.py 自动生成。引用网络图见 citation_graph.md。_")

    out = args.out or os.path.join(TREND_DIR, "trend_latest.md")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    print(f"已写入 {os.path.relpath(out, ROOT)}（{len(lines)} 行，基于 {len(recs)} 条记录）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
