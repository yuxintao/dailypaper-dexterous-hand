#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""引用网络图。

数据源：data/papers.jsonl 中每条记录的 ref_enrich（由 daily_rec.py Phase 4.5 抓取）。

产物
    reports/trend/citation_graph.md   —— 含 Mermaid 图（GitHub 可直接渲染）
    reports/trend/citation_graph.dot  —— Graphviz DOT（本地 `dot -Tpng` 可出图）

降级策略
    ref_enrich 需要 daily_rec 跑过若干轮后才会积累。当前若为 0 条，
    脚本会改为输出「关键词簇共现图」（基于 cluster_ids，同一篇命中的簇之间连边），
    保证任何阶段都有可用产物，并明确标注数据来源与缺口。

用法
    python scripts/citation_graph.py
    python scripts/citation_graph.py --min-shared 2   # 共现图的最小共现次数
"""
import argparse
import os
import sys
from collections import Counter, defaultdict
from datetime import date

sys.path.insert(0, os.path.dirname(__file__))

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

from store import ROOT, load_papers, normalize_title  # noqa: E402

TREND_DIR = os.path.join(ROOT, "reports", "trend")
CLUSTER_ZH = {
    "magnetic_tactile": "磁触觉",
    "dexterous_hand": "灵巧手",
    "sensor_array": "传感器阵列",
    "tactile_deep_learning": "触觉深度学习",
    "magnetic_modeling": "磁场建模",
    "hand_control": "手控抓取",
    "sensor_calibration": "标定/噪声",
    "novel_tactile": "新型范式",
}


def node_id(title: str) -> str:
    key = normalize_title(title)[:12]
    return ("n_" + key) if key else "n_unknown"


def esc(s: str, limit: int = 40) -> str:
    s = (s or "").replace("\"", "'").replace("\n", " ")
    return s if len(s) <= limit else s[:limit] + "…"


def build_citation_edges(recs: list):
    """基于 ref_enrich 建边：A 的 references 命中 B 的标题 → A -> B。"""
    title_map = {normalize_title(r.get("title", "")): r for r in recs}
    edges = []
    for r in recs:
        en = r.get("ref_enrich") or {}
        for ref in (en.get("references") or []):
            rt = normalize_title(ref.get("title", ""))
            if rt and rt in title_map and rt != normalize_title(r.get("title", "")):
                edges.append((r, title_map[rt], "cites"))
        for cit in (en.get("citations") or []):
            ct = normalize_title(cit.get("title", ""))
            if ct and ct in title_map and ct != normalize_title(r.get("title", "")):
                edges.append((title_map[ct], r, "cites"))
    # 去重
    seen = set()
    uniq = []
    for a, b, kind in edges:
        k = (normalize_title(a.get("title", "")), normalize_title(b.get("title", "")))
        if k in seen:
            continue
        seen.add(k)
        uniq.append((a, b, kind))
    return uniq


def build_cluster_edges(recs: list, min_shared: int = 1):
    """簇共现：同一篇命中的簇两两连边，权重为共现次数。"""
    pair = Counter()
    for r in recs:
        ids = sorted(set(r.get("cluster_ids") or []))
        for i in range(len(ids)):
            for j in range(i + 1, len(ids)):
                pair[(ids[i], ids[j])] += 1
    return [(a, b, n) for (a, b), n in pair.items() if n >= min_shared]


def render_mermaid_citations(edges, nodes) -> list:
    lines = ["```mermaid", "graph LR"]
    for r in nodes:
        lines.append(f'  {node_id(r.get("title",""))}["{esc(r.get("title",""), 34)}"]')
    for a, b, _k in edges:
        lines.append(f'  {node_id(a.get("title",""))} --> {node_id(b.get("title",""))}')
    lines.append("```")
    return lines


def render_dot_citations(edges, nodes) -> list:
    lines = ["digraph citations {", "  rankdir=LR;",
             '  node [shape=box, fontname="Microsoft YaHei", fontsize=10];']
    for r in nodes:
        lines.append(f'  {node_id(r.get("title",""))} [label="{esc(r.get("title",""), 40)}"];')
    for a, b, _k in edges:
        lines.append(f'  {node_id(a.get("title",""))} -> {node_id(b.get("title",""))};')
    lines.append("}")
    return lines


def render_cluster_mermaid(edges) -> list:
    lines = ["```mermaid", "graph LR"]
    for a, b, n in edges:
        label = f"{n}" if n > 1 else ""
        arrow = f"-- {label} -->" if label else "---"
        lines.append(f'  {a}["{CLUSTER_ZH.get(a,a)}"] {arrow} {b}["{CLUSTER_ZH.get(b,b)}"]')
    lines.append("```")
    return lines


def main():
    ap = argparse.ArgumentParser(description="生成引用网络图")
    ap.add_argument("--min-shared", type=int, default=1, help="簇共现图的最小共现次数")
    ap.add_argument("--include-sample", action="store_true")
    args = ap.parse_args()

    recs = load_papers()
    if not args.include_sample:
        recs = [r for r in recs if not r.get("is_sample")]

    os.makedirs(TREND_DIR, exist_ok=True)
    md_path = os.path.join(TREND_DIR, "citation_graph.md")
    dot_path = os.path.join(TREND_DIR, "citation_graph.dot")

    enriched = [r for r in recs if (r.get("ref_enrich") or {}).get("references")
                or (r.get("ref_enrich") or {}).get("citations")]
    edges = build_citation_edges(recs)
    nodes = sorted({normalize_title(r.get("title", "")): r for r in recs}.values(),
                   key=lambda r: r.get("date") or "")

    lines = ["# 引用网络图", "",
             f"> 生成时间：{date.today().isoformat()}　数据源：data/papers.jsonl",
             f"> 记录数：{len(recs)}　含引用字段（ref_enrich）：{len(enriched)}　引用边：{len(edges)}", ""]

    if edges:
        lines += ["## 一、引用关系图（Mermaid）", ""] + render_mermaid_citations(edges, nodes) + [""]
        with open(dot_path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(render_dot_citations(edges, nodes)) + "\n")
        lines += [f"## 二、Graphviz DOT", "",
                  f"已输出 `{os.path.relpath(dot_path, ROOT)}`，本地可用 "
                  f"`dot -Tpng -o graph.png {os.path.basename(dot_path)}` 渲染。", ""]
    else:
        lines += ["## 一、引用关系图", "",
                  "> ⚠ 当前 jsonl 中尚无 `ref_enrich` 数据。引用字段由 `daily_rec.py` 的 "
                  "Phase 4.5 在每日运行时抓取，需累积若干轮后本图才会出现引用边。", ""]

    c_edges = build_cluster_edges(recs, args.min_shared)
    lines += ["## 三、关键词簇共现图（引用数据不足时的兜底视图）", ""]
    if c_edges:
        lines += render_cluster_mermaid(sorted(c_edges, key=lambda x: -x[2])[:40]) + [""]
        lines += ["| 簇 A | 簇 B | 共现篇次 |", "|---|---|:--:|"]
        for a, b, n in sorted(c_edges, key=lambda x: -x[2]):
            lines.append(f"| {CLUSTER_ZH.get(a,a)} | {CLUSTER_ZH.get(b,b)} | {n} |")
    else:
        lines += ["_暂无簇共现数据。_", ""]
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("_由 scripts/citation_graph.py 自动生成。_")

    with open(md_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    print(f"已写入 {os.path.relpath(md_path, ROOT)}（引用边 {len(edges)}，簇共现边 {len(c_edges)}）")
    if edges:
        print(f"已写入 {os.path.relpath(dot_path, ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
