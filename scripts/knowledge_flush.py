#!/usr/bin/env python3
"""knowledge_flush.py — 知识资产（方法卡/经验卡）批量入库。

为什么需要它
------------
运行时把方法卡写到 ``data/methods/<id>/METHOD.md``、经验卡写到 ``experiences/*.md``。
仓库政策（.gitignore）明确这两处是**入库保全**的学习资产：``data/*`` 忽略，但
``!data/methods/`` 与经验卡例外。可现实是卡片由运行过程持续产生，没人会为每张卡
单独提交 → 越积越多、越容易被忘，最后只存在于本机工作区：别的 clone / 安装 / 发布
拿不到，学习效果等于没有。

本工具只解决这一件事：把「尚未入库的知识资产」一次收进**一个本地提交**。

刻意不做的事（边界）
--------------------
- 不 push：推送走 RULE-AI-28 独立审查闸；知识卡随同一次发布 push 一起上去。
- 不逐卡提交：一批一个提交，避免提交风暴。
- 不碰其它路径：用 ``git commit -- <pathspec>`` 只提交知识资产，工作区里其它已暂存
  改动不会被卷进来。
- 不 amend / 不 rebase / 不改写历史。
- 合并/变基进行中直接拒绝（0 副作用），避免把别人的冲突解算混进知识提交。
- 不绕过 lane 主写门：commit 前自检 ``data/audit/lanes.jsonl``，存在他人 live
  lane 直接拒绝（0 副作用）；``--session-id`` 用于排除自己的 lane。

用法
----
::

    python scripts/knowledge_flush.py                # 入库（默认）
    python scripts/knowledge_flush.py --dry-run      # 只报告会提交什么
    python scripts/knowledge_flush.py --check        # 发布前置闸：有待入库资产 → 退出码 3
    python scripts/knowledge_flush.py --json         # 机器可读回执
    python scripts/knowledge_flush.py --inventory    # 分类统计（只读）
    python scripts/knowledge_flush.py --snapshot     # 私有快照（不提交、不推送）

退出码：0 = 已入库或无事可做；2 = 环境/校验错误（未提交）；3 = ``--check`` 有待入库资产。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path

MIN_CARD_BYTES = 40
KNOWLEDGE_PATHS = ("data/methods", "experiences")
IN_PROGRESS_MARKERS = (
    "MERGE_HEAD",
    "rebase-merge",
    "rebase-apply",
    "CHERRY_PICK_HEAD",
    "REVERT_HEAD",
)


class FlushError(RuntimeError):
    """环境/校验问题：调用方应为未提交状态。"""


def _git(root: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True,
            text=True,
            timeout=120,
        )
    except subprocess.TimeoutExpired as exc:  # 统一折算成 FlushError，调用方按未提交处理
        raise FlushError(f"git {' '.join(args)} 超时（120s）") from exc
    if check and proc.returncode != 0:
        raise FlushError(f"git {' '.join(args)} 失败: {proc.stderr.strip() or proc.stdout.strip()}")
    return proc


def repo_root(start: Path) -> Path:
    proc = _git(start, "rev-parse", "--show-toplevel", check=False)
    if proc.returncode != 0:
        raise FlushError(f"不在 git 仓库内: {start}")
    return Path(proc.stdout.strip())


def _pending(root: Path) -> list[tuple[str, str]]:
    """返回 [(status, relpath)]；status 为 porcelain 的 XY 两字符。"""
    proc = _git(
        root,
        "--no-optional-locks",
        "status",
        "--porcelain",
        "-z",
        "--untracked-files=all",
        "--",
        *KNOWLEDGE_PATHS,
    )
    return _status_rows(proc.stdout)


def _status_rows(out: str) -> list[tuple[str, str]]:
    rows: list[tuple[str, str]] = []
    i = 0
    while i < len(out):
        status = out[i : i + 2]
        i += 3  # XY + 空格
        end = out.find("\0", i)
        if end < 0:
            end = len(out)
        path = out[i:end]
        i = end + 1
        if status[0] in "RC" or status[1] in "RC":
            # 重命名/复制条目后跟原路径，跳过
            nxt = out.find("\0", i)
            i = len(out) if nxt < 0 else nxt + 1
        rows.append((status, path))
    return rows


def collect(root: Path) -> dict[str, object]:
    rows = _pending(root)
    cards: list[str] = []
    experiences: list[str] = []
    other: list[str] = []
    incomplete: list[str] = []
    too_small: list[str] = []
    for status, path in rows:
        if path.startswith("data/methods/") and path.endswith("/METHOD.md"):
            card_dir = (root / path).parent
            card_path = root / path
            is_new = "?" in status or status[:1] in {"A"}
            if is_new and card_path.is_file() and card_path.stat().st_size < MIN_CARD_BYTES:
                too_small.append(path)
                continue
            if not card_path.is_file() and "D" not in status:
                # 只有真的缺卡（半成品目录）才跳过；删除（工作区 " D" 或暂存 "D "）要照常入库
                incomplete.append(str(card_dir.relative_to(root)))
                continue
            cards.append(path)
        elif path.startswith("experiences/") and path.endswith(".md"):
            experiences.append(path)
        elif (
            path.startswith("experiences/") and path.count("/") == 1 and "." not in Path(path).name
        ):
            # 目录级未跟踪条目（unlikely with -uall，兜底）
            other.append(path)
        else:
            other.append(path)
    # 缺 METHOD.md 的半成品目录整体跳过，避免把写了一半的残片入库；
    # 卡片目录里的附属文件（qualification.json 等）留在 other 里，随卡一起提交
    half_baked = set(incomplete)
    kept: list[str] = []
    for path in other:
        parent = Path(path).parent
        if str(parent) in half_baked:
            continue
        if path.startswith("data/methods/") and not (root / parent / "METHOD.md").is_file():
            incomplete.append(str(parent))
            continue
        kept.append(path)
    other = kept
    return {
        "cards": sorted(cards),
        "experiences": sorted(experiences),
        "other": sorted(other),
        "incomplete": sorted(set(incomplete)),
        "too_small": sorted(too_small),
    }


def inventory(root: Path) -> dict[str, object]:
    """Read-only classification; never changes the raw Git clean/dirty fact."""
    rows = _status_rows(
        _git(
            root,
            "--no-optional-locks",
            "status",
            "--porcelain=v1",
            "-z",
            "--untracked-files=normal",
        ).stdout
    )
    # Git may collapse a whole untracked parent directory. Scope both projections
    # explicitly instead of assuming the displayed parent is a knowledge path.
    knowledge = _status_rows(
        _git(
            root,
            "--no-optional-locks",
            "status",
            "--porcelain=v1",
            "-z",
            "--untracked-files=normal",
            "--",
            *KNOWLEDGE_PATHS,
        ).stdout
    )
    other = _status_rows(
        _git(
            root,
            "--no-optional-locks",
            "status",
            "--porcelain=v1",
            "-z",
            "--untracked-files=normal",
            "--",
            ".",
            ":(exclude)data/methods",
            ":(exclude)experiences",
        ).stdout
    )
    found = collect(root)
    return {
        "git_status_entries": len(rows),
        "git_clean": not rows,
        "knowledge_status_entries": len(knowledge),
        "method_cards_pending": len(found["cards"]),
        "experience_cards_pending": len(found["experiences"]),
        "knowledge_extra_files": len(found["other"]),
        "incomplete_card_dirs": len(found["incomplete"]),
        "too_small_cards": len(found["too_small"]),
        "other_tracked_entries": sum(xy != "??" for xy, _ in other),
        "other_untracked_entries": sum(xy == "??" for xy, _ in other),
        "ownership_verified": False,
        "counts_may_differ_from_raw_due_to_directory_collapsing": len(knowledge) + len(other)
        != len(rows),
    }


def _stable_bytes(root: Path, rel: str) -> bytes:
    path = root / rel
    if path.resolve(strict=True) != path or path.is_symlink():
        raise FlushError(f"refusing symlink or noncanonical knowledge path: {rel}")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as f:
        before = os.fstat(f.fileno())
        if not stat.S_ISREG(before.st_mode):
            raise FlushError(f"not a regular file: {rel}")
        if before.st_size > 1024 * 1024:
            raise FlushError(f"knowledge file exceeds snapshot size bound: {rel}")
        data = f.read(1024 * 1024 + 1)
        if len(data) > 1024 * 1024:
            raise FlushError(f"knowledge file exceeds snapshot size bound: {rel}")
        after = os.fstat(f.fileno())

    def identity(info: os.stat_result) -> tuple[int, ...]:
        return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)

    if identity(before) != identity(after) or identity(after) != identity(path.lstat()):
        raise FlushError(f"knowledge changed during snapshot: {rel}")
    return data


def snapshot_new_cards(root: Path) -> dict[str, object]:
    """Preserve new complete cards independently; never commit, push or delete originals.

    Modified/deleted cards and cards with pending attachments are left for explicit
    reconciliation. A private snapshot is not a reviewed or published batch.
    """
    root = root.resolve(strict=True)
    found = collect(root)
    new = {p for xy, p in _pending(root) if xy == "??"}
    attached = {str(Path(p).parent) for p in found["other"]}
    ready = sorted(
        p
        for p in [*found["cards"], *found["experiences"]]
        if p in new and str(Path(p).parent) not in attached
    )
    base = root / "data" / "knowledge-batches"
    if _git(root, "check-ignore", str(base / "probe"), check=False).returncode:
        raise FlushError("private knowledge snapshot directory is not ignored")
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    if base.resolve() != base:
        raise FlushError("private knowledge snapshot directory is a symlink")
    dest = Path(tempfile.mkdtemp(prefix=".pending-", dir=base))
    entries = []
    for rel in ready:
        content = _stable_bytes(root, rel)
        out = dest / rel
        out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with out.open("xb") as f:
            os.fchmod(f.fileno(), 0o600)
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        entries.append(
            {"path": rel, "sha256": hashlib.sha256(content).hexdigest(), "bytes": len(content)}
        )
    receipt = {
        "schema": "lfl.knowledge_snapshot.v1",
        "source_head": _git(root, "rev-parse", "HEAD").stdout.strip(),
        "entries": entries,
        "preserved": len(entries),
        "deferred": len(found["cards"])
        + len(found["experiences"])
        + len(found["other"])
        - len(entries),
        "committed": False,
        "pushed": False,
    }
    with (dest / "manifest.json").open("x", encoding="utf-8") as f:
        os.fchmod(f.fileno(), 0o600)
        json.dump(receipt, f, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    final = base / ("batch-" + dest.name.removeprefix(".pending-"))
    dest.rename(final)
    return {**receipt, "snapshot": str(final.relative_to(root))}


def _in_progress(root: Path) -> str | None:
    git_dir = Path(_git(root, "rev-parse", "--git-dir").stdout.strip())
    if not git_dir.is_absolute():
        git_dir = root / git_dir
    for marker in IN_PROGRESS_MARKERS:
        if (git_dir / marker).exists():
            return marker
    return None


_LANE_TERMINAL = frozenset({"merged", "closed", "abandoned"})
# 与 lane_main_write_guard.STALE_AFTER_S 同步：空闲超时 + worktree 干净 → 失效回收。
_LANE_STALE_AFTER_S = 4 * 3600.0


def _main_worktree_root(root: Path) -> Path:
    """主工作树根：lane 相对 worktree 路径的解析基准。

    账本里的 ``worktree`` 可能是相对路径（如 ``.worktrees/<name>``），它相对**主仓根**。
    linked worktree 内运行时 ``root`` 是当前 worktree 的 toplevel，直接 ``root / rel``
    会落到 ``<worktree>/.worktrees/<name>``（必然不存在）→ 空闲超时且干净的 lane 全被
    判成 live，知识入库被永久挡住。取共享 common dir 的父目录（``.git`` 形态）作主仓根，
    口径与 ``lane_main_write_guard._main_repo_root`` 一致。
    """
    try:
        proc = _git(root, "rev-parse", "--path-format=absolute", "--git-common-dir", check=False)
    except FlushError:
        return root
    if proc.returncode != 0 or not proc.stdout.strip():
        return root
    common = Path(proc.stdout.strip())
    return common.parent if common.name == ".git" else common


def _worktree_state(path: Path) -> str:
    """worktree 现状分类：``git`` / ``gone`` / ``unknown``（EVO-20261123-d43138fc）。

    - ``git``：路径在且是 git 工作树（脏净另判）。
    - ``gone``：路径不存在，或存在但已不是 git 工作树（``/tmp`` 被清、worktree
      被 prune、路径被复用）。这种 lane 物理上已无写者，可回收。
    - ``unknown``：不是目录 / 不可读 / git 不可用或超时 —— 读不懂，按 live 处理。

    旧实现把 git 失败一律当 live，``/tmp`` worktree 消失的 lane 就永久挡住
    所有人的知识 flush，进而挡住所有推送（2026-11-23 实测被卡 4 小时）。
    """
    if not path.exists():
        return "gone"
    if not path.is_dir() or not os.access(path, os.R_OK | os.X_OK):
        return "unknown"
    try:
        probe = subprocess.run(
            ["git", "-C", str(path), "rev-parse", "--is-inside-work-tree"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    if probe.returncode != 0:
        # rev-parse 失败有两种：真的不再是工作树，或 git 拒绝/读不懂（safe.directory
        # 争议、.git 损坏）。有 .git 却读不出 → 不回收（fail-closed）。
        return "unknown" if (path / ".git").exists() else "gone"
    return "git" if probe.stdout.strip() == "true" else "gone"


def _lane_is_stale(
    row: dict[str, object], root: Path, now: datetime, *, base: Path | None = None
) -> bool:
    """空闲超时且 worktree 干净（或 worktree 已消失）→ 按失效回收。

    保守子集不变：脏树/时间戳读不懂/git 状态读不出 一律仍判 live。
    """
    raw = str(row.get("last_activity") or row.get("created_at") or "").strip()
    wt = str(row.get("worktree") or "").strip()
    if not raw or not wt:
        return False
    try:
        ts = datetime.fromisoformat(raw)
    except ValueError:
        return False
    if ts.tzinfo is None:
        return False
    if (now - ts).total_seconds() <= _LANE_STALE_AFTER_S:
        return False
    path = Path(wt)
    if not path.is_absolute():
        path = (base if base is not None else _main_worktree_root(root)) / path
    state = _worktree_state(path)
    if state != "git":
        # gone：已无写者；unknown：读不懂（fail-closed 按 live）
        return state == "gone"
    try:
        run = subprocess.run(
            ["git", "-C", str(path), "status", "--porcelain"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return run.returncode == 0 and not run.stdout.strip()


def _live_other_lanes(rows: list[object], root: Path, *, session_id: str) -> list[str]:
    """返回阻塞 flush 的他人 live lane 标识；账本结构不可读 → fail-closed。"""
    now = datetime.now(timezone.utc)  # noqa: UP017 — hook 跑系统 python3（3.9）
    # 账本 append-only：同一 lane 有多行，只认最新 version（否则历史 open 行会
    # 永久挡住；2026-11-09 实测被 selftest 的旧 open 行卡住）。
    latest: dict[str, dict] = {}
    for row in rows:
        if not isinstance(row, dict):
            raise FlushError("lane 账本存在非对象记录，按 fail-closed 拒绝入库")
        key = str(row.get("lane_id") or row.get("branch") or "")
        prev = latest.get(key)
        try:
            ver = int(row.get("version") or 0)
        except (TypeError, ValueError):
            ver = 0
        prev_ver = 0
        if prev is not None:
            try:
                prev_ver = int(prev.get("version") or 0)
            except (TypeError, ValueError):
                prev_ver = 0
        if prev is None or ver >= prev_ver:
            latest[key] = row
    out: list[str] = []
    base = _main_worktree_root(root)
    for row in latest.values():
        status = str(row.get("status") or "")
        if status in _LANE_TERMINAL:
            continue
        owner = str(row.get("owner_session_id") or "")
        if owner and session_id and owner == session_id:
            continue
        if _lane_is_stale(row, root, now, base=base):
            continue
        out.append(str(row.get("lane_id") or row.get("branch") or "?"))
    return out


def _lane_gate(root: Path, *, session_id: str = "") -> None:
    """入库前的 main 直写自检（EVO-20261109-b1dad92e P4）。

    本工具的 ``git commit`` 也是 main 直写，但不能走 execute_command 的命令闸
    （它由系统 cron/agent 直接调脚本）。口径与 lane 主写门一致：账本存在他人
    live lane → 拒绝（0 副作用）；账本不存在 → 视为无 lane；账本损坏/读不懂 →
    fail-closed。``session_id`` 用于排除自己的 lane（默认取 ``LFL_SESSION_ID``）。
    """
    audit = root / "data" / "audit"
    common = _git(root, "rev-parse", "--git-common-dir", check=False)
    if common.returncode == 0 and common.stdout.strip():
        common_dir = Path(common.stdout.strip())
        if not common_dir.is_absolute():
            common_dir = root / common_dir
        # linked worktree 的 data/ 是空的；账本在主仓 <common-parent>/data/audit
        candidate = common_dir.parent / "data" / "audit"
        if candidate.is_dir():
            audit = candidate
    ledger = audit / "lanes.jsonl"
    if not ledger.exists():
        return
    try:
        rows = [
            json.loads(line)
            for line in ledger.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
    except (OSError, json.JSONDecodeError) as exc:
        raise FlushError(f"lane 账本不可读/损坏，按 fail-closed 拒绝入库: {ledger}: {exc}") from exc
    blockers = _live_other_lanes(rows, root, session_id=session_id)
    if blockers:
        raise FlushError(
            "存在他人 live lane，知识入库的内部 commit 暂不执行（避免与他人合并闸"
            f"竞争）：{'、'.join(blockers[:5])}。等对方 lane 终态后重试"
            "（自己的 lane 用 --session-id 排除）。"
        )


def flush(root: Path, *, dry_run: bool = False, session_id: str = "") -> dict[str, object]:
    marker = _in_progress(root)
    if marker:
        raise FlushError(f"仓库处于进行中的操作（{marker}），先收尾再入库")
    found = collect(root)
    cards = found["cards"]
    experiences = found["experiences"]
    other = found["other"]
    pending_paths = [*cards, *experiences, *other]
    receipt: dict[str, object] = {
        "repo": str(root),
        "branch": _git(root, "rev-parse", "--abbrev-ref", "HEAD", check=False).stdout.strip(),
        "cards": len(cards),
        "experiences": len(experiences),
        "other": len(other),
        "pending": len(pending_paths),
        "incomplete": found["incomplete"],
        "too_small": found["too_small"],
        "committed": False,
        "commit": None,
    }
    if not pending_paths:
        return receipt
    if dry_run:
        receipt["paths"] = pending_paths
        return receipt

    # P4：入库的 commit 也是 main 直写；他人 live lane 存在时先不提交（0 副作用）。
    _lane_gate(root, session_id=session_id)

    # 只 add 本次要提交的精确文件集：跳过的半成品/过小卡不留在索引里，避免后续误提交
    _git(root, "add", "-A", "--", *pending_paths)
    staged = _git(root, "diff", "--cached", "--name-only", "-z", "--", *pending_paths).stdout
    if not staged.strip("\0"):
        return receipt
    message = (
        f"knowledge: 入库 {len(cards)} 张方法卡与 {len(experiences)} 条经验卡"
        f"（knowledge_flush {date.today().isoformat()}）"
    )
    # 逐个文件提交：--only 语义，工作区其它已暂存改动不会被卷进来
    commit = _git(root, "commit", "-m", message, "--", *pending_paths, check=False)
    if commit.returncode != 0:
        raise FlushError(f"git commit 失败: {commit.stderr.strip() or commit.stdout.strip()}")
    receipt["committed"] = True
    receipt["commit"] = _git(root, "rev-parse", "HEAD").stdout.strip()
    receipt["message"] = message
    return receipt


def _print_human(receipt: dict[str, object], *, quiet: bool) -> None:
    cards = receipt["cards"]
    experiences = receipt["experiences"]
    if receipt["committed"]:
        print(
            f"✅ knowledge_flush：已入库 {cards} 张方法卡 / {experiences} 条经验卡"
            f" → {str(receipt['commit'])[:12]}（{receipt['branch']}，未推送）"
        )
    elif receipt["pending"]:
        print(
            f"• knowledge_flush：待入库 {cards} 张方法卡 / {experiences} 条经验卡"
            f"（{receipt['pending']} 个文件，未提交）"
        )
    elif not quiet:
        print("✅ knowledge_flush：无待入库知识资产")
    for path in receipt.get("incomplete", []) or []:  # type: ignore[union-attr]
        print(f"  ⚠️ 缺少 METHOD.md，已跳过: {path}", file=sys.stderr)
    for path in receipt.get("too_small", []) or []:  # type: ignore[union-attr]
        print(f"  ⚠️ 卡片过小（<{MIN_CARD_BYTES}B），已跳过: {path}", file=sys.stderr)
    if receipt.get("paths"):
        for path in receipt["paths"]:  # type: ignore[index]
            print(f"  + {path}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="知识资产（方法卡/经验卡）批量入库")
    parser.add_argument("--root", default=".", help="仓库内任意路径（默认当前目录）")
    parser.add_argument("--dry-run", action="store_true", help="只报告，不提交")
    parser.add_argument("--check", action="store_true", help="有待入库资产时退出码 3（发布前置闸）")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--inventory", action="store_true", help="分类统计，不改变 Git 状态")
    mode.add_argument("--snapshot", action="store_true", help="独立保全新增卡，不提交或推送")
    parser.add_argument("--json", action="store_true", help="输出 JSON 回执")
    parser.add_argument("--quiet", action="store_true", help="无事可做时不输出")
    parser.add_argument(
        "--session-id",
        default=os.environ.get("LFL_SESSION_ID", ""),
        help="当前会话 id（lane 自检时排除自己的 lane；默认取 LFL_SESSION_ID）",
    )
    args = parser.parse_args(argv)
    if (args.inventory or args.snapshot) and (args.dry_run or args.check):
        parser.error("--inventory/--snapshot cannot be combined with --check/--dry-run")

    try:
        root = repo_root(Path(args.root).resolve())
        if args.inventory or args.snapshot:
            result = inventory(root) if args.inventory else snapshot_new_cards(root)
            print(json.dumps(result, ensure_ascii=False))
            return 0
        receipt = flush(
            root,
            dry_run=args.dry_run or args.check,
            session_id=args.session_id,
        )
    except (FlushError, OSError) as exc:
        print(f"❌ knowledge_flush: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(receipt, ensure_ascii=False))
    else:
        _print_human(receipt, quiet=args.quiet)
    if args.check and receipt["pending"]:
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
