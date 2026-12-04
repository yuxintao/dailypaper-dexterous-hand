#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""阅读进度追踪。

定位键：`<date>#<pos>`
    pos = 笔记中的名次（rank，来自评分明细表）；早期笔记无评分表时用 90+序号 兜底。
    实测 79 条记录中 (date, rank) 唯一，标题则可能跨日重复，故不用标题定位。

顺序：date 升序 → pos 升序（即笔记原始顺序，不按分值或行动项重排）。

用法
    python scripts/reading.py --next                 # 下一篇（只读，不写文件）
    python scripts/reading.py --mark-next --note "…" # 读完打卡，推进到下一篇
    python scripts/reading.py --mark --date 2026-08-19 --pos 1
    python scripts/reading.py --unmark --date 2026-08-19 --pos 1
    python scripts/reading.py --status               # 进度概览
    python scripts/reading.py --queue 8              # 后续待读队列
    以上均可加 --json 输出机器可读结果
"""
import argparse
import json
import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(__file__))

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

from store import ROOT, load_papers  # noqa: E402

PROGRESS_PATH = os.path.join(ROOT, "data", "reading_progress.json")
TAGS_PATH = os.path.join(ROOT, "data", "paper_tags.json")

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


# --------------------------------------------------------------------------- #
# 排序与定位
# --------------------------------------------------------------------------- #
def ordered_papers(records: list) -> list:
    """按 date 升序 → pos 升序排列；无 rank 的记录用 90+序号兜底。"""
    by_date = {}
    for r in records:
        by_date.setdefault(r.get("date") or "", []).append(r)

    out = []
    for d in sorted(by_date):
        for i, r in enumerate(by_date[d], 1):
            rec = dict(r)
            rank = r.get("rank")
            rec["_has_rank"] = isinstance(rank, int)
            rec["_pos"] = rank if isinstance(rank, int) else 90 + i
            rec["_key"] = f"{d}#{rec['_pos']}"
            out.append(rec)
    out.sort(key=lambda x: (x.get("date", ""), x["_pos"]))
    return out


def pos_label(rec: dict) -> str:
    return f"第 {rec['_pos']} 篇" if rec["_has_rank"] else f"第 {rec['_pos'] - 90} 篇（无评分表）"


# --------------------------------------------------------------------------- #
# 进度文件
# --------------------------------------------------------------------------- #
def load_progress() -> dict:
    if not os.path.exists(PROGRESS_PATH):
        return {"version": 1, "updated_at": None, "read": []}
    try:
        with open(PROGRESS_PATH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict) and isinstance(data.get("read"), list):
            return data
    except Exception as e:  # noqa: BLE001
        print(f"[WARN] 进度文件解析失败，按空进度处理：{e}")
    return {"version": 1, "updated_at": None, "read": []}


def save_progress(progress: dict) -> None:
    os.makedirs(os.path.dirname(PROGRESS_PATH), exist_ok=True)
    if os.path.exists(PROGRESS_PATH):
        with open(PROGRESS_PATH, "r", encoding="utf-8") as src, \
                open(PROGRESS_PATH + ".bak", "w", encoding="utf-8") as dst:
            dst.write(src.read())
    progress["updated_at"] = date.today().isoformat()
    with open(PROGRESS_PATH, "w", encoding="utf-8") as fh:
        json.dump(progress, fh, ensure_ascii=False, indent=2)


def read_keys(progress: dict) -> set:
    return {r.get("key") for r in progress.get("read", []) if r.get("key")}


def mark_read(progress: dict, rec: dict, note: str = "") -> bool:
    """标记已读。返回 True 表示新增，False 表示已存在（幂等）。"""
    key = rec["_key"]
    for item in progress["read"]:
        if item.get("key") == key:
            if note and item.get("note") != note:
                item["note"] = note
            return False
    progress["read"].append({
        "key": key,
        "date": rec.get("date", ""),
        "pos": rec["_pos"],
        "title": rec.get("title", ""),
        "arxiv_id": rec.get("arxiv_id", ""),
        "read_at": date.today().isoformat(),
        "note": note or "",
    })
    return True


def unmark(progress: dict, key: str) -> bool:
    before = len(progress["read"])
    progress["read"] = [r for r in progress["read"] if r.get("key") != key]
    return len(progress["read"]) < before


# --------------------------------------------------------------------------- #
# 输出
# --------------------------------------------------------------------------- #
def load_tags() -> dict:
    """读取标签（用于标记关键词误命中等，便于统计时排除）。"""
    if not os.path.exists(TAGS_PATH):
        return {}
    try:
        with open(TAGS_PATH, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def save_tags(tags: dict) -> None:
    os.makedirs(os.path.dirname(TAGS_PATH), exist_ok=True)
    with open(TAGS_PATH, "w", encoding="utf-8") as fh:
        json.dump(tags, fh, ensure_ascii=False, indent=2)


def brief(rec: dict) -> dict:
    act = rec.get("action") or {}
    return {
        "key": rec["_key"],
        "date": rec.get("date", ""),
        "pos": rec["_pos"],
        "pos_label": pos_label(rec),
        "title": rec.get("title", ""),
        "arxiv_id": rec.get("arxiv_id", ""),
        "url": f"https://arxiv.org/abs/{rec['arxiv_id']}" if rec.get("arxiv_id") else "",
        "source": rec.get("source", ""),
        "citation_count": rec.get("citation_count"),
        "score_total": rec.get("score_total"),
        "scores": rec.get("scores") or {},
        "cluster_ids": rec.get("cluster_ids") or [],
        "cluster_zh": [CLUSTER_ZH.get(c, c) for c in (rec.get("cluster_ids") or [])],
        "recommend_reason": rec.get("recommend_reason", ""),
        "choice_reason": rec.get("choice_reason", ""),
        "action": act,
        "note_file": rec.get("note_file", ""),
        "tags": load_tags().get(rec["_key"], []),
    }


def render_detail(rec: dict) -> str:
    b = brief(rec)
    lines = [f"# 下一篇：{b['title']}", "",
             f"- 位置：{b['date']} {b['pos_label']}（定位键 `{b['key']}`）"]
    if b["url"]:
        lines.append(f"- arXiv：{b['arxiv_id']} — {b['url']}")
    meta = []
    if b["source"]:
        meta.append(f"来源：{b['source']}")
    if b["citation_count"] is not None:
        meta.append(f"引用数：{b['citation_count']}")
    if b["score_total"] is not None:
        meta.append(f"总分：{int(b['score_total'])}")
    if meta:
        lines.append("- " + " ｜ ".join(meta))
    if b["cluster_zh"]:
        lines.append("- 关键词簇：" + "、".join(b["cluster_zh"]))
    if b["note_file"]:
        lines.append(f"- 笔记：{b['note_file']}")
    lines.append("")

    s = b["scores"]
    dims = [("timeliness", "TL"), ("relevance", "REL"), ("innovation", "INN"),
            ("experiment_generation", "EG"), ("reproducibility", "REP"),
            ("practicality", "PRA"), ("engineering_feasibility", "ENG")]
    cells = [f"{zh}={s.get(k)}" for k, zh in dims if s.get(k) is not None]
    if cells:
        lines += ["**评分**：" + " ".join(cells), ""]
    if b["recommend_reason"]:
        lines += [f"**推荐理由**：{b['recommend_reason']}", ""]
    if b["choice_reason"]:
        lines += [f"**选择理由**：{b['choice_reason']}", ""]
    act = b["action"] or {}
    if act.get("checked"):
        lines += [f"**当时标注的下一步**：{act.get('emoji','')} {act.get('label','')}", ""]
    lines += ["---", "", "读完打卡：`python scripts/reading.py --mark-next`"]
    return "\n".join(lines)


def render_status(ordered: list, progress: dict) -> str:
    keys = read_keys(progress)
    total = len(ordered)
    done = [r for r in ordered if r["_key"] in keys]
    nxt = next_unread(ordered, progress)
    pct = (len(done) / total * 100) if total else 0
    lines = [f"# 阅读进度", "",
             f"- 已读：{len(done)} / {total}（{pct:.1f}%）",
             f"- 更新于：{progress.get('updated_at') or '（尚未初始化）'}"]
    if done:
        last = done[-1]
        lines.append(f"- 最近读完：{last.get('date')} {pos_label(last)} — {last.get('title','')[:60]}")
    if nxt:
        lines.append(f"- 下一篇：{nxt.get('date')} {pos_label(nxt)} — {nxt.get('title','')[:60]}")
    else:
        lines.append("- 下一篇：（全部读完）")
    lines.append("")
    if done:
        lines += ["## 最近 5 条已读", "", "| 日期 | 位置 | 论文 |", "|---|---|---|"]
        for r in done[-5:]:
            lines.append(f"| {r.get('date','')} | {pos_label(r)} | {(r.get('title','')[:60])} |")
    return "\n".join(lines)


def next_unread(ordered: list, progress: dict):
    keys = read_keys(progress)
    for r in ordered:
        if r["_key"] not in keys:
            return r
    return None


# --------------------------------------------------------------------------- #
def main():
    ap = argparse.ArgumentParser(description="阅读进度追踪")
    ap.add_argument("--next", action="store_true", help="显示下一篇（只读）")
    ap.add_argument("--mark-next", action="store_true", help="把下一篇标记为已读")
    ap.add_argument("--mark", action="store_true", help="按 --date/--pos 标记已读")
    ap.add_argument("--unmark", action="store_true", help="按 --date/--pos 撤销已读")
    ap.add_argument("--mark-upto", action="store_true",
                    help="把排序中该位置及之前的全部条目标记为已读（用于初始化进度）")
    ap.add_argument("--status", action="store_true", help="进度概览")
    ap.add_argument("--queue", type=int, nargs="?", const=10, default=None,
                    help="列出后续 N 篇待读")
    ap.add_argument("--date", help="指定日期 YYYY-MM-DD")
    ap.add_argument("--pos", type=int, help="指定名次（无评分表时为 91/92/93…）")
    ap.add_argument("--refresh", action="store_true",
                    help="从 papers.jsonl 刷新进度条目的标题/arXiv（重建 jsonl 后用）")
    ap.add_argument("--note", default="", help="标记时附带的备注")
    ap.add_argument("--tag", metavar="NAME",
                    help="给 --date/--pos 指定的条目加标签（如 misfit=关键词误命中）")
    ap.add_argument("--untag", metavar="NAME", help="移除该条目的指定标签")
    ap.add_argument("--list-tags", action="store_true", help="列出已有标签")
    ap.add_argument("--json", action="store_true", help="机器可读输出")
    args = ap.parse_args()

    records = load_papers()
    if not records:
        print("data/papers.jsonl 为空，请先运行 scripts/backfill_jsonl.py")
        return 1
    ordered = ordered_papers(records)
    progress = load_progress()

    # 默认动作
    if not any([args.next, args.mark_next, args.mark, args.unmark, args.mark_upto,
                args.status, args.queue is not None]):
        args.status = True
        args.next = True

    # 按指定 key 定位
    target = None
    if args.date and args.pos is not None:
        key = f"{args.date}#{args.pos}"
        target = next((r for r in ordered if r["_key"] == key), None)
        if target is None:
            print(f"[ERROR] 未找到 {key}。可用 --status 查看，或 --queue 列出待读。")
            return 1

    if args.refresh:
        recs = {(r.get("date"), r.get("_pos")): r for r in ordered}
        n = 0
        for it in progress["read"]:
            r = recs.get((it.get("date"), it.get("pos")))
            if r and (it.get("title") != r.get("title")
                      or it.get("arxiv_id") != r.get("arxiv_id")):
                it["title"] = r.get("title", "")
                it["arxiv_id"] = r.get("arxiv_id", "")
                n += 1
        save_progress(progress)
        print(f"已刷新 {n} 条已读记录的标题/arXiv（共 {len(progress['read'])} 条）")
        return 0

    if args.list_tags:
        tags = load_tags()
        if not tags:
            print("暂无标签")
            return 0
        for k in sorted(tags):
            print(f"{k}: {', '.join(tags[k])}")
        return 0

    if args.tag or args.untag:
        if target is None:
            print("[ERROR] --tag/--untag 需要 --date 与 --pos")
            return 1
        tags = load_tags()
        cur = list(tags.get(target["_key"], []))
        if args.tag and args.tag not in cur:
            cur.append(args.tag)
            print(f"已给 {target['_key']} 加标签：{args.tag}")
        if args.untag:
            if args.untag in cur:
                cur.remove(args.untag)
                print(f"已移除 {target['_key']} 的标签：{args.untag}")
            else:
                print(f"{target['_key']} 没有标签 {args.untag}，未改动")
        if cur:
            tags[target["_key"]] = cur
        else:
            tags.pop(target["_key"], None)
        save_tags(tags)
        return 0

    if args.mark:
        if target is None:
            print("[ERROR] --mark 需要 --date 与 --pos")
            return 1
        added = mark_read(progress, target, args.note)
        save_progress(progress)
        print(("已标记 " if added else "已存在，未重复写入：") + target["_key"])
        return 0

    if args.mark_upto:
        if target is None:
            print("[ERROR] --mark-upto 需要 --date 与 --pos")
            return 1
        idx = ordered.index(target)
        added = 0
        for r in ordered[:idx + 1]:
            if mark_read(progress, r, args.note):
                added += 1
        save_progress(progress)
        print(f"已标记到 {target['_key']}：范围内 {idx + 1} 条，本次新增 {added} 条"
              f"（已存在的不会重复写入）")
        after = next_unread(ordered, progress)
        if after:
            print(f"\n下一篇：{after.get('date')} {pos_label(after)} — {after.get('title','')[:70]}")
        return 0

    if args.unmark:
        if target is None:
            print("[ERROR] --unmark 需要 --date 与 --pos")
            return 1
        ok = unmark(progress, target["_key"])
        save_progress(progress)
        print(("已撤销 " if ok else "未找到记录：") + target["_key"])
        return 0

    if args.mark_next:
        nxt = next_unread(ordered, progress)
        if nxt is None:
            print("全部已读完，没有下一篇。")
            return 0
        added = mark_read(progress, nxt, args.note)
        save_progress(progress)
        if args.json:
            print(json.dumps({"marked": brief(nxt), "added": added}, ensure_ascii=False, indent=2))
        else:
            print(("已打卡 " if added else "已存在，未重复写入：") + f"{nxt['_key']} — {nxt.get('title','')[:70]}")
            after = next_unread(ordered, progress)
            if after:
                print(f"\n下一条：{after.get('date')} {pos_label(after)} — {after.get('title','')[:70]}")
        return 0

    if args.status:
        if args.json:
            nxt = next_unread(ordered, progress)
            print(json.dumps({
                "total": len(ordered),
                "read": len(read_keys(progress) & {r["_key"] for r in ordered}),
                "updated_at": progress.get("updated_at"),
                "next": brief(nxt) if nxt else None,
            }, ensure_ascii=False, indent=2))
        else:
            print(render_status(ordered, progress))
            print()

    if args.queue is not None:
        keys = read_keys(progress)
        pending = [r for r in ordered if r["_key"] not in keys][:args.queue]
        if args.json:
            print(json.dumps([brief(r) for r in pending], ensure_ascii=False, indent=2))
        else:
            print(f"## 待读队列（后续 {len(pending)} 篇）\n")
            print("| # | 日期 | 位置 | 论文 | 总分 | 行动项 |")
            print("|:--:|---|---|---|:--:|---|")
            for i, r in enumerate(pending, 1):
                act = r.get("action") or {}
                tag = act.get("emoji", "") if act.get("checked") else "—"
                total = r.get("score_total")
                lines_score = f"{int(total)}" if isinstance(total, (int, float)) else "—"
                print(f"| {i} | {r.get('date','')} | {pos_label(r)} | {(r.get('title','')[:52])} | "
                      f"{lines_score} | {tag} |")
        return 0

    if args.next:
        nxt = next_unread(ordered, progress)
        if nxt is None:
            print("全部已读完。")
            return 0
        if args.json:
            print(json.dumps(brief(nxt), ensure_ascii=False, indent=2))
        else:
            print(render_detail(nxt))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
