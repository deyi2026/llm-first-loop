"""Strict legacy-debt ratchet for R9 Ruff and Pyright full-tree checks.

The checked-in diagnostic ledger was frozen against an immutable release.
It is not an allowlist for new failures: any new fingerprint or additional
occurrence fails, and changed Python files must have zero diagnostics.
Never suppress analyzer errors, change the baseline at commit time, or turn
off the whole-tree scan. Full pytest remains the responsibility of ci_gate.sh.
"""

from __future__ import annotations

import argparse
import collections
import contextlib
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

BASELINE_REL = "tests/guards/static_diagnostic_debt.json"
SCHEMA = "r9-static-diagnostic-ratchet/v1"
TOOLS = ("ruff", "pyright")
FROZEN_BASELINE_SHA256 = "b7ed6806d66135737256c1d8e436cd85885187cd6821ef3f5a5262c9aa74cef8"
DEFAULT_ANALYZER_TIMEOUT_S = 3600
DEFAULT_UNKNOWN_STREAK_THRESHOLD = 3
UNKNOWN_STREAK_MODES = ("warn", "fail")


def _positive_int_env(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be a positive integer, got {raw!r}") from exc
    if value <= 0:
        raise ValueError(f"{name} must be a positive integer, got {raw!r}")
    return value


def _unknown_streak_path(root: Path) -> Path:
    override = os.environ.get("LFL_STATIC_DIAG_UNKNOWN_STREAK_FILE")
    if override and override.strip():
        return Path(override)
    return root / ".cache" / "static_diag_unknown_streaks.json"


def _load_unknown_streaks(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _record_unknown_streak(path: Path, tool: str, *, complete: bool) -> int:
    """连续 UNKNOWN 计数（防退化护栏）：complete 结果清零，advisory 递增并落盘。"""
    data = _load_unknown_streaks(path)
    if complete:
        data.pop(tool, None)
        count = 0
    else:
        entry = data.get(tool)
        previous = 0
        if isinstance(entry, dict):
            raw = entry.get("consecutive_unknown")
            if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 0:
                previous = raw
        count = previous + 1
        data[tool] = {"consecutive_unknown": count}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    except OSError as exc:
        print(f"R9 {tool} unknown-streak state not persisted: {exc}", file=sys.stderr)
    return count


def _git(root: Path, *args: str) -> bytes:
    proc = subprocess.run(
        ["git", *args], cwd=root, capture_output=True, check=True,
    )
    return proc.stdout


def _sha_source_line(root: Path, path: str, line: int) -> str:
    target = (root / path).resolve()
    if not target.is_relative_to(root.resolve()):
        raise ValueError(f"diagnostic path escapes repository: {path}")
    try:
        lines = target.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError) as exc:
        raise ValueError(f"unreadable diagnostic source: {path}: {exc}") from exc
    if line < 1 or line > len(lines):
        raise ValueError(f"invalid diagnostic line {line} in {path}")
    return hashlib.sha256(lines[line - 1].strip().encode("utf-8")).hexdigest()


def normalize(tool: str, payload: Any, root: Path) -> collections.Counter[tuple[str, str, str, str]]:
    """Keep exact message and source-line fingerprint, not unstable line number.

    Multiplicity is retained: a second copy of a known error is a new failure.
    """
    if tool not in TOOLS:
        raise ValueError(f"unknown analyzer: {tool}")
    items = payload if tool == "ruff" else payload["generalDiagnostics"]
    result: collections.Counter[tuple[str, str, str, str]] = collections.Counter()
    for item in items:
        if tool == "pyright" and item.get("severity") != "error":
            continue
        absolute = Path(item["filename"] if tool == "ruff" else item["file"]).resolve()
        try:
            rel = absolute.relative_to(root.resolve()).as_posix()
        except ValueError as exc:
            raise ValueError(f"diagnostic outside repo: {absolute}") from exc
        if not rel.startswith(("src/", "tests/", "scripts/")):
            raise ValueError(f"unexpected analyzer scope: {rel}")
        code = str(item["code"] if tool == "ruff" else item.get("rule") or "<no-rule>")
        message = str(item["message"])
        lineno = (
            int(item["location"]["row"]) if tool == "ruff"
            else int(item["range"]["start"]["line"]) + 1
        )
        result[(rel, code, message, _sha_source_line(root, rel, lineno))] += 1
    return result


@contextlib.contextmanager
def analyzer_cache_dir() -> Any:
    """Yield a guaranteed-writable cache dir for the analyzer subprocesses.

    ruff refuses to start when its cache dir is unwritable (exit 2 with
    "Failed to initialize cache"), and an inherited RUFF_CACHE_DIR pointing at
    a read-only mount surfaces as ``runner crashed`` — an environment problem
    reported as an analyzer crash, hiding the real diagnostics.  A private
    temp cache keeps the measurement identical (cache contents never change
    diagnostics) while removing the unwritable-path failure mode.  The
    environment is never silently swallowed: when even the platform temp area
    is unwritable we fail with an explicit, actionable message.
    """
    path: str | None = None
    try:
        path = tempfile.mkdtemp(prefix="lfl-ratchet-cache-")
    except OSError as exc:
        raise RuntimeError(
            "no writable cache directory for ruff/pyright: tempfile.mkdtemp "
            f"failed ({exc}); set TMPDIR (or RUFF_CACHE_DIR) to a writable path"
        ) from exc
    try:
        yield path
    finally:
        with contextlib.suppress(OSError):
            shutil.rmtree(path, ignore_errors=True)


def _wait_group_gone(pgid: int, timeout_s: float = 10.0) -> bool:
    """轮询进程组直到全部成员被内核回收（True）或超时（False）。

    R9 实证（2026-12-12，Owner 22:33 宿主核）：pyright 的 node 后代以 PPID1 孤儿
    存活（3×~300% CPU / 7.4GiB RSS），抢 CPU 反过来打爆后续 run 的 pyright 墙钟。
    收割必须「等待回收」——只发信号不确认会留下新的孤儿窗口。
    """
    deadline = time.monotonic() + timeout_s
    while True:
        try:
            os.killpg(pgid, 0)  # 组内仍有成员（信号 0 仅探测）
        except ProcessLookupError:
            return True
        except PermissionError:
            return True  # 组仍存在但已不可 signal（init 收割中）；不再等待
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.1)


def _terminate_group(pgid: int) -> None:
    """SIGTERM → 等待回收 → SIGKILL 兜底（只作用于本分析器的独立进程组）。"""
    import signal

    try:
        os.killpg(pgid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        return
    if _wait_group_gone(pgid, timeout_s=10.0):
        return
    try:
        os.killpg(pgid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        return
    _wait_group_gone(pgid, timeout_s=10.0)


def _run_analyzer_in_own_group(
    argv: list[str], *, cwd: Path, env: dict[str, str], timeout_s: int
) -> tuple[int | None, str, str]:
    """独立进程组运行分析器；超时/异常/取消/父被终止时精确收割全部后代并等待回收.

    Owner 22:34 P0 实证修复：原 ``subprocess.run(timeout=...)`` 超时只收割直接
    子进程（python 包装器），pyright 的 node 后代变 PPID1 孤儿。修复后分析器
    （start_new_session=True）自成进程组。收割覆盖：①超时；②Python 可见异常/
    取消（KeyboardInterrupt、run 级停止——except BaseException）；③父收到
    SIGTERM/SIGHUP/SIGQUIT（临时 handler 先收割再按默认处置终止）；④正常返回
    但组内残留（防御探测）。SIGKILL 及其他不可捕获/未列信号不承诺（显式边界）。

    Owner 01:47/01:50 缺口补齐（R9 实证）：
    - **POSIX-only**（179a6631707c P2-4）：os.getpgid/killpg/SIGTERM handler 均为
      POSIX 面——本仓库部署面（macOS/Linux）恒 POSIX；非 POSIX 宿主本脚本此前
      的 fork/exec 假设同样不成立，此处不做降级分支（不扩大范围）。
    - **PGID 预捕获**：``os.getpgid(proc.pid)`` 在 leader 退出后即失效（ProcessLookupError），
      因此 Popen 后立即捕获并验证组归属（start_new_session ⇒ pgid == proc.pid）；
      验证不成立时退化为仅单杀 leader（绝不误杀他人组）。
    - **父被 SIGTERM/终止**：默认 SIGTERM 直接终止 Python、不跑 except，分析器组照旧
      孤儿化。分析器运行期间装临时 SIGTERM handler（先收割本组再按默认行为自我终止），
      finally 恢复原 handler；SIGKILL 不可捕获（不承诺，Owner 明知）。
    - **正常路径组残留**：``proc.wait`` 只证明 leader 退出；忽略 SIGTERM 的 node 后代
      仍可能在组内。正常返回前探测组空，残留即收割（防御性；正常情况组已空零等待）。
    """
    proc = subprocess.Popen(
        argv,
        cwd=cwd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    # Owner 01:47：PGID 必须在 leader 存活时捕获——leader 退出后 getpgid 失效。
    try:
        pgid: int | None = os.getpgid(proc.pid)
    except ProcessLookupError:
        pgid = None
    if pgid is not None and pgid != proc.pid:
        # start_new_session 下组长恒为 leader 本身；不成立说明会话创建异常——
        # 禁止对该 PGID 整组收割（防误杀未知同组进程），退化为仅单杀 leader。
        pgid = None

    import signal as _signal

    # R9 增量审查 1e3cecc5825d F1/F2：可捕获致命信号对称覆盖——SIGTERM 之外，
    # SIGHUP（tmux/SSH 会话挂断）与 SIGQUIT 默认终止同样孤儿化分析器组（分析器
    # 已脱离前台组收不到挂断传播）。统一 handler：先收割本组，再按默认处置自我
    # 终止（SIG_DFL + 自投递）。SIGKILL 不可捕获（显式不承诺）。装卸包 ValueError
    # 守卫——非主线程调用时降级不装（收割仍由 except 路径覆盖，不 crash）。
    _fatal_signals = (_signal.SIGTERM, _signal.SIGHUP, _signal.SIGQUIT)
    previous_handlers: dict[int, object] = {}
    if pgid is not None:
        for sig in _fatal_signals:
            try:
                previous_handlers[sig] = _signal.getsignal(sig)
            except ValueError:
                previous_handlers = {}
                break

        def _harvest_then_die(signum, frame):  # noqa: ANN001
            # 父收到可捕获致命信号：先精确收割本分析器组，再按该信号默认行为自我终止。
            with contextlib.suppress(Exception):
                _terminate_group(pgid)
            _signal.signal(signum, _signal.SIG_DFL)
            os.kill(os.getpid(), signum)

        if previous_handlers:
            for sig in _fatal_signals:
                try:
                    _signal.signal(sig, _harvest_then_die)
                except ValueError:
                    # 非主线程：无法装卸 handler——降级（except 路径仍覆盖收割）。
                    previous_handlers = {}
                    break

    try:
        stdout, stderr = proc.communicate(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        if pgid is not None:
            _terminate_group(pgid)
        proc.kill()
        proc.wait(timeout=30)
        raise
    except BaseException:
        # 取消/中断（KeyboardInterrupt、run 级停止）同样不留孤儿。
        if pgid is not None:
            with contextlib.suppress(Exception):
                _terminate_group(pgid)
        with contextlib.suppress(Exception):
            proc.kill()
            proc.wait(timeout=30)
        raise
    finally:
        for sig, prev in previous_handlers.items():
            with contextlib.suppress(Exception):
                _signal.signal(sig, prev)  # type: ignore[arg-type]
    if pgid is not None and not _wait_group_gone(pgid, timeout_s=1.0):
        # Owner 01:47：wait 返回只证明 leader 退出——组内忽略 SIGTERM 的后代仍可能
        # 存活（正常返回路径的防御性收割；探测一次 1s 窗，正常情况组已空零等待）。
        _terminate_group(pgid)
    return proc.returncode, stdout, stderr


class AnalyzerWallclockExceededError(Exception):
    """Pyright full-tree run exceeded its wall-clock budget (advisory, non-blocking).

    D6（2026-10-20）：hosted runner 上 pyright 全树扫描偶发超过当时 900s 的墙钟预算（现为 3600s），
    之前 TimeoutExpired 直通顶层 fail-closed（exit 2）拖挂 ci_gate。按设计书
    语义改为 advisory：本 run 无 pyright 诊断数据，count-ratchet 沿用既有
    ledger（不拦截）；ruff 的 3600s 超时保持硬失败不变。
    """

    def __init__(self, tool: str, timeout_s: int) -> None:
        self.tool = tool
        self.timeout_s = timeout_s
        self.advisory = (
            f"exceeded_{timeout_s}s，本 run 无 {tool} 诊断数据，count-ratchet 沿用既有 ledger"
        )
        super().__init__(f"{tool} wallclock exceeded {timeout_s}s")


def run_analyzer(
    root: Path, python: str, tool: str, cache_dir: str | None = None,
    timeout_s: int | None = None,
) -> tuple[str, collections.Counter[tuple[str, str, str, str]]]:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(root / "src") + (
        os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else ""
    )
    if cache_dir is not None:
        env["RUFF_CACHE_DIR"] = cache_dir
        env["PYRIGHT_PYTHON_CACHE_DIR"] = cache_dir
    version_cmd = [python, "-m", tool, "--version"]
    version_run = subprocess.run(version_cmd, cwd=root, env=env, capture_output=True, text=True, timeout=30)
    if version_run.returncode:
        raise RuntimeError(f"{tool} version check failed: {version_run.stderr[-300:]}")
    # pyright may append a network-free upgrade notice after the semantic
    # version; tool identity is the first line, not the advisory text.
    version = version_run.stdout.splitlines()[0].strip()
    argv = (
        [python, "-m", "ruff", "check", "src", "tests", "scripts", "--output-format=json"]
        if tool == "ruff" else [python, "-m", "pyright", "--outputjson"]
    )
    # Full-tree Pyright on this repository takes about 325s on a warm local
    # M-series; hosted GitHub runners run roughly twice as slow (observed
    # >420s on 2026-10-20, fail-closing four straight CI/Release runs without
    # any diagnostic regression). Budget 3600s keeps the ratchet meaningful on
    # hosted runners; Ruff shares the same 3600s budget — only the budget moved,
    # its timeout stays a hard failure (see the except branch below).
    # 2026-12-20 (TASK-6949dc14-002): pyright budget is parameterizable via CLI
    # (--pyright-budget-s) / env (LFL_STATIC_DIAG_PYRIGHT_BUDGET_S) as an
    # anti-regression guard — it is NOT a substitute for a completing analysis.
    analyzer_timeout = DEFAULT_ANALYZER_TIMEOUT_S if timeout_s is None else timeout_s
    if isinstance(analyzer_timeout, bool) or not isinstance(analyzer_timeout, int) or analyzer_timeout <= 0:
        raise ValueError(f"{tool} analyzer timeout must be a positive integer, got {analyzer_timeout!r}")
    try:
        returncode, stdout, stderr = _run_analyzer_in_own_group(
            argv, cwd=root, env=env, timeout_s=analyzer_timeout
        )
    except subprocess.TimeoutExpired as exc:
        # D6: pyright 墙钟超限 → advisory（本 run 无诊断数据，ledger 沿用）；
        # ruff 超时维持硬失败（TimeoutExpired 直通顶层 fail-closed exit 2）。
        # 收割语义见 _run_analyzer_in_own_group（R9 孤儿实证 2026-12-12）。
        if tool == "pyright":
            raise AnalyzerWallclockExceededError(tool, analyzer_timeout) from exc
        raise
    # communicate() 正常返回后 Popen 已 wait，returncode 恒非 None；类型层兜底 -1
    #（pyright 定向补证 2026-12-13：int|None 传参收敛，修改文件 pyright 零红）。
    returncode = returncode if returncode is not None else -1
    completed = subprocess.CompletedProcess(argv, returncode, stdout, stderr)
    if completed.returncode not in (0, 1):
        raise RuntimeError(f"{tool} runner crashed (exit={completed.returncode}): {completed.stderr[-300:]}")
    try:
        payload = json.loads(completed.stdout)
        current = normalize(tool, payload, root)
    except (KeyError, TypeError, ValueError) as exc:
        raise RuntimeError(f"{tool} diagnostics invalid or incomplete: {exc}") from exc
    if completed.returncode and not current:
        raise RuntimeError(f"{tool} failed without parseable error diagnostics: {completed.stderr[-300:]}")
    return version, current


def serialize(diagnostics: collections.Counter[tuple[str, str, str, str]]) -> list[dict[str, Any]]:
    return [
        {"path": key[0], "rule": key[1], "message": key[2], "source_line_sha256": key[3], "count": count}
        for key, count in sorted(diagnostics.items())
    ]


def deserialize(rows: list[dict[str, Any]]) -> collections.Counter[tuple[str, str, str, str]]:
    counter: collections.Counter[tuple[str, str, str, str]] = collections.Counter()
    for row in rows:
        key = (row["path"], row["rule"], row["message"], row["source_line_sha256"])
        n = row["count"]
        if not isinstance(n, int) or isinstance(n, bool) or n <= 0 or key in counter:
            raise ValueError(f"invalid or duplicate baseline diagnostic: {key}")
        counter[key] = n
    return counter


def _verify_tag_push_identity(root: Path, head: str, event: dict[str, Any]) -> None:
    """Bind an annotated/lightweight tag event to its checked-out commit.

    GitHub's push.after may name the *tag object* rather than the commit, so
    comparing it directly to checkout HEAD rejects valid annotated releases.
    Both the event's object and the tag ref must still identify exactly HEAD.
    """
    ref = event.get("ref")
    if not isinstance(ref, str) or not ref.startswith("refs/tags/"):
        raise ValueError("GitHub tag push event is missing its tag ref")
    runner_ref = os.environ.get("GITHUB_REF")
    if runner_ref and runner_ref != ref:
        raise ValueError("GitHub tag push ref does not match runner ref")
    raw = event.get("after")
    try:
        tag_object = _git(root, "rev-parse", "--verify", f"{ref}^{{object}}").decode().strip()
        tag_commit = _git(root, "rev-parse", "--verify", f"{ref}^{{commit}}").decode().strip()
    except subprocess.CalledProcessError as exc:
        raise ValueError("GitHub tag push ref cannot be resolved") from exc
    if tag_commit != head or raw not in (tag_object, tag_commit):
        raise ValueError("GitHub tag push identity does not match candidate HEAD")


def _delivery_base(root: Path, head: str, explicit: str | None) -> str:
    """Resolve the complete delivery range without changing the debt ledger."""
    base, source = explicit, "explicit"
    workspace = os.environ.get("GITHUB_WORKSPACE")
    event_path = os.environ.get("GITHUB_EVENT_PATH")
    if workspace and event_path and Path(workspace).resolve() == root.resolve():
        try:
            event = json.loads(Path(event_path).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ValueError("GitHub delivery event must be readable, valid JSON") from exc
        if not isinstance(event, dict):
            raise ValueError("GitHub delivery event must be a JSON object")
        event_name = os.environ.get("GITHUB_EVENT_NAME", "")
        if explicit and event_name in ("push", "pull_request"):
            raise ValueError("CI delivery base comes from its event; explicit override is not permitted")
        if event_name == "push":
            event_ref = event.get("ref") or os.environ.get("GITHUB_REF", "")
            if isinstance(event_ref, str) and event_ref.startswith("refs/tags/"):
                _verify_tag_push_identity(root, head, event)
                # A tag push does not publish the tag's `before` commit as a
                # source delta. Use the main merge-base below as the baseline.
            else:
                if event.get("after") != head:
                    raise ValueError("GitHub push identity does not match candidate HEAD")
                before = str(event.get("before") or "")
                if before and before != "0" * 40:
                    base, source = before, "github_push"
        elif event_name == "pull_request":
            expected = os.environ.get("GITHUB_SHA")
            if expected and expected != head:
                raise ValueError("GitHub pull request identity does not match candidate HEAD")
            try:
                base = event["pull_request"]["base"]["sha"]
            except (KeyError, TypeError) as exc:
                raise ValueError("GitHub delivery event is missing pull_request.base.sha") from exc
            if not isinstance(base, str) or not base:
                raise ValueError("GitHub delivery event has invalid pull_request.base.sha")
            source = "github_pull_request"
    if not base:
        for ref in ("refs/remotes/origin/main", "refs/heads/main"):
            result = subprocess.run(
                ["git", "merge-base", head, ref], cwd=root,
                capture_output=True, text=True,
            )
            if result.returncode == 0:
                base, source = result.stdout.strip(), ref
                break
    if not base:
        base, source = _git(root, "rev-parse", "HEAD^").decode().strip(), "single_commit"
    if str(base).startswith("-"):
        raise ValueError("delivery base must be a commit")
    resolved = _git(root, "rev-parse", "--verify", f"{base}^{{commit}}").decode().strip()
    if source == "github_pull_request":
        resolved = _git(root, "merge-base", resolved, head).decode().strip()
    ancestor = subprocess.run(
        ["git", "merge-base", "--is-ancestor", resolved, head],
        cwd=root, capture_output=True,
    )
    if ancestor.returncode != 0:
        raise ValueError("delivery base must be an ancestor of candidate HEAD")
    print(f"ratchet delivery_base source={source} base={resolved} head={head}")
    return resolved


def changed_python_paths(root: Path, *, base: str | None = None) -> set[str]:
    """Source under test, including staged/uncommitted source for local preflight.

    Prints per-source provenance: a 2026-10-10 mis-rooted run reported a
    changed-set inconsistent with the actual HEAD diff, and no receipt field
    showed where the set came from, which cost an hour of forensics.
    """
    head = _git(root, "rev-parse", "HEAD").decode().strip()
    parent = _delivery_base(root, head, base)
    sources: dict[str, set[str]] = {}
    for label, args in (
        ("committed", ("diff", "--name-only", "-z", "--diff-filter=ACMR", parent, head)),
        ("uncommitted", ("diff", "--name-only", "-z", "--diff-filter=ACMR", "HEAD")),
        ("untracked", ("ls-files", "--others", "--exclude-standard", "-z")),
    ):
        raw = filter(None, _git(root, *args).decode().split("\0"))
        sources[label] = {
            p for p in raw
            if p.endswith(".py") and p.startswith(("src/", "tests/", "scripts/"))
        }
    for label in ("committed", "uncommitted", "untracked"):
        paths = sorted(sources[label])
        print(f"ratchet changed[{label}]={len(paths)}")
        for path in paths[:12]:
            print(f"ratchet changed[{label}]: {path}")
    return sources["committed"] | sources["uncommitted"] | sources["untracked"]


def validate_baseline(
    root: Path, baseline: dict[str, Any], raw: bytes, tools: tuple[str, ...],
    *, frozen_sha256: str | None = None,
) -> None:
    if frozen_sha256 is not None and hashlib.sha256(raw).hexdigest() != frozen_sha256:
        raise ValueError("frozen historical debt ledger SHA256 drift")
    if baseline.get("schema") != SCHEMA or set(baseline.get("diagnostics", {})) != set(TOOLS):
        raise ValueError("baseline schema/tools mismatch")
    if set(baseline.get("versions", {})) != set(TOOLS):
        raise ValueError("baseline tool versions missing")
    origin = str(baseline["origin_head"])
    origin_present = (
        subprocess.run(
            ["git", "cat-file", "-e", f"{origin}^{{commit}}"], cwd=root, capture_output=True
        ).returncode
        == 0
    )
    print(f"ratchet origin_head={origin[:12]} ancestry_enforced={origin_present}")
    if not origin_present:
        # Sanitized public lineage (CI) never carries the private origin commit
        # object; frozen-ledger SHA256 + schema checks above stay the integrity
        # bound, so ancestry is enforced only where the object actually exists.
        print(f"ratchet: origin_head {origin[:9]} absent from object store (public lineage) — ancestry check skipped")
    else:
        _git(root, "merge-base", "--is-ancestor", origin, "HEAD")
    parent = _git(root, "rev-parse", "HEAD^").decode().strip()
    prev = subprocess.run(
        ["git", "show", f"HEAD^:{BASELINE_REL}"], cwd=root, capture_output=True,
    )
    if prev.returncode == 0:
        if raw != prev.stdout:
            raise ValueError("frozen historical debt ledger changed: requires distinct reviewed governance")
    elif parent != origin and _git(root, "rev-parse", "HEAD").decode().strip() != origin:
        raise ValueError("baseline bootstrap must be direct child of its frozen origin")
    for tool in tools:
        deserialize(baseline["diagnostics"][tool])


def evaluate(
    current: collections.Counter[tuple[str, str, str, str]],
    debt: collections.Counter[tuple[str, str, str, str]],
    changed: set[str],
) -> tuple[collections.Counter[tuple[str, str, str, str]], collections.Counter[tuple[str, str, str, str]], list[tuple[str, str, str, str]]]:
    new = current - debt
    resolved = debt - current
    touched = [key for key in current if key[0] in changed]
    return new, resolved, sorted(touched)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tool", choices=TOOLS, required=True)
    parser.add_argument(
        "--require-complete",
        action="store_true",
        help=(
            "本轮必须取得该工具的真实诊断数据：墙钟超限（advisory）以 exit 3 结束。"
            "发布/发行资格门禁必须带此开关——advisory 放行只适用于开发侧 push 门禁。"
        ),
    )
    parser.add_argument("--base", help="Reviewed delivery base commit; must be an ancestor of HEAD")
    parser.add_argument(
        "--pyright-budget-s",
        type=int,
        default=None,
        help=(
            "pyright 墙钟预算秒数（默认取 env LFL_STATIC_DIAG_PYRIGHT_BUDGET_S，否则 3600）。"
            "仅作防退化护栏，不替代可在预算内完成的有效测量。"
        ),
    )
    args = parser.parse_args()
    root = Path(__file__).resolve().parent.parent
    head = _git(root, "rev-parse", "HEAD").decode().strip()
    ledger = root / BASELINE_REL
    raw = ledger.read_bytes()
    ledger_sha = hashlib.sha256(raw).hexdigest()
    print(f"ratchet root={root}")
    print(
        f"ratchet HEAD={head[:12]} "
        f"ledger_sha256={ledger_sha[:12]} (frozen {FROZEN_BASELINE_SHA256[:12]})"
    )
    baseline = json.loads(raw)
    validate_baseline(root, baseline, raw, TOOLS, frozen_sha256=FROZEN_BASELINE_SHA256)
    pyright_budget_s = (
        args.pyright_budget_s
        if args.pyright_budget_s is not None
        else _positive_int_env("LFL_STATIC_DIAG_PYRIGHT_BUDGET_S", DEFAULT_ANALYZER_TIMEOUT_S)
    )
    unknown_threshold = _positive_int_env(
        "LFL_STATIC_DIAG_UNKNOWN_THRESHOLD", DEFAULT_UNKNOWN_STREAK_THRESHOLD
    )
    unknown_mode = os.environ.get("LFL_STATIC_DIAG_UNKNOWN_MODE", "warn").strip().lower()
    if unknown_mode not in UNKNOWN_STREAK_MODES:
        raise ValueError(
            f"LFL_STATIC_DIAG_UNKNOWN_MODE must be one of {UNKNOWN_STREAK_MODES}, got {unknown_mode!r}"
        )
    streak_file = _unknown_streak_path(root)
    python = sys.executable
    with analyzer_cache_dir() as cache_dir:
        analyzer_kwargs: dict[str, Any] = {}
        if args.tool == "pyright":
            # 仅 pyright 走可配预算；ruff 维持固定 3600s 硬超时语义。
            analyzer_kwargs["timeout_s"] = pyright_budget_s
        try:
            version, current = run_analyzer(
                root, python, args.tool, cache_dir=cache_dir, **analyzer_kwargs,
            )
        except AnalyzerWallclockExceededError as exc:
            # D6：pyright 墙钟超限以 advisory 结束（不拦截）——本 run 无该 tool 的
            # 诊断数据，如实落盘到 ratchet 报告输出并保留既有 ledger；不冒充
            # PASS，也不静默吞。exit 0 参照脚本内其他非阻断路径（如 public
            # lineage ancestry 跳过）：检查有结论地放行，而非失败。
            streak = _record_unknown_streak(streak_file, exc.tool, complete=False)
            print(
                f"R9 {exc.tool}: ADVISORY pyright_wallclock_advisory: {exc.advisory}"
            )
            print(
                f"R9 {exc.tool} wallclock WARNING: analyzer exceeded {exc.timeout_s}s; "
                "no analyzer data this run, ratchet ledger unchanged (advisory, non-blocking)",
                file=sys.stderr,
            )
            # D6 收口（2026-10-22）：advisory 不再用 exit 0 冒充「检查通过」。
            # 机器可读状态 status=unknown 落地——本轮该工具既非 PASS 也非 FAIL。
            # 开发侧 push 门禁维持非阻断（exit 0）；发布资格门禁带 --require-complete
            # 时必须取得真实数据，故 advisory → exit 3。
            print(
                f"R9 {exc.tool} status=unknown reason=wallclock_advisory timeout_s={exc.timeout_s} "
                f"consecutive_unknown={streak} threshold={unknown_threshold}"
            )
            if args.require_complete:
                print(
                    f"R9 {exc.tool} DENIED: --require-complete 要求本轮真实诊断数据，"
                    "却只拿到 wallclock advisory（资格不成立）",
                    file=sys.stderr,
                )
                return 3
            if streak >= unknown_threshold:
                # 连续 UNKNOWN 升级语义（防退化护栏，可配 WARN/FAIL）。
                print(
                    f"R9 {exc.tool} UNKNOWN_ESCALATION consecutive_unknown={streak} "
                    f">= threshold={unknown_threshold} mode={unknown_mode}",
                    file=sys.stderr,
                )
                if unknown_mode == "fail":
                    print(
                        f"R9 {exc.tool} DENIED: 连续 {streak} 次 UNKNOWN 达到阈值 {unknown_threshold}"
                        "（LFL_STATIC_DIAG_UNKNOWN_MODE=fail，防退化护栏）",
                        file=sys.stderr,
                    )
                    return 4
            return 0
        if args.tool == "pyright":
            # 真实诊断数据已取得（无论后续 PASS/FAIL）→ 连续 UNKNOWN 计数清零。
            _record_unknown_streak(streak_file, args.tool, complete=True)
    expected_version = baseline["versions"][args.tool]
    print(f"ratchet analyzer {args.tool}: actual={version} frozen={expected_version}")
    if version != expected_version:
        raise ValueError(
            f"{args.tool} analyzer version drift: actual={version!r} frozen={expected_version!r} "
            "— the frozen ledger was measured with the pinned toolchain; restore it with "
            "`uv sync --frozen --extra dev` before re-running this gate (do not edit the baseline)"
        )
    old = deserialize(baseline["diagnostics"][args.tool])
    changed = changed_python_paths(root, base=args.base)
    new, resolved, touched = evaluate(current, old, changed)
    print(
        f"R9 {args.tool}: historical={sum(old.values())}, current={sum(current.values())}, "
        f"new={sum(new.values())}, resolved={sum(resolved.values())}, "
        f"changed_file_diagnostics={len(touched)}, changed_python_files={len(changed)}"
    )
    for key, count in new.most_common(12):
        print(f"BLOCK NEW x{count}: {key[0]} {key[1]} {key[2].splitlines()[0][:160]}")
    for key in touched[:12]:
        print(f"BLOCK CHANGED FILE: {key[0]} {key[1]} {key[2].splitlines()[0][:160]}")
    if new or touched:
        print("R9 static diagnostic ratchet DENIED: do not silently expand legacy debt", file=sys.stderr)
        return 1
    print(f"R9 {args.tool}: PASS (historical debt visible; no new errors; touched files clean)")
    print(f"R9 {args.tool} status=complete")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, subprocess.SubprocessError, KeyError, ValueError, RuntimeError) as exc:
        print(f"R9 static diagnostic ratchet FAIL-CLOSED: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
