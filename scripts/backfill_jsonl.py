#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把历史每日笔记 papers/**/*.md 回填成结构化 data/papers.jsonl。

用途
    daily_rec.py 从本轮开始会直接落盘 jsonl；本脚本负责把 2026-08 ~ 至今的
    历史笔记一次性补进同一个 jsonl，让 report / trend 立刻有完整数据可用。

兼容三个格式世代（实测结论）
    gen0_template : 0806.md —— 无评分明细、无自动评分、无 arXiv 行、无作者行
    gen1_early    : 0807/0810/0811 —— 无评分明细、无自动评分，arXiv 行在标题之后
    gen2_current  : 其余 —— 有评分明细 + 自动评分，arXiv 行在标题之前

用法
    python scripts/backfill_jsonl.py                  # 增量追加（按 date+title 去重）
    python scripts/backfill_jsonl.py --rebuild        # 全量重建（先备份 jsonl 为 .bak）
    python scripts/backfill_jsonl.py --include-backup # 连 MMDD_backup_HHMM.md 一起解析
    python scripts/backfill_jsonl.py --dry-run        # 只统计，不写文件
"""
import argparse
import os
import re
import sys

sys.path.insert(0, os.path.dirname(__file__))

# Windows 控制台默认 GBK，强制 UTF-8，避免 ⭐/🟢 等字符导致 print 崩溃
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

from clusters import cluster_ids_of, count_cluster_hits          # noqa: E402
from store import (ROOT, JSONL_PATH, append_dedup, rewrite_all,  # noqa: E402
                   normalize_title, load_papers)

PAPERS_DIR = os.path.join(ROOT, "papers")

# ---- 行级正则（逐字符对齐现有笔记格式） ----
RE_H1 = re.compile(r"^# (.+)$")
RE_DATE_LINE = re.compile(r"^> 推荐日期：(\S+) \| 来源：(\S+) \| 引用数：(.*)$")
RE_ARXIV = re.compile(r"^> 📄 arXiv: \[([^\]]+)\]\(([^)]*)\)")
RE_REASON = re.compile(r"^> 推荐理由：(.*)$")
RE_ACTION = re.compile(r"^-\s*\[([ xX])\]\s*(🟢|🟡|🔵|⚪)\s*(.+)$")
RE_CHOICE = re.compile(r"^\*\*选择理由\*\*：(.*)$")
RE_AUTHOR = re.compile(r"^\*作者:\s*(.*?)\s*\|\s*发表:\s*(.*?)\s*\|\s*(.*?)\s*\*$")
RE_AUTOSCORE = re.compile(
    r"^\|\s*(innovation|experiment_generation|reproducibility|practicality|engineering_feasibility)\s*\|"
    r"\s*(\d+)\s*\|\s*(.*?)\s*\|\s*$")

ACTION_LABELS = {
    "🟢": "在我们的数据上复现",
    "🟡": "提取方法融入现有pipeline",
    "🔵": "作为related work记录",
    "⚪": "暂不跟进",
}

SCORE_DIMS = ["timeliness", "relevance", "innovation", "experiment_generation",
              "reproducibility", "practicality", "engineering_feasibility"]


def _to_int(v):
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return None


def parse_rank_row(line: str):
    """解析评分明细的数据行，返回 dict 或 None（表头/分隔行返回 None）。"""
    s = line.strip()
    if not s.startswith("|"):
        return None
    cells = [c.strip() for c in s.strip("|").split("|")]
    if len(cells) < 11:
        return None
    head = cells[0]
    if head in ("#", "---", "") or head.startswith("---"):
        return None
    m = re.fullmatch(r"(⭐)?(\d+)", head)
    if not m:
        return None
    dims = cells[3:11]
    return {
        "selected": bool(m.group(1)),
        "rank": int(m.group(2)),
        "title45": cells[1],
        "total": _to_int(cells[2]),
        "dims": [_to_int(x) for x in dims],
    }


def detect_generation(rank_rows: list, has_autoscore: bool) -> str:
    if rank_rows and has_autoscore:
        return "gen2_current"
    if has_autoscore:
        return "gen2_current"
    return "gen1_early" if rank_rows else "gen1_early"


def parse_note(path: str, rel_path: str, date_str: str) -> list:
    """解析单个笔记文件，返回记录列表。"""
    with open(path, "r", encoding="utf-8") as fh:
        lines = fh.read().split("\n")

    # 先扫一遍：评分明细表 + 是否含自动评分
    rank_rows = []
    in_rank_table = False
    has_autoscore = False
    for line in lines:
        if line.startswith("## 评分明细"):
            in_rank_table = True
            continue
        if in_rank_table:
            row = parse_rank_row(line)
            if row:
                rank_rows.append(row)
            elif line.startswith("---") or line.startswith("> 评分维度"):
                in_rank_table = False
        if line.startswith("## 自动评分"):
            has_autoscore = True

    # 0806.md 是首日模板样例（尾部标注"样本格式 / 实际运行后将替换为真实推荐"），
    # 其论文并非真实推荐结果，单独标记，供下游统计时排除。
    is_sample = any(("样本格式" in l or "首日初始化" in l) for l in lines)
    if is_sample:
        generation = "gen0_template"
    elif rank_rows or has_autoscore:
        generation = "gen2_current"
    else:
        generation = "gen1_early"

    # 先建立 arXiv 行 → 标题行的绑定。两种排版都要兼容：
    #   Gen-2：`> 📄 arXiv` 在标题「之前」（📄 → 空行 → # Title → 推荐日期）
    #   Gen-1：`> 📄 arXiv` 在标题「之后」（# Title → 空行 → 📄 → 推荐日期紧贴）
    # 旧实现把区块内任意位置的 📄 都归给当前区块，导致 Gen-2 下串到上一篇。
    h1_positions = [i for i, l in enumerate(lines)
                    if RE_H1.match(l) and "每日论文推荐" not in l]
    h1_set = set(h1_positions)
    arxiv_bind = {}
    bound_arxiv_lines = set()   # 已绑定到某个标题的 📄 行号，供兜底时排除
    for i, l in enumerate(lines):
        m_arx = RE_ARXIV.match(l.strip())
        if not m_arx:
            continue
        target = None
        for j in range(i + 1, min(i + 4, len(lines))):  # 之后 1-3 行内出现标题 → Gen-2
            if j in h1_set:
                target = j
                break
        if target is None:                                # 否则归给前一个标题 → Gen-1
            prev = [h for h in h1_positions if h < i]
            target = prev[-1] if prev else None
        if target is not None and target not in arxiv_bind:
            arxiv_bind[target] = m_arx.group(1)
            bound_arxiv_lines.add(i)

    # 再按 H1 切分区块
    blocks = []
    cur = None
    for i, line in enumerate(lines):
        m = RE_H1.match(line)
        if m:
            title = m.group(1).strip()
            if "每日论文推荐" in title:
                continue
            title = re.sub(r"^\[样例\]\s*", "", title)
            cur = {"title": title, "lines": [], "arxiv": arxiv_bind.get(i, ""), "start": i}
            blocks.append(cur)
            continue
        if cur is not None:
            cur["lines"].append(line)

    records = []
    for blk in blocks:
        title = blk["title"]
        arxiv_id, source, citation_count = blk.get("arxiv", ""), "", None
        reason, choice_reason = "", ""
        action_emoji, action_label, action_checked = "", "", False
        llm_scores = {}
        authors, venue, year = [], "", None
        rank = None
        selected = True
        total = None
        dims = None
        diversity_penalty = None

        for _ln, line in enumerate(blk["lines"], start=blk.get("start", 0) + 1):
            m = RE_DATE_LINE.match(line.strip())
            if m:
                source = m.group(2)
                citation_count = _to_int(m.group(3))
                continue
            m = RE_ARXIV.match(line.strip())
            if m:
                # 仅当该 📄 行没有被绑定到任何标题时才兜底，否则会误取下一篇的 arXiv
                if not arxiv_id and _ln not in bound_arxiv_lines:
                    arxiv_id = m.group(1)
                continue
            m = RE_REASON.match(line.strip())
            if m:
                reason = m.group(1).strip()
                continue
            m = RE_AUTOSCORE.match(line.strip())
            if m:
                llm_scores[m.group(1)] = int(m.group(2))
                continue
            m = RE_ACTION.match(line.strip())
            if m:
                if m.group(1).lower() == "x":
                    action_checked = True
                    action_emoji = m.group(2)
                    action_label = ACTION_LABELS.get(m.group(2), m.group(3).strip())
                continue
            m = RE_CHOICE.match(line.strip())
            if m:
                choice_reason = m.group(1).strip()
                continue
            m = RE_AUTHOR.match(line.strip())
            if m:
                authors = [a.strip() for a in m.group(1).split(",") if a.strip()]
                year = _to_int(m.group(2))
                venue = m.group(3).strip()
                continue

        # 与评分明细行对齐（表格标题是 title[:45]，正文标题不截断）
        selected_source = "default_all"
        if rank_rows:
            key = title[:45]
            hit = None
            for row in rank_rows:
                if row["title45"] and (row["title45"] == key or row["title45"] in title):
                    hit = row
                    break
            if hit:
                selected = hit["selected"]
                selected_source = "rank_table"
                rank = hit["rank"]
                total = hit["total"]
                dims = hit["dims"]
                diversity_penalty = dims[7] if dims and len(dims) == 8 else None

        scores = {d: None for d in SCORE_DIMS}
        if dims and len(dims) == 8:
            for i, d in enumerate(SCORE_DIMS[:7]):
                scores[d] = dims[i]
            diversity_penalty = dims[7]

        # 簇命中：历史笔记没有摘要，只能用标题 + 推荐理由近似
        probe = {"title": title, "abstract": reason}
        cluster_ids = cluster_ids_of(probe)

        records.append({
            "date": date_str,
            "title": title,
            "title_key": normalize_title(title),
            "arxiv_id": arxiv_id,
            "doi": "",
            "paper_id": "",
            "source": source,
            "venue": venue,
            "year": year,
            "authors": authors,
            "citation_count": citation_count,
            "selected": selected,
            "selected_source": selected_source,
            "is_sample": is_sample,
            "rank": rank,
            "score_total": total,
            "scores": scores,
            "diversity_penalty": diversity_penalty,
            "llm_scores": {k: llm_scores.get(k) for k in
                           ("innovation", "experiment_generation", "reproducibility",
                            "practicality", "engineering_feasibility")},
            "is_patent": False,
            "cluster_hits": count_cluster_hits(probe),
            "cluster_ids": cluster_ids,
            "cluster_basis": "title+reason",
            "search_round": None,
            "pdf_path": "",
            "ref_enrich": None,
            "note_file": rel_path.replace("\\", "/"),
            "note_generation": generation,
            "recommend_reason": reason,
            "action": {"emoji": action_emoji, "label": action_label, "checked": action_checked},
            "choice_reason": choice_reason,
            "origin": "backfill",
        })
    return records


def iter_note_files(include_backup: bool = False):
    """遍历 papers/**/MMDD.md（按路径排序），返回 (path, rel, date_str)。"""
    for root, _dirs, files in os.walk(PAPERS_DIR):
        for fname in sorted(files):
            if not fname.endswith(".md") or not fname[:1].isdigit():
                continue
            if "_backup_" in fname and not include_backup:
                continue
            stem = fname[:-3]
            if "_backup_" in stem:
                stem = stem.split("_backup_")[0]
            if len(stem) != 4 or not stem.isdigit():
                continue
            grand = os.path.basename(os.path.dirname(root))  # 年目录
            try:
                import datetime as _dt
                _dt.date(int(grand), int(stem[:2]), int(stem[2:]))  # 月/日合法性校验
            except Exception:
                continue
            path = os.path.join(root, fname)
            rel = os.path.relpath(path, ROOT)
            yield path, rel, f"{grand}-{stem[:2]}-{stem[2:]}"  # YYYY-MM-DD


def main():
    ap = argparse.ArgumentParser(description="回填历史笔记到 data/papers.jsonl")
    ap.add_argument("--rebuild", action="store_true", help="全量重建（先备份原 jsonl）")
    ap.add_argument("--include-backup", action="store_true", help="同时解析 MMDD_backup_HHMM.md")
    ap.add_argument("--dry-run", action="store_true", help="只统计不写文件")
    args = ap.parse_args()

    files = list(iter_note_files(args.include_backup))
    if not files:
        print(f"未找到笔记文件：{PAPERS_DIR}")
        return 1

    all_records = []
    per_file = []
    for path, rel, date_str in files:
        recs = parse_note(path, rel, date_str)
        per_file.append((rel, len(recs)))
        all_records.extend(recs)

    total = len(all_records)
    selected_n = sum(1 for r in all_records if r["selected"])
    gen_counter = {}
    no_arxiv = sum(1 for r in all_records if not r["arxiv_id"])
    no_scores = sum(1 for r in all_records if r["score_total"] is None)
    for r in all_records:
        gen_counter[r["note_generation"]] = gen_counter.get(r["note_generation"], 0) + 1

    print(f"扫描笔记文件：{len(files)} 个，解析出论文记录：{total} 条")
    print(f"  入选（⭐）：{selected_n}　无 arXiv ID：{no_arxiv}　无总分：{no_scores}")
    print(f"  格式世代分布：{gen_counter}")
    empty = [rel for rel, n in per_file if n == 0]
    if empty:
        print(f"  ⚠ 未解析出任何区块的文件（{len(empty)} 个）：")
        for rel in empty[:10]:
            print(f"     - {rel}")

    if args.dry_run:
        print("\n[dry-run] 未写入任何文件。示例记录：")
        if all_records:
            import json
            print(json.dumps(all_records[0], ensure_ascii=False, indent=2)[:1500])
        return 0

    if args.rebuild:
        n = rewrite_all(all_records)
        print(f"\n[rebuild] 已全量写入 {n} 条 → {JSONL_PATH}（原文件备份为 .bak）")
    else:
        written, skipped = append_dedup(all_records)
        print(f"\n[append] 写入 {written} 条，跳过重复 {skipped} 条 → {JSONL_PATH}")

    after = len(load_papers())
    print(f"[check] jsonl 当前总记录数：{after}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
