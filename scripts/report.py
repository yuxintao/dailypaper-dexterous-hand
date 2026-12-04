#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""周报 / 月报生成。

数据来源：data/papers.jsonl（唯一机读源，由 daily_rec.py 落盘、backfill_jsonl.py 回填）。
输出：reports/weekly/{year}-W{week}.md、reports/monthly/{year}-{month}.md

用法
    python scripts/report.py --week              # 生成本周（ISO 周）周报
    python scripts/report.py --week 2026-W41     # 指定周
    python scripts/report.py --month             # 生成本月月报
    python scripts/report.py --month 2026-09     # 指定月
    python scripts/report.py --all               # 生成全部周 + 全部月
    python scripts/report.py --all --dry-run     # 只打印将生成的产物，不写盘
"""
import argparse
import json
import os
import sys
from collections import Counter, defaultdict
from datetime import date, datetime

sys.path.insert(0, os.path.dirname(__file__))

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

from store import ROOT, load_papers  # noqa: E402

REPORTS_DIR = os.path.join(ROOT, "reports")
WEEKLY_DIR = os.path.join(REPORTS_DIR, "weekly")
MONTHLY_DIR = os.path.join(REPORTS_DIR, "monthly")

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
ACTION_ORDER = ["🟢", "🟡", "🔵", "⚪"]


def parse_date(s: str):
    try:
        return date.fromisoformat(s)
    except (TypeError, ValueError):
        return None


def week_key(d: date) -> str:
    iso = d.isocalendar()
    return f"{iso[0]}-W{iso[1]:02d}"


def month_key(d: date) -> str:
    return f"{d.year}-{d.month:02d}"


def link_of(rec: dict) -> str:
    arxiv = rec.get("arxiv_id") or ""
    return f"https://arxiv.org/abs/{arxiv}" if arxiv else ""


def md_link(rec: dict, limit: int = 62) -> str:
    title = (rec.get("title") or "").strip()
    short = title if len(title) <= limit else title[:limit] + "…"
    url = link_of(rec)
    return f"[{short}]({url})" if url else short


def stat_scores(records: list, key: str) -> dict:
    vals = []
    for r in records:
        s = (r.get("scores") or {}).get(key)
        if isinstance(s, (int, float)):
            vals.append(s)
    if not vals:
        return {"n": 0, "avg": None, "max": None, "min": None}
    return {"n": len(vals), "avg": round(sum(vals) / len(vals), 2),
            "max": max(vals), "min": min(vals)}


def render_paper_table(records: list) -> list:
    lines = [
        "| 日期 | 论文 | 总分 | TL | REL | INN | EG | REP | PRA | ENG | 行动项 |",
        "|---|---|:--:|:--:|:--:|:--:|:--:|:--:|:--:|:--:|---|",
    ]
    for r in sorted(records, key=lambda x: (x.get("date") or "", -(x.get("score_total") or 0))):
        s = r.get("scores") or {}
        act = r.get("action") or {}
        act_txt = act.get("emoji", "") + (act.get("label") or "") if act.get("checked") else "—"

        def cell(v):
            return "?" if v is None else str(v)

        lines.append(
            f"| {r.get('date','')} | {md_link(r)} | "
            f"{'?' if r.get('score_total') is None else int(r.get('score_total'))} | "
            f"{cell(s.get('timeliness'))} | {cell(s.get('relevance'))} | {cell(s.get('innovation'))} | "
            f"{cell(s.get('experiment_generation'))} | {cell(s.get('reproducibility'))} | "
            f"{cell(s.get('practicality'))} | {cell(s.get('engineering_feasibility'))} | {act_txt} |"
        )
    return lines


def render_cluster_section(records: list) -> list:
    counter = Counter()
    for r in records:
        for cid in (r.get("cluster_ids") or []):
            counter[cid] += 1
    if not counter:
        return ["_本期无关键词簇命中数据（多为早期笔记，未落盘簇信息）。_", ""]
    lines = ["| 关键词簇 | 篇次 |", "|---|---|"]
    for cid, n in counter.most_common():
        lines.append(f"| {CLUSTER_ZH.get(cid, cid)}（`{cid}`） | {n} |")
    lines.append("")
    return lines


def render_action_section(records: list) -> list:
    counter = Counter()
    for r in records:
        act = r.get("action") or {}
        if act.get("checked") and act.get("emoji"):
            counter[act["emoji"] + " " + (act.get("label") or "")] += 1
        else:
            counter["未标注"] += 1
    lines = ["| 下一步行动 | 篇数 |", "|---|---|"]
    for k, v in counter.most_common():
        lines.append(f"| {k} | {v} |")
    lines.append("")
    return lines


def render_highlights(records: list, top: int = 3) -> list:
    scored = [r for r in records if r.get("score_total") is not None]
    if not scored:
        return ["_本期无评分数据（早期笔记尚未引入评分体系）。_", ""]
    lines = []
    for r in sorted(scored, key=lambda x: -(x.get("score_total") or 0))[:top]:
        lines.append(f"### {r.get('title','')}")
        lines.append("")
        meta = [f"日期：{r.get('date','')}"]
        if r.get("score_total") is not None:
            meta.append(f"总分：{int(r['score_total'])}")
        if r.get("arxiv_id"):
            meta.append(f"arXiv：{r['arxiv_id']}")
        if r.get("cluster_ids"):
            meta.append("簇：" + "、".join(CLUSTER_ZH.get(c, c) for c in r["cluster_ids"]))
        lines.append("> " + " ｜ ".join(meta))
        lines.append("")
        if r.get("recommend_reason"):
            lines.append(f"- **推荐理由**：{r['recommend_reason']}")
        if r.get("choice_reason"):
            lines.append(f"- **选择理由**：{r['choice_reason']}")
        act = r.get("action") or {}
        if act.get("checked"):
            lines.append(f"- **下一步行动**：{act.get('emoji','')} {act.get('label','')}")
        lines.append("")
    return lines


def render_index(records: list) -> str:
    """papers/INDEX.md 总索引（knowledge_graph.yml 已规划该路径）。"""
    by_month = defaultdict(list)
    for r in records:
        if r.get("date"):
            by_month[r["date"][:7]].append(r)

    lines = ["# 论文推荐总索引", "",
             f"> 共 {len(records)} 篇，覆盖 {len(by_month)} 个月　"
             f"生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}", "",
             "> 图例：日期 ｜ 下一步行动 ｜ 总分 ｜ 标题（arXiv 可点）", ""]
    for m in sorted(by_month):
        rs = by_month[m]
        lines += [f"## {m}（{len(rs)} 篇）", ""]
        for r in sorted(rs, key=lambda x: x.get("date", "")):
            act = r.get("action") or {}
            tag = act.get("emoji", "") if act.get("checked") else "—"
            total = r.get("score_total")
            score = f"{int(total)}" if isinstance(total, (int, float)) else "—"
            lines.append(f"- {r.get('date','')} ｜ {tag} ｜ {score} ｜ {md_link(r, 90)}")
        lines.append("")
    lines += ["---", "", "_由 scripts/report.py --index 自动生成，数据源 data/papers.jsonl。_"]
    return "\n".join(lines) + "\n"


def render_weekly(key: str, records: list) -> str:
    dates = sorted({r.get("date") for r in records if r.get("date")})
    lines = [f"# 周报 {key}", "",
             f"> 统计区间：{dates[0]} — {dates[-1]}（{len(dates)} 个推荐日，共 {len(records)} 篇）",
             f"> 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}",
             ""]
    lines += ["## 一、本周推荐清单", ""] + render_paper_table(records) + [""]
    lines += ["## 二、关键词簇分布", ""] + render_cluster_section(records)
    lines += ["## 三、下一步行动分布", ""] + render_action_section(records)

    lines += ["## 四、评分概览", "", "| 维度 | 样本数 | 均值 | 最高 | 最低 |", "|---|---|:--:|:--:|:--:|"]
    for key2, zh in [("innovation", "创新启发 INN"), ("experiment_generation", "实验生成 EG"),
                     ("reproducibility", "可复现 REP"), ("practicality", "实用性 PRA"),
                     ("engineering_feasibility", "工程可行 ENG"), ("relevance", "相关度 REL")]:
        st = stat_scores(records, key2)
        if st["n"] == 0:
            lines.append(f"| {zh} | 0 | — | — | — |")
        else:
            lines.append(f"| {zh} | {st['n']} | {st['avg']} | {st['max']} | {st['min']} |")
    lines.append("")

    lines += ["## 五、本周亮点", ""] + render_highlights(records)
    lines.append("---")
    lines.append("")
    lines.append("_由 scripts/report.py 自动生成，数据源 data/papers.jsonl。_")
    return "\n".join(lines) + "\n"


def render_monthly(key: str, records: list) -> str:
    by_week = defaultdict(list)
    for r in records:
        d = parse_date(r.get("date", ""))
        if d:
            by_week[week_key(d)].append(r)

    lines = [f"# 月报 {key}", "",
             f"> 统计区间：{key}（{len(by_week)} 个周，共 {len(records)} 篇）",
             f"> 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}", ""]

    lines += ["## 一、各周分布", "", "| ISO 周 | 推荐日 | 篇数 | 均分 |", "|---|---|:--:|:--:|"]
    for wk in sorted(by_week):
        rs = by_week[wk]
        days = len({r.get("date") for r in rs})
        totals = [r.get("score_total") for r in rs if r.get("score_total") is not None]
        avg = f"{sum(totals)/len(totals):.0f}" if totals else "—"
        lines.append(f"| {wk} | {days} | {len(rs)} | {avg} |")
    lines.append("")

    lines += ["## 二、本月推荐清单", ""] + render_paper_table(records) + [""]
    lines += ["## 三、关键词簇分布", ""] + render_cluster_section(records)
    lines += ["## 四、下一步行动分布", ""] + render_action_section(records)
    lines += ["## 五、本月亮点", ""] + render_highlights(records, top=5)
    lines.append("---")
    lines.append("")
    lines.append("_由 scripts/report.py 自动生成，数据源 data/papers.jsonl。_")
    return "\n".join(lines) + "\n"


def write_file(path: str, content: str, dry_run: bool) -> bool:
    if dry_run:
        print(f"  [dry-run] 将写入 {os.path.relpath(path, ROOT)}（{len(content)} 字符）")
        return False
    os.makedirs(os.path.dirname(path), exist_ok=True)
    existed = os.path.exists(path)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(content)
    print(f"  {'覆盖' if existed else '新增'} {os.path.relpath(path, ROOT)}（{len(content)} 字符）")
    return True


def main():
    ap = argparse.ArgumentParser(description="生成周报 / 月报")
    ap.add_argument("--week", nargs="?", const="current", default=None,
                    help="生成周报，可指定 2026-W41")
    ap.add_argument("--month", nargs="?", const="current", default=None,
                    help="生成月报，可指定 2026-09")
    ap.add_argument("--all", action="store_true", help="生成全部周 + 全部月")
    ap.add_argument("--index", action="store_true", help="生成 papers/INDEX.md 总索引")
    ap.add_argument("--include-sample", action="store_true",
                    help="包含 0806 首日模板样例（默认排除）")
    ap.add_argument("--dry-run", action="store_true", help="只打印不写盘")
    args = ap.parse_args()

    if not (args.week or args.month or args.all or args.index):
        args.week = "current"
        args.month = "current"

    recs = load_papers()
    if not args.include_sample:
        recs = [r for r in recs if not r.get("is_sample")]
    if not recs:
        # 无数据不算错误（CI 首次运行时 jsonl 可能还没入库），明确提示后正常退出
        print("[WARN] data/papers.jsonl 为空或不存在，未生成任何报告。"
              "请先运行 scripts/backfill_jsonl.py 或 scripts/daily_rec.py。")
        return 0

    parsed = []
    bad = 0
    for r in recs:
        d = parse_date(r.get("date", ""))
        if not d:
            bad += 1
            continue
        r["_d"] = d
        parsed.append(r)
    if bad:
        print(f"  [WARN] {bad} 条记录日期无法解析，已跳过")

    by_week = defaultdict(list)
    by_month = defaultdict(list)
    for r in parsed:
        by_week[week_key(r["_d"])].append(r)
        by_month[month_key(r["_d"])].append(r)

    targets = []
    if args.week:
        if args.week == "current":
            targets.append(("week", week_key(date.today()), by_week.get(week_key(date.today()), [])))
        else:
            targets.append(("week", args.week, by_week.get(args.week, [])))
    if args.month:
        if args.month == "current":
            mk = month_key(date.today())
            targets.append(("month", mk, by_month.get(mk, [])))
        else:
            targets.append(("month", args.month, by_month.get(args.month, [])))
    if args.all:
        for wk in sorted(by_week):
            targets.append(("week", wk, by_week[wk]))
        for mk in sorted(by_month):
            targets.append(("month", mk, by_month[mk]))

    if args.index:
        write_file(os.path.join(ROOT, "papers", "INDEX.md"),
                   render_index(parsed), args.dry_run)

    print(f"可生成：周报 {len(by_week)} 份（{', '.join(sorted(by_week))}）　"
          f"月报 {len(by_month)} 份（{', '.join(sorted(by_month))}）")
    print(f"本次目标：{len(targets)} 份\n")

    empty = 0
    for kind, key, rs in targets:
        if not rs:
            print(f"  [SKIP] {kind} {key} 无记录")
            empty += 1
            continue
        if kind == "week":
            content = render_weekly(key, rs)
            path = os.path.join(WEEKLY_DIR, f"{key}.md")
        else:
            content = render_monthly(key, rs)
            path = os.path.join(MONTHLY_DIR, f"{key}.md")
        write_file(path, content, args.dry_run)

    print(f"\n完成：{len(targets) - empty} 份，跳过 {empty} 份（无数据）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
