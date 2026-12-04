#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""结构化落盘：data/papers.jsonl 的唯一读写入口。

设计约定
    * JSONL 追加写，字段只增不改，向后兼容（老记录缺字段时按 None 处理）。
    * 唯一机读源：report.py / trend.py / citation_graph.py 一律读这里，
      不再反复用正则解析 Markdown（backfill_jsonl.py 是唯一的历史解析兜底）。
    * 去重键：date + 归一化标题（与 daily_rec.is_duplicate 同一套规则）。
"""
import json
import os
import re

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DATA_DIR = os.path.join(ROOT, "data")
JSONL_PATH = os.path.join(DATA_DIR, "papers.jsonl")

# 与 daily_rec.is_duplicate / search._normalize_title 保持一致
def normalize_title(title: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (title or "").lower())[:80]


def ensure_data_dir() -> str:
    os.makedirs(DATA_DIR, exist_ok=True)
    return DATA_DIR


def append_papers(records: list, path: str = None) -> int:
    """追加写入若干条记录，返回实际写入条数。"""
    if not records:
        return 0
    path = path or JSONL_PATH
    ensure_data_dir()
    written = 0
    with open(path, "a", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            written += 1
    return written


def load_papers(path: str = None) -> list:
    """读取全部记录；坏行跳过并返回 (records, bad_lines)。"""
    path = path or JSONL_PATH
    if not os.path.exists(path):
        return []
    records = []
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                records.append(json.loads(line))
            except Exception:
                continue
    return records


def dedup_key(rec: dict) -> tuple:
    return (rec.get("date", ""), normalize_title(rec.get("title", "")))


def append_dedup(records: list, path: str = None) -> tuple:
    """按 (date, title) 去重后追加，返回 (写入条数, 跳过条数)。"""
    existing = {dedup_key(r) for r in load_papers(path)}
    fresh = []
    for rec in records:
        key = dedup_key(rec)
        if key in existing:
            continue
        existing.add(key)
        fresh.append(rec)
    return append_papers(fresh, path), len(records) - len(fresh)


def rewrite_all(records: list, path: str = None, backup: bool = True) -> int:
    """全量重写（用于回填重建）。默认先备份原文件。"""
    path = path or JSONL_PATH
    ensure_data_dir()
    if backup and os.path.exists(path):
        bak = path + ".bak"
        with open(path, "r", encoding="utf-8") as src, open(bak, "w", encoding="utf-8") as dst:
            dst.write(src.read())
    with open(path, "w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return len(records)


def make_record(date: str, paper: dict, *, selected: bool, rank: int = None,
                source: str = "daily_rec", extra: dict = None) -> dict:
    """把 daily_rec 内存中的 paper 字典转成落盘记录。"""
    ext = paper.get("externalIds") or {}
    details = paper.get("_score_details") or {}
    llm = paper.get("_llm_scores") or {}
    rec = {
        "date": date,
        "title": paper.get("title", ""),
        "title_key": normalize_title(paper.get("title", "")),
        "arxiv_id": ext.get("ArXiv", ""),
        "doi": ext.get("DOI", ""),
        "paper_id": paper.get("paperId", ""),
        "source": paper.get("source", ""),
        "venue": paper.get("venue", ""),
        "year": paper.get("year", None),
        "authors": [a.get("name", "") for a in (paper.get("authors") or [])][:5],
        "citation_count": paper.get("citationCount", None),
        "selected": bool(selected),
        "rank": rank,
        "score_total": paper.get("_weighted_total", None),
        "scores": {
            "timeliness": details.get("timeliness"),
            "relevance": details.get("relevance"),
            "innovation": details.get("innovation"),
            "experiment_generation": details.get("experiment_generation"),
            "reproducibility": details.get("reproducibility"),
            "practicality": details.get("practicality"),
            "engineering_feasibility": details.get("engineering_feasibility"),
        },
        "diversity_penalty": details.get("diversity_penalty", None),
        "llm_scores": {k: llm.get(k) for k in
                       ("innovation", "experiment_generation", "reproducibility",
                        "practicality", "engineering_feasibility")},
        "is_patent": bool(paper.get("is_patent")),
        "cluster_hits": paper.get("_cluster_hits", None),
        "cluster_ids": paper.get("_cluster_ids", []),
        "search_round": paper.get("search_round", None),
        "pdf_path": paper.get("_pdf_path", ""),
        "ref_enrich": paper.get("_ref_enrich"),
        "note_file": None,
        "origin": source,
    }
    if extra:
        rec.update(extra)
    return rec


if __name__ == "__main__":
    import sys
    # Windows 控制台默认 GBK，强制 UTF-8 避免中文输出乱码
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass
    recs = load_papers()
    print(f"记录数：{len(recs)}　文件：{JSONL_PATH}")
    if recs:
        print("字段示例：")
        print(json.dumps(recs[-1], ensure_ascii=False, indent=2)[:1200])
    sys.exit(0)
