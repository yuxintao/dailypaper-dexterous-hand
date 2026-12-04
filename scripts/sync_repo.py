#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
sync_repo.py —— 本地仓库 ⇄ GitHub 远端（origin/main）安全同步

设计原则：只补齐"同步能力"，不改变现有目录结构、脚本行为与 CI 产出格式。

────────────────────────────────────────────────────────────
一、同步范围
────────────────────────────────────────────────────────────
纳入同步：
  · 已跟踪文件的远端变更（CI 产出的 papers/**、data/*.jsonl 等）
  · 本地已提交的 commit（push 只推送"已提交"内容）

排除（永不自动暂存/提交/删除）：
  · archive/pdfs/      版权 + 体积，已在 .gitignore
  · *.bak              本地备份副本
  · .sync_backup/      本脚本自动备份
  · .sync_log/         本脚本运行日志
  · 一切未跟踪文件      需人工显式 git add，脚本不做

────────────────────────────────────────────────────────────
二、触发时机
────────────────────────────────────────────────────────────
  手动   python scripts/sync_repo.py status | pull | push | sync | doctor
  自动   定时任务只跑 `pull`（只拉不推），例如每天 09:00
  CI     .github/workflows/daily.yml 自行 push，本脚本负责把结果安全拉回本地

────────────────────────────────────────────────────────────
三、冲突处理
────────────────────────────────────────────────────────────
  1. 预检拦截：未提交改动与远端变更存在文件重叠 → 拒绝拉取（exit 2）
  2. 分叉拦截：本地与远端各有提交 → 默认拒绝，需显式 --rebase / --merge
  3. 绝不自动解决冲突：merge/rebase 出现冲突立即停止、保留现场（exit 3），
     只打印人工处理步骤，脚本不执行 abort / checkout / reset
  4. data/*.jsonl 为追加式日志，通过 .gitattributes 的 merge=union 降低冲突概率

────────────────────────────────────────────────────────────
四、安全边界（硬约束，代码内不提供绕过开关）
────────────────────────────────────────────────────────────
  1. 永不执行：reset --hard / clean -fd / checkout -- / push --force / stash
     （由 _guard() 在命令构造层拦截，防止后续改动误引入）
  2. 永不自动提交未跟踪文件；push 拒绝 `git add .` / `git add -A`
  3. 落后远端时拒绝 push，避免 non-fast-forward
  4. 写操作（pull/push）前自动备份 data/ 到 .sync_backup/<时间戳>/，不可关闭
  5. 本地模块依赖闭包校验：已跟踪/已修改脚本 import 了未跟踪的本地模块时，
     拒绝 push —— 防止"漏提交一个文件导致 CI 全线崩溃"
  6. --dry-run 全程只打印计划命令，不产生任何写操作

退出码：0 成功 / 1 运行错误 / 2 被安全边界阻断 / 3 检测到冲突需人工处理
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

# ── 常量 ────────────────────────────────────────────────────────────
REMOTE = "origin"
BRANCH = "main"
BACKUP_DIR = ".sync_backup"
LOG_DIR = ".sync_log"
BACKUP_TARGETS = ["data"]      # 不受 git 保护或易丢的目录，写操作前强制备份
BACKUP_KEEP = 10               # 备份保留份数

EXIT_OK, EXIT_ERR, EXIT_BLOCK, EXIT_CONFLICT = 0, 1, 2, 3

# 硬禁用命令片段（_guard 拦截）
FORBIDDEN = (
    "reset --hard", "clean -fd", "clean -f", "clean -x",
    "push --force", "push -f", "checkout --", "stash",
    "filter-branch", "update-ref",
)

TS_FMT = "%Y%m%d_%H%M%S"
TS_RE = re.compile(r"^\d{8}_\d{6}$")
IMPORT_RE = re.compile(r"^\s*(?:from|import)\s+([A-Za-z_][A-Za-z0-9_]*)", re.M)


# ── 输出与日志 ──────────────────────────────────────────────────────
def _reconfigure_io() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


class Reporter:
    """统一分级输出 + 落盘日志。"""

    def __init__(self, root: Path) -> None:
        self.lines: list[str] = []
        self.root = root

    def emit(self, level: str, msg: str) -> None:
        line = f"[{level:<5}] {msg}"
        print(line)
        self.lines.append(line)

    def info(self, m: str) -> None: self.emit("INFO", m)
    def ok(self, m: str) -> None: self.emit("OK", m)
    def warn(self, m: str) -> None: self.emit("WARN", m)
    def error(self, m: str) -> None: self.emit("ERROR", m)
    def block(self, m: str) -> None: self.emit("BLOCK", m)

    def plan(self, cmd: str) -> None: self.emit("PLAN", f"将执行：{cmd}")

    def flush_log(self) -> None:
        if not self.lines:
            return
        try:
            log_dir = self.root / LOG_DIR
            log_dir.mkdir(parents=True, exist_ok=True)
            name = f"sync_{datetime.now().strftime('%Y%m%d')}.log"
            with open(log_dir / name, "a", encoding="utf-8") as f:
                f.write(f"\n===== {datetime.now().isoformat(timespec='seconds')} =====\n")
                f.write("\n".join(self.lines) + "\n")
        except Exception as exc:  # 日志失败不影响主流程
            print(f"[WARN ] 日志写入失败（忽略）：{exc}")


R = Reporter(Path.cwd())


# ── git 封装 ────────────────────────────────────────────────────────
def _guard(args: list[str]) -> None:
    """命令构造层拦截：任何包含禁用片段的 git 命令直接抛错。"""
    joined = " ".join(args)
    for bad in FORBIDDEN:
        if bad in joined:
            raise RuntimeError(f"安全边界拦截：禁止执行 `git {joined}`（命中规则：{bad}）")


def git(args: list[str], cwd: Path | None = None) -> tuple[int, str, str]:
    _guard(args)
    proc = subprocess.run(
        ["git"] + args,
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    # 注意：只去掉行尾换行，绝不能 strip() —— `git status --porcelain` 的首行
    # 以空格开头（如 " M path"），整体 strip() 会吞掉状态列并让路径丢首字符。
    return (proc.returncode,
            (proc.stdout or "").rstrip("\r\n"),
            (proc.stderr or "").rstrip("\r\n"))


def find_root() -> Path:
    rc, so, _ = git(["rev-parse", "--show-toplevel"], cwd=Path(__file__).resolve().parent)
    if rc != 0 or not so:
        raise SystemExit("[ERROR] 当前目录不在 git 仓库内，无法同步。")
    return Path(so)


# ── 状态采集 ────────────────────────────────────────────────────────
def status_entries(root: Path) -> list[tuple[str, str]]:
    """返回 [(状态码, 路径)]，状态码 '??' 表示未跟踪。"""
    rc, so, se = git(["-c", "core.quotePath=false", "status", "--porcelain", "-uall"], cwd=root)
    if rc != 0:
        raise RuntimeError(f"git status 失败：{se}")
    entries: list[tuple[str, str]] = []
    for line in so.splitlines():
        if len(line) < 4:
            continue
        code, path = line[:2], line[3:].strip()
        if " -> " in path:                      # 重命名：取新路径
            path = path.split(" -> ", 1)[1]
        entries.append((code, path))
    return entries


def tracked_dirty(entries: list[tuple[str, str]]) -> set[str]:
    """已跟踪且有改动的文件（含已暂存与未暂存）。"""
    return {p for c, p in entries if c != "??"}


def untracked(entries: list[tuple[str, str]]) -> set[str]:
    return {p for c, p in entries if c == "??"}


def ahead_behind(root: Path) -> tuple[int, int]:
    rc, so, se = git(["rev-list", "--left-right", "--count", f"HEAD...{REMOTE}/{BRANCH}"], cwd=root)
    if rc != 0:
        raise RuntimeError(f"无法比较本地与远端（先执行 fetch）：{se}")
    left, right = so.split()[:2]
    return int(left), int(right)          # (ahead, behind)


def remote_changed_files(root: Path) -> set[str]:
    rc, so, _ = git(["diff", "--name-only", f"HEAD..{REMOTE}/{BRANCH}"], cwd=root)
    if rc != 0:
        return set()
    return {ln.strip() for ln in so.splitlines() if ln.strip()}


def unmerged_files(root: Path) -> list[str]:
    rc, so, _ = git(["diff", "--name-only", "--diff-filter=U"], cwd=root)
    return [ln.strip() for ln in so.splitlines() if ln.strip()] if rc == 0 else []


def current_branch(root: Path) -> str:
    rc, so, _ = git(["rev-parse", "--abbrev-ref", "HEAD"], cwd=root)
    return so if rc == 0 else ""


# ── 安全校验：本地模块依赖闭包 ──────────────────────────────────────
def check_import_closure(root: Path) -> list[str]:
    """
    检查"已跟踪/已修改的 Python 脚本是否 import 了未跟踪的本地模块"。
    命中即说明推送后 CI 会 ModuleNotFoundError —— 必须先补提交。
    """
    problems: list[str] = []
    # 收集本地模块名（scripts/*.py 与仓库根 *.py）
    local_modules: dict[str, Path] = {}
    for folder in (root / "scripts", root):
        if not folder.is_dir():
            continue
        for py in folder.glob("*.py"):
            local_modules.setdefault(py.stem, py)

    if not local_modules:
        return problems

    tracked = set()
    rc, so, _ = git(["ls-files"], cwd=root)
    if rc == 0:
        tracked = {ln.strip().replace("\\", "/") for ln in so.splitlines() if ln.strip()}

    # 只检查已跟踪的脚本（未跟踪脚本本身不会进入 CI）
    for name, path in local_modules.items():
        rel = path.relative_to(root).as_posix()
        if rel not in tracked:
            continue
        try:
            src = path.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        for mod in set(IMPORT_RE.findall(src)):
            target = local_modules.get(mod)
            if target is None:
                continue
            trel = target.relative_to(root).as_posix()
            if trel not in tracked:
                problems.append(f"{rel} 导入 {mod}（{trel} 未跟踪）")
    return sorted(problems)


# ── 备份 ────────────────────────────────────────────────────────────
def backup(root: Path, dry_run: bool) -> list[str]:
    ts = datetime.now().strftime(TS_FMT)
    made: list[str] = []
    targets = [root / t for t in BACKUP_TARGETS if (root / t).is_dir()]
    if not targets:
        R.info("无需要备份的目录（data/ 不存在）")
        return made
    if dry_run:
        R.plan(f"备份 {[t.name for t in targets]} → {BACKUP_DIR}/{ts}/")
        return [f"{BACKUP_DIR}/{ts}/(dry-run)"]
    for src in targets:
        dst = root / BACKUP_DIR / ts / src.name
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(src, dst)
            made.append(dst.relative_to(root).as_posix())
        except Exception as exc:
            R.error(f"备份 {src.name} 失败：{exc}")
            raise
    R.ok(f"已备份到 {BACKUP_DIR}/{ts}/（{', '.join(t.name for t in targets)}）")
    prune_backups(root)
    return made


def prune_backups(root: Path) -> None:
    """只清理 .sync_backup 下符合时间戳命名的旧备份，不触碰其他任何路径。"""
    base = root / BACKUP_DIR
    if not base.is_dir():
        return
    snaps = sorted(p for p in base.iterdir() if p.is_dir() and TS_RE.match(p.name))
    for old in snaps[:-BACKUP_KEEP] if len(snaps) > BACKUP_KEEP else []:
        try:
            shutil.rmtree(old)
            R.info(f"清理旧备份：{old.name}")
        except Exception as exc:
            R.warn(f"清理旧备份 {old.name} 失败（忽略）：{exc}")


# ── fetch（含网络异常分类）──────────────────────────────────────────
def fetch(root: Path, dry_run: bool) -> bool:
    if dry_run:
        R.plan(f"git fetch {REMOTE} {BRANCH} --prune")
        return True
    R.info(f"fetch {REMOTE}/{BRANCH} …")
    rc, so, se = git(["fetch", REMOTE, BRANCH, "--prune"], cwd=root)
    if rc == 0:
        return True
    low = se.lower()
    R.error(f"fetch 失败：{se.splitlines()[0] if se else '未知错误'}")
    if any(k in low for k in ("could not resolve host", "unable to access",
                              "failed to connect", "connection timed out", "proxy")):
        R.info("判定为网络/代理问题。可检查：git config --get http.proxy")
        R.info("如需代理：git config http.proxy http://127.0.0.1:7897 && "
               "git config https.proxy http://127.0.0.1:7897")
    elif any(k in low for k in ("authentication failed", "403", "permission denied",
                                "could not read username", "terminal prompts disabled")):
        R.info("判定为凭据问题。请检查凭据助手或改用 HTTPS + PAT。")
    else:
        R.info("非典型错误，请人工执行 `git fetch origin main` 查看完整输出。")
    return False


# ── 冲突/异常提示 ───────────────────────────────────────────────────
def print_conflict_help(kind: str, files: list[str]) -> None:
    R.error(f"{kind} 过程中出现冲突，已停止并保留现场（脚本不会自动解决）。")
    for f in files:
        R.info(f"  冲突文件：{f}")
    R.info("人工处理步骤：")
    R.info("  1) 查看状态：git status")
    R.info("  2) 手工编辑冲突文件，清除 <<<<<<< ======= >>>>>>> 标记")
    R.info("  3) 标记已解决：git add <文件>")
    R.info(f"  4) 继续：git {'rebase --continue' if kind == 'rebase' else 'merge --continue'}")
    R.info(f"  5) 或放弃本次合并（回到操作前状态）：git "
           f"{'rebase --abort' if kind == 'rebase' else 'merge --abort'}")
    R.info("  6) 处理完成后重新运行：python scripts/sync_repo.py status")


# ── 子命令：status / doctor ─────────────────────────────────────────
def cmd_status(root: Path, args) -> int:
    R.info(f"仓库：{root}")
    branch = current_branch(root)
    R.info(f"分支：{branch}（期望 {BRANCH}）")
    if branch != BRANCH:
        R.block(f"当前不在 {BRANCH} 分支，同步已停用。")
        return EXIT_BLOCK

    if not args.offline:
        if not fetch(root, args.dry_run):
            return EXIT_ERR

    entries = status_entries(root)
    dirty = tracked_dirty(entries)
    untr = untracked(entries)
    try:
        ahead, behind = ahead_behind(root)
    except RuntimeError as exc:
        R.error(str(exc))
        return EXIT_ERR

    R.info(f"本地领先 {ahead} 个提交 / 落后 {behind} 个提交")
    R.info(f"已跟踪改动 {len(dirty)} 项，未跟踪 {len(untr)} 项")

    remote_files = remote_changed_files(root) if behind else set()
    overlap = sorted(dirty & remote_files)
    if overlap:
        R.block(f"未提交改动与远端变更重叠 {len(overlap)} 个文件，拉取将被拒绝：")
        for f in overlap:
            R.info(f"  {f}")
    elif behind:
        R.ok("未提交改动与远端变更无重叠，可安全拉取")

    overlap_untracked = sorted(untr & remote_files)
    if overlap_untracked:
        R.block(f"未跟踪文件与远端新增路径同名 {len(overlap_untracked)} 个，"
                f"合并会被 git 拒绝（本地文件会被覆盖）：")
        for f in overlap_untracked:
            R.info(f"  {f}")
        R.info("请先把这些文件移走、删除或提交，再重新拉取。")

    closure = check_import_closure(root)
    if closure:
        R.block("本地模块依赖闭包不完整，推送将被拒绝：")
        for c in closure:
            R.info(f"  {c}")

    if dirty:
        R.warn("已跟踪改动（需人工决定是否提交）：")
        for f in sorted(dirty)[:20]:
            R.info(f"  {f}")
        if len(dirty) > 20:
            R.info(f"  … 其余 {len(dirty) - 20} 项")
    if untr:
        R.warn(f"未跟踪文件 {len(untr)} 项（脚本永不自动提交）：")
        for f in sorted(untr)[:20]:
            R.info(f"  {f}")
        if len(untr) > 20:
            R.info(f"  … 其余 {len(untr) - 20} 项")

    problems = bool(overlap or overlap_untracked or closure or (ahead and behind))
    if args.json:
        print(json.dumps({
            "branch": branch, "ahead": ahead, "behind": behind,
            "dirty": sorted(dirty), "untracked_count": len(untr),
            "overlap": overlap, "overlap_untracked": overlap_untracked,
            "closure_problems": closure,
            "diverged": bool(ahead and behind),
        }, ensure_ascii=False, indent=2))

    if problems:
        R.warn("存在需要人工处理的问题，详见上方 BLOCK 项。")
        return EXIT_BLOCK
    R.ok("状态检查通过。")
    return EXIT_OK


def cmd_doctor(root: Path, args) -> int:
    """环境体检：只读，不做任何写操作。"""
    R.info(f"仓库根：{root}")
    rc, so, _ = git(["--version"], cwd=root)
    R.info(f"git：{so}")
    rc, so, se = git(["remote", "get-url", REMOTE], cwd=root)
    R.info(f"远端 {REMOTE}：{so if rc == 0 else '未配置（' + se + '）'}")
    for key in ("http.proxy", "https.proxy"):
        rc, so, _ = git(["config", "--get", key], cwd=root)
        R.info(f"{key}：{so or '未配置'}")
    rc, so, _ = git(["config", "--get", "user.name"], cwd=root)
    R.info(f"user.name：{so or '未配置'}")
    rc, so, _ = git(["config", "--get", "user.email"], cwd=root)
    R.info(f"user.email：{so or '未配置'}")

    ga = root / ".gitattributes"
    R.info(f".gitattributes：{'存在' if ga.exists() else '缺失（建议添加 data/*.jsonl merge=union）'}")
    if ga.exists():
        try:
            txt = ga.read_text(encoding="utf-8", errors="replace")
            R.info(f"  union 规则：{'已配置' if 'merge=union' in txt else '未配置'}")
        except Exception:
            pass

    for t in BACKUP_TARGETS:
        p = root / t
        if p.is_dir():
            rc, so, _ = git(["ls-files", t], cwd=root)
            n = len([x for x in so.splitlines() if x.strip()])
            R.info(f"{t}/：{len(list(p.iterdir()))} 个条目，git 已跟踪 {n} 个")

    closure = check_import_closure(root)
    if closure:
        R.block("依赖闭包不完整：")
        for c in closure:
            R.info(f"  {c}")
    else:
        R.ok("依赖闭包完整。")
    return EXIT_BLOCK if closure else EXIT_OK


# ── 子命令：pull ────────────────────────────────────────────────────
def cmd_pull(root: Path, args) -> int:
    branch = current_branch(root)
    if branch != BRANCH:
        R.block(f"当前不在 {BRANCH} 分支（{branch}），拒绝拉取。")
        return EXIT_BLOCK

    if not fetch(root, args.dry_run):
        return EXIT_ERR

    try:
        ahead, behind = ahead_behind(root)
    except RuntimeError as exc:
        R.error(str(exc))
        return EXIT_ERR

    if behind == 0:
        R.ok("本地已包含远端全部提交，无需拉取。")
        return EXIT_OK

    entries = status_entries(root)
    dirty = tracked_dirty(entries)
    untr = untracked(entries)
    remote_files = remote_changed_files(root)

    overlap = sorted(dirty & remote_files)
    if overlap:
        R.block(f"拒绝拉取：{len(overlap)} 个文件既有未提交改动、远端又要更新。")
        for f in overlap:
            R.info(f"  {f}")
        R.info("请先提交或人工处理这些文件，再重新拉取：")
        R.info("  git add <文件> && git commit -m \"...\"   或   人工还原改动")
        return EXIT_BLOCK

    overlap_untracked = sorted(untr & remote_files)
    if overlap_untracked:
        R.block(f"拒绝拉取：{len(overlap_untracked)} 个本地未跟踪文件与远端新增路径同名，"
                f"合并会覆盖它们。")
        for f in overlap_untracked:
            R.info(f"  {f}")
        R.info("请先移走、删除或提交这些文件，再重新拉取。")
        return EXIT_BLOCK

    if ahead > 0 and not (args.rebase or args.merge):
        R.block(f"本地与远端已分叉（ahead={ahead}, behind={behind}），默认不做自动合并。")
        R.info("确认合并策略后重跑：")
        R.info("  python scripts/sync_repo.py pull --rebase   # 变基，保持线性历史")
        R.info("  python scripts/sync_repo.py pull --merge    # 生成合并提交")
        return EXIT_BLOCK

    backup(root, args.dry_run)

    if args.rebase:
        cmd = ["pull", "--rebase", REMOTE, BRANCH]
        kind = "rebase"
    elif args.merge:
        cmd = ["pull", "--no-ff", REMOTE, BRANCH]
        kind = "merge"
    else:
        cmd = ["merge", "--ff-only", f"{REMOTE}/{BRANCH}"]
        kind = "merge"

    if args.dry_run:
        R.plan("git " + " ".join(cmd))
        R.ok("dry-run 结束，未产生任何写操作。")
        return EXIT_OK

    R.info("执行：git " + " ".join(cmd))
    rc, so, se = git(cmd, cwd=root)
    if rc != 0:
        conflicts = unmerged_files(root)
        if conflicts:
            print_conflict_help(kind, conflicts)
            return EXIT_CONFLICT
        R.error(f"拉取失败：{se.splitlines()[0] if se else so}")
        R.info("未检测到冲突标记，请人工执行 `git status` 查看原因。")
        return EXIT_ERR

    R.ok(f"拉取完成（{behind} 个提交）。")
    after = unmerged_files(root)
    if after:
        print_conflict_help(kind, after)
        return EXIT_CONFLICT
    return EXIT_OK


# ── 子命令：push ────────────────────────────────────────────────────
def cmd_push(root: Path, args) -> int:
    branch = current_branch(root)
    if branch != BRANCH:
        R.block(f"当前不在 {BRANCH} 分支（{branch}），拒绝推送。")
        return EXIT_BLOCK

    if not fetch(root, args.dry_run):
        return EXIT_ERR

    try:
        ahead, behind = ahead_behind(root)
    except RuntimeError as exc:
        R.error(str(exc))
        return EXIT_ERR

    if behind > 0:
        R.block(f"本地落后远端 {behind} 个提交，拒绝推送（避免 non-fast-forward）。")
        R.info("请先执行：python scripts/sync_repo.py pull")
        return EXIT_BLOCK

    closure = check_import_closure(root)
    if closure:
        R.block("依赖闭包不完整，拒绝推送（推送后 CI 会导入失败）：")
        for c in closure:
            R.info(f"  {c}")
        R.info("请把上述未跟踪模块一并提交后重试。")
        return EXIT_BLOCK

    entries = status_entries(root)
    dirty = tracked_dirty(entries)
    untr = untracked(entries)

    if args.commit:
        bad = [p for p in args.commit if p in (".", "-A", "--all", ":/")]
        if bad:
            R.block(f"拒绝暂存 {bad}：不允许整仓暂存，必须显式列出路径。")
            return EXIT_BLOCK
        if args.dry_run:
            R.plan(f"git add -- {' '.join(args.commit)}")
            R.plan(f"git commit -m \"{args.message}\"")
        else:
            rc, so, se = git(["add", "--"] + list(args.commit), cwd=root)
            if rc != 0:
                R.error(f"git add 失败：{se}")
                return EXIT_ERR
            rc, so, se = git(["commit", "-m", args.message], cwd=root)
            if rc != 0:
                R.error(f"git commit 失败：{se or so}")
                return EXIT_ERR
            R.ok(f"已提交：{args.message}")
            try:
                ahead, behind = ahead_behind(root)
            except RuntimeError:
                pass
    elif dirty and not args.allow_dirty:
        R.block(f"存在 {len(dirty)} 个未提交的已跟踪改动，默认拒绝推送"
                f"（避免“以为已同步、实际未同步”）。")
        for f in sorted(dirty)[:20]:
            R.info(f"  {f}")
        if len(dirty) > 20:
            R.info(f"  … 其余 {len(dirty) - 20} 项")
        R.info("处理方式：")
        R.info("  ① 提交后重试：python scripts/sync_repo.py push "
               "--commit <路径> -m \"提交信息\"")
        R.info("  ② 确认本次不推送这些改动：追加 --allow-dirty")
        return EXIT_BLOCK

    if dirty:
        R.warn(f"{len(dirty)} 个未提交改动不会随本次推送同步（--allow-dirty 已确认）。")
    if untr:
        R.warn(f"{len(untr)} 个未跟踪文件不会随本次推送同步（脚本永不自动提交）。")

    if ahead == 0:
        R.ok("没有需要推送的本地提交。")
        return EXIT_OK

    backup(root, args.dry_run)

    if args.dry_run:
        R.plan(f"git push {REMOTE} {BRANCH}")
        R.ok("dry-run 结束，未产生任何写操作。")
        return EXIT_OK

    R.info(f"推送 {ahead} 个提交到 {REMOTE}/{BRANCH} …")
    rc, so, se = git(["push", REMOTE, BRANCH], cwd=root)
    if rc != 0:
        low = se.lower()
        R.error(f"推送失败：{se.splitlines()[0] if se else so}")
        if "non-fast-forward" in low or "fetch first" in low:
            R.info("远端有新提交。请先：python scripts/sync_repo.py pull")
        elif "authentication" in low or "403" in low:
            R.info("凭据问题：请检查 PAT / 凭据助手。")
        R.info("本脚本永不执行 push --force；如确需强推，请人工操作并确认后果。")
        return EXIT_ERR

    R.ok("推送完成。")
    return EXIT_OK


# ── 子命令：sync ────────────────────────────────────────────────────
def cmd_sync(root: Path, args) -> int:
    R.info("阶段 1/2：拉取远端变更")
    rc = cmd_pull(root, args)
    if rc != EXIT_OK:
        R.warn(f"拉取阶段返回 {rc}，终止同步（不会继续推送）。")
        return rc
    R.info("阶段 2/2：推送本地提交")
    return cmd_push(root, args)


# ── 入口 ────────────────────────────────────────────────────────────
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="sync_repo.py",
        description="本地仓库 ⇄ GitHub 远端安全同步（默认拒绝一切危险操作）",
    )
    sub = p.add_subparsers(dest="command", required=True)

    def add_common(sp):
        sp.add_argument("--dry-run", action="store_true", help="只打印计划命令，不做任何写操作")
        return sp

    sp = add_common(sub.add_parser("status", help="只读体检：差异、风险预检、依赖闭包"))
    sp.add_argument("--offline", action="store_true", help="跳过 fetch，仅看本地状态")
    sp.add_argument("--json", action="store_true", help="额外输出 JSON 摘要")

    sp = add_common(sub.add_parser("doctor", help="环境体检：git/远端/代理/备份目标/闭包"))

    sp = add_common(sub.add_parser("pull", help="安全拉取远端变更"))
    sp.add_argument("--rebase", action="store_true", help="分叉时允许变基")
    sp.add_argument("--merge", action="store_true", help="分叉时允许生成合并提交")

    sp = add_common(sub.add_parser("push", help="安全推送本地提交"))
    sp.add_argument("--commit", nargs="+", metavar="PATH",
                    help="推送前显式暂存并提交这些路径（禁止 . / -A）")
    sp.add_argument("--message", "-m", default="chore: sync local changes",
                    help="配合 --commit 的提交信息")
    sp.add_argument("--allow-dirty", action="store_true",
                    help="确认未提交的已跟踪改动本次不推送（默认拒绝推送）")

    sp = add_common(sub.add_parser("sync", help="先 pull 后 push，任一阶段失败即终止"))
    sp.add_argument("--rebase", action="store_true", help="分叉时允许变基")
    sp.add_argument("--merge", action="store_true", help="分叉时允许生成合并提交")
    sp.add_argument("--allow-dirty", action="store_true",
                    help="确认未提交的已跟踪改动本次不推送")
    return p


def main() -> int:
    _reconfigure_io()
    args = build_parser().parse_args()
    try:
        root = find_root()
    except SystemExit as exc:
        print(exc)
        return EXIT_ERR
    R.root = root

    handlers = {
        "status": cmd_status, "doctor": cmd_doctor,
        "pull": cmd_pull, "push": cmd_push, "sync": cmd_sync,
    }
    try:
        rc = handlers[args.command](root, args)
    except RuntimeError as exc:
        R.error(str(exc))
        rc = EXIT_ERR
    except KeyboardInterrupt:
        R.error("被用户中断。")
        rc = EXIT_ERR
    finally:
        R.flush_log()
    R.info(f"退出码 {rc}（0 成功 / 1 错误 / 2 安全阻断 / 3 冲突待人工处理）")
    return rc


if __name__ == "__main__":
    sys.exit(main())
