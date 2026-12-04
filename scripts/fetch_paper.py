#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""抓取 arXiv 论文全文 → 纯文本，供精读使用。

优先走 ar5iv 的 HTML 全文（无需 PDF 解析库），失败则回退 arXiv PDF + PyPDF2。

用法
    python scripts/fetch_paper.py 2304.05141              # 保存到 tmp/fetch/2304.05141.txt
    python scripts/fetch_paper.py 2304.05141 --print 3000  # 打印前 3000 字符
    python scripts/fetch_paper.py 2304.05141 --source pdf  # 强制走 PDF
"""
import argparse
import html as html_module
import os
import re
import sys

sys.path.insert(0, os.path.dirname(__file__))

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

from store import ROOT  # noqa: E402

FETCH_DIR = os.path.join(ROOT, "tmp", "fetch")
UA = {"User-Agent": "dailypaper-dexterous-hand/1.0"}


def html_to_text(html_str: str) -> str:
    s = re.sub(r"(?is)<(script|style|nav|footer|header|svg).*?</\1>", " ", html_str)
    s = re.sub(r"(?is)<br\s*/?>", "\n", s)
    s = re.sub(r"(?is)</(p|div|h[1-6]|li|tr|table|section)>", "\n", s)
    s = re.sub(r"(?is)<[^>]+>", " ", s)
    s = html_module.unescape(s)
    s = re.sub(r"[ \t\u00a0]+", " ", s)
    s = re.sub(r"\n\s*\n\s*\n+", "\n\n", s)
    return s.strip()


def fetch_html(arxiv_id: str) -> str:
    import requests
    url = f"https://ar5iv.labs.arxiv.org/html/{arxiv_id}"
    resp = requests.get(url, timeout=60, headers=UA)
    if resp.status_code != 200 or len(resp.text) < 2000:
        return ""
    return html_to_text(resp.text)


def fetch_pdf(arxiv_id: str) -> str:
    import requests
    from PyPDF2 import PdfReader
    url = f"https://arxiv.org/pdf/{arxiv_id}"
    resp = requests.get(url, timeout=90, headers=UA)
    resp.raise_for_status()
    pdf_path = os.path.join(FETCH_DIR, f"{arxiv_id}.pdf")
    os.makedirs(FETCH_DIR, exist_ok=True)
    with open(pdf_path, "wb") as fh:
        fh.write(resp.content)
    reader = PdfReader(pdf_path)
    return "\n".join((page.extract_text() or "") for page in reader.pages)


def fetch_url(url: str) -> str:
    """抓任意 URL：PDF 走 PyPDF2，HTML 走标签清洗。用于没有 arXiv 号的论文。"""
    import io

    import requests
    from PyPDF2 import PdfReader
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
    resp = requests.get(url, timeout=90, headers=headers)
    resp.raise_for_status()
    ctype = (resp.headers.get("Content-Type") or "").lower()
    lower_url = url.lower()
    # MDPI 等站点的 PDF 链接以 "/pdf" 结尾而非 ".pdf"，且可能不返回 pdf 的 Content-Type，
    # 因此再用文件头 "%PDF" 兜底判断，否则会把二进制流当成 HTML 清洗。
    looks_pdf = ("pdf" in ctype or lower_url.endswith(".pdf")
                 or lower_url.endswith("/pdf") or resp.content[:4] == b"%PDF")
    if looks_pdf:
        reader = PdfReader(io.BytesIO(resp.content))
        return "\n".join((p.extract_text() or "") for p in reader.pages)
    return html_to_text(resp.text)


def download_pdf(url: str, out_path: str) -> int:
    """下载 PDF 原件到指定路径（不做文本转换），供 archive/pdfs/ 归档使用。

    用文件头 %PDF 校验，避免把站点的 HTML 错误页存成 .pdf。
    """
    import requests

    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
    resp = requests.get(url, timeout=120, headers=headers)
    resp.raise_for_status()

    outdir = os.path.dirname(out_path)
    if outdir:
        os.makedirs(outdir, exist_ok=True)
    # 标准 PDF 文件头为 b"%PDF-"（前 4 字节 "%PDF"）
    if resp.content[:4] != b"%PDF":
        print(f"[WARN] 响应不是 PDF（前 8 字节 {resp.content[:8]!r}），仍写入 {out_path}")
    with open(out_path, "wb") as fh:
        fh.write(resp.content)
    print(f"[pdf] {len(resp.content):,} 字节 → {out_path}")
    return 0


def main():
    ap = argparse.ArgumentParser(description="抓取论文全文为纯文本（arXiv 或任意 URL）")
    ap.add_argument("arxiv_id", nargs="?", help="arXiv ID，如 2304.05141")
    ap.add_argument("--url", help="直接指定 PDF/HTML 链接（无 arXiv 号时使用）")
    ap.add_argument("--source", choices=["auto", "html", "pdf"], default="auto")
    ap.add_argument("--out", default=None, help="输出路径，默认 tmp/fetch/{id}.txt")
    ap.add_argument("--print", type=int, default=0, help="打印前 N 字符")
    ap.add_argument("--pdf-out", default=None,
                    help="只下载 PDF 原件到该路径（归档用），不做文本转换")
    args = ap.parse_args()

    if args.pdf_out:
        url = args.url or (f"https://arxiv.org/pdf/{args.arxiv_id}" if args.arxiv_id else "")
        if not url:
            ap.error("需要 arxiv_id 或 --url")
        return download_pdf(url, args.pdf_out)

    out = args.out
    if args.url:
        try:
            text, used = fetch_url(args.url), "url"
        except Exception as e:  # noqa: BLE001
            print(f"[ERROR] URL 抓取失败：{e}")
            return 1
        out = out or os.path.join(FETCH_DIR, "url_paper.txt")
    else:
        if not args.arxiv_id:
            ap.error("需要 arxiv_id 或 --url")
        text, used = "", ""
        if args.source in ("auto", "html"):
            text = fetch_html(args.arxiv_id)
            used = "ar5iv-html"
        if (not text or len(text) < 1500) and args.source in ("auto", "pdf"):
            try:
                text = fetch_pdf(args.arxiv_id)
                used = "arxiv-pdf+PyPDF2"
            except Exception as e:  # noqa: BLE001
                print(f"[WARN] PDF 抓取失败：{e}")
        out = out or os.path.join(FETCH_DIR, f"{args.arxiv_id}.txt")
    if not text:
        print(f"[ERROR] 未能获取 {args.arxiv_id or args.url} 的全文")
        return 1
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        fh.write(text)
    print(f"来源：{used}　字符数：{len(text)}　→ {os.path.relpath(out, ROOT)}")
    if args.print:
        print("\n" + text[:args.print])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
