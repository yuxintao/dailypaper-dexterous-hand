#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""专利检索（可插拔官方源，默认关闭）。

背景
    原 Google Patents 抓取因「从 GitHub Actions IP 返回随机论文」不可靠，已于
    2026-08-07 移除（`search.py` L7 注释）。本模块改为**官方 API + 显式配置**：
    未配置凭据时静默返回空列表，绝不回退到爬虫，避免重演旧问题。

已实现的数据源
    patentsview : PatentsView Search API（search.patentsview.org），需 PATENTSVIEW_API_KEY
    epo_ops     : EPO OPS REST（ops.epo.org），需 EPO_OPS_KEY + EPO_OPS_SECRET
    cnipa       : 中国国家知识产权局，无公开免登录 API，占位返回 []（需人工检索）

用法
    python scripts/patent_search.py --probe        # 探测各源配置与连通性
    python scripts/patent_search.py --limit 8      # 实际检索（需已配置凭据）
    python scripts/patent_search.py --due          # 判断按配额今天是否应出专利
"""
import argparse
import os
import sys
from datetime import date, datetime, timedelta

sys.path.insert(0, os.path.dirname(__file__))

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

# --------------------------------------------------------------------------- #
# 配置（全部走环境变量 / Actions secrets，仓库内不落任何密钥）
# --------------------------------------------------------------------------- #
PATENT_SOURCE = os.environ.get("PATENT_SOURCE", "auto").strip().lower()  # auto|patentsview|epo_ops|cnipa|off
PATENTSVIEW_KEY = os.environ.get("PATENTSVIEW_API_KEY", "").strip()
EPO_OPS_KEY = os.environ.get("EPO_OPS_KEY", "").strip()
EPO_OPS_SECRET = os.environ.get("EPO_OPS_SECRET", "").strip()
PATENT_LIMIT = int(os.environ.get("PATENT_LIMIT", "8") or 8)

# 专利检索关键词（与 knowledge_graph.yml 的关键词簇对齐，中英混合由各源自行取舍）
PATENT_QUERIES = [
    "magnetic tactile sensor",
    "hall effect tactile sensor array",
    "magnetic localization tactile sensing",
    "dexterous hand tactile sensor",
]

# --------------------------------------------------------------------------- #
# 统一数据结构：与 search.py 的 paper dict 兼容
# --------------------------------------------------------------------------- #
def make_patent_record(title: str, abstract: str, year, patent_id: str,
                       assignee: str = "", url: str = "", source: str = "patent") -> dict:
    return {
        "title": title,
        "abstract": abstract,
        "year": year or 0,
        "venue": "Patent",
        "publicationDate": "",
        "externalIds": {"Patent": patent_id},
        "authors": [{"name": assignee}] if assignee else [],
        "tldr": {},
        "citationCount": 0,
        "isOpenAccess": False,
        "openAccessPdf": {},
        "source": source,
        "is_patent": True,          # 关键：让 daily_rec 的专利加分分支真正生效
        "search_round": 3,
        "patent_url": url,
        "paperId": "",
    }


# --------------------------------------------------------------------------- #
# 数据源适配器
# --------------------------------------------------------------------------- #
def _search_patentsview(limit: int) -> list:
    """PatentsView Search API（需 API key）。失败返回 []。"""
    if not PATENTSVIEW_KEY:
        return []
    import requests

    url = "https://search.patentsview.org/api/v1/patent/"
    headers = {"X-Api-Key": PATENTSVIEW_KEY, "Accept": "application/json"}
    out = []
    per_query = max(1, limit // len(PATENT_QUERIES))
    for q in PATENT_QUERIES:
        params = {
            "q": f'{{"_text_any":{{"patent_title":"{q}"}}}}',
            "f": '["patent_id","patent_title","patent_abstract","patent_date","assignees.assignee_organization"]',
            "o": f'{{"size":{per_query}}}',
        }
        try:
            resp = requests.get(url, params=params, headers=headers, timeout=30)
            if resp.status_code != 200:
                print(f"  [WARN] PatentsView {resp.status_code}: {resp.text[:120]}")
                continue
            for p in (resp.json() or {}).get("patents", []) or []:
                assignee = ""
                try:
                    assignee = (p.get("assignees") or [{}])[0].get("assignee_organization", "")
                except Exception:  # noqa: BLE001
                    assignee = ""
                out.append(make_patent_record(
                    title=p.get("patent_title", ""),
                    abstract=p.get("patent_abstract", "") or "",
                    year=int(str(p.get("patent_date", ""))[:4]) if p.get("patent_date") else None,
                    patent_id=p.get("patent_id", ""),
                    assignee=assignee,
                    url=f"https://patents.google.com/patent/US{p.get('patent_id','')}",
                    source="patent:patentsview",
                ))
        except Exception as e:  # noqa: BLE001
            print(f"  [WARN] PatentsView 请求失败：{e}")
            continue
    return out


def _epo_token() -> str:
    import requests
    resp = requests.post(
        "https://ops.epo.org/3.2/auth/accesstoken",
        data={"grant_type": "client_credentials"},
        auth=(EPO_OPS_KEY, EPO_OPS_SECRET),
        timeout=30,
    )
    resp.raise_for_status()
    return (resp.json() or {}).get("access_token", "")


def _search_epo_ops(limit: int) -> list:
    """EPO OPS REST 检索（需 key + secret）。失败返回 []。"""
    if not (EPO_OPS_KEY and EPO_OPS_SECRET):
        return []
    import requests
    try:
        token = _epo_token()
    except Exception as e:  # noqa: BLE001
        print(f"  [WARN] EPO OPS 鉴权失败：{e}")
        return []
    if not token:
        return []

    out = []
    per_query = max(1, limit // len(PATENT_QUERIES))
    for q in PATENT_QUERIES:
        cql = f'ti all "{q}"'
        try:
            resp = requests.get(
                "https://ops.epo.org/3.2/rest-services/published-data/search",
                params={"q": cql, "Range": f"1-{per_query}"},
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
                timeout=30,
            )
            if resp.status_code != 200:
                print(f"  [WARN] EPO OPS 检索 {resp.status_code}: {resp.text[:120]}")
                continue
            data = resp.json() or {}
            docs = ((data.get("ops:world-patent-data") or {})
                    .get("ops:biblio-search") or {}).get("ops:search-result") or {}
            entries = docs.get("ops:publication-reference") or []
            if isinstance(entries, dict):
                entries = [entries]
            for e in entries:
                doc = ((e.get("document-id") or [{}])[0] if isinstance(e.get("document-id"), list)
                       else e.get("document-id") or {})
                pid = "-".join(str(doc.get(k, "")) for k in ("country", "doc-number", "kind") if doc.get(k))
                out.append(make_patent_record(
                    title=q,  # OPS search 只返回书目，标题需二次请求，这里用查询词占位
                    abstract="",
                    year=None,
                    patent_id=pid,
                    url=f"https://worldwide.espacenet.com/patent/search?q={pid}",
                    source="patent:epo_ops",
                ))
        except Exception as e:  # noqa: BLE001
            print(f"  [WARN] EPO OPS 检索失败：{e}")
            continue
    return out


def _search_cnipa(limit: int) -> list:
    """CNIPA 无公开免登录 API，占位实现（人工检索入口见 knowledge_graph.yml）。"""
    print("  [INFO] CNIPA 需登录后检索（pss-system.cponline.cnipa.gov.cn），"
          "暂无免登录 API，返回空结果。")
    return []


ADAPTERS = {
    "patentsview": _search_patentsview,
    "epo_ops": _search_epo_ops,
    "cnipa": _search_cnipa,
}


def available_sources() -> list:
    """按配置与凭据状态，返回当前可用的源名列表。"""
    if PATENT_SOURCE == "off":
        return []
    avail = []
    if PATENTSVIEW_KEY:
        avail.append("patentsview")
    if EPO_OPS_KEY and EPO_OPS_SECRET:
        avail.append("epo_ops")
    if PATENT_SOURCE == "cnipa":
        avail.append("cnipa")
    if PATENT_SOURCE in ADAPTERS and PATENT_SOURCE not in avail and PATENT_SOURCE != "auto":
        avail.append(PATENT_SOURCE)
    return avail


def search_patents(limit: int = None, verbose: bool = True) -> list:
    """统一专利检索入口：未配置凭据或连通性失败时返回 []，不抛异常。"""
    limit = limit or PATENT_LIMIT
    sources = available_sources()
    if not sources:
        if verbose:
            print("  [INFO] 专利源未启用或未配置凭据（PATENTSVIEW_API_KEY / EPO_OPS_KEY+SECRET），跳过。")
        return []
    out = []
    for name in sources:
        if verbose:
            print(f"  [专利源] {name} 检索中（limit={limit}）...")
        try:
            got = ADAPTERS[name](limit)
            if verbose:
                print(f"         → {len(got)} 条")
            out.extend(got)
        except Exception as e:  # noqa: BLE001 — 任何源失败都不得中断主流程
            print(f"  [WARN] 专利源 {name} 异常：{e}")
    return out[:limit]


# --------------------------------------------------------------------------- #
# 配额轮转：每 3 个工作日至少 1 篇专利
# --------------------------------------------------------------------------- #
def recent_patent_dates(records: list, lookback: int = 3) -> list:
    """取最近 lookback 个有推荐的日期（升序）。"""
    days = sorted({r.get("date") for r in records if r.get("date")})
    return days[-lookback:]


def should_force_patent(records: list, lookback: int = 3) -> bool:
    """最近 lookback 个推荐日内还没有专利 → 本轮应当出专利。"""
    days = recent_patent_dates(records, lookback)
    if not days:
        return True
    has = any(r.get("is_patent") and r.get("date") in days for r in records)
    return not has


def due_report(records: list, lookback: int = 3) -> str:
    days = recent_patent_dates(records, lookback)
    has = any(r.get("is_patent") and r.get("date") in days for r in records)
    return (f"最近 {len(days)} 个推荐日：{', '.join(days) or '（无数据）'}\n"
            f"期间已有专利：{'是' if has else '否'}\n"
            f"本轮是否应出专利：{'是' if not has else '否'}")


# --------------------------------------------------------------------------- #
def probe() -> int:
    print("专利源配置探测")
    print(f"  PATENT_SOURCE        = {PATENT_SOURCE or '(未设置)'}")
    print(f"  PATENTSVIEW_API_KEY  = {'已配置' if PATENTSVIEW_KEY else '未配置'}")
    print(f"  EPO_OPS_KEY/SECRET   = {'已配置' if (EPO_OPS_KEY and EPO_OPS_SECRET) else '未配置'}")
    print(f"  PATENT_LIMIT         = {PATENT_LIMIT}")
    srcs = available_sources()
    print(f"  当前可用源           = {srcs or '（无，专利源处于关闭状态）'}")
    if not srcs:
        print("\n未配置任何专利源凭据 → search_patents() 会静默返回空列表，主流程不受影响。")
        print("配置方式（任选其一，写入仓库 Secrets 或本地环境变量）：")
        print("  PATENTSVIEW_API_KEY=<key>")
        print("  EPO_OPS_KEY=<key>  EPO_OPS_SECRET=<secret>")
        return 0

    for name in srcs:
        print(f"\n--- {name} 连通性 ---")
        try:
            got = ADAPTERS[name](2)
            print(f"  返回 {len(got)} 条（样例：{(got[0]['title'][:60] if got else '无')}）")
        except Exception as e:  # noqa: BLE001
            print(f"  失败：{e}")
    return 0


def main():
    ap = argparse.ArgumentParser(description="专利检索（官方源，默认关闭）")
    ap.add_argument("--probe", action="store_true", help="探测配置与连通性")
    ap.add_argument("--due", action="store_true", help="按配额判断今天是否应出专利")
    ap.add_argument("--limit", type=int, default=None, help="检索条数")
    args = ap.parse_args()

    if args.probe:
        return probe()

    if args.due:
        from store import load_papers
        print(due_report(load_papers()))
        return 0

    got = search_patents(args.limit)
    print(f"\n共 {len(got)} 条专利：")
    for i, p in enumerate(got, 1):
        print(f"  {i:2d}. [{p.get('year')}] {p.get('title','')[:70]}（{p.get('externalIds',{}).get('Patent','')}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
