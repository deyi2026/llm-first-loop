"""Bounded read-only GitHub CI wait for JobRegistry + schedule(job_terminal).

This is a wake hint, NOT a review, CI qualification or merge credential. A
Worker must still use the existing protected merge path after it wakes.
Public GitHub API only: no Host signing/merge token is passed to a Worker.
"""
from __future__ import annotations

import argparse
import base64
import http.client
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

# Direct-script execution (`python3 <root>/scripts/ci_terminal_wait.py`, the
# form pinned by coordinator_ci.ci_wait_spec) has sys.path[0] = this script's
# directory, so the companion import must self-root to the script's own
# project tree — never to the caller's cwd or PYTHONPATH. The observer is
# cwd-bound to the accepted task workspace by design; its code source must
# stay pinned to the trusted running version.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.premerge_host import (  # noqa: E402  # review P2-2：公共门面，不再触私有名
    REPO_ID,
    HostHoldError,
    NoRedirectHandler,
    is_sha_hex,
)

_POLICY = "docs/governance/required-ci-checks.json"
_REQUIRED_PURPOSES = {"test", "security_scan", "managed_evidence", "privacy", "architecture"}
_MAX_BYTES = 2 * 1024 * 1024


class PublicCIReader:
    """Fixed-origin, bounded public API reader; no credentials or redirects."""

    def __init__(self, repo: str) -> None:
        if not REPO_ID.fullmatch(repo) or any(part in (".", "..") for part in repo.split("/")):
            raise HostHoldError("repo_invalid")
        self.repo = repo

    def get(self, path: str) -> dict[str, Any]:
        request = urllib.request.Request(
            f"https://api.github.com/repos/{self.repo}/{path}",
            headers={"Accept": "application/vnd.github+json", "User-Agent": "lfl-ci-terminal-wait"},
        )
        try:
            with urllib.request.build_opener(NoRedirectHandler()).open(request, timeout=8) as response:
                raw = response.read(_MAX_BYTES + 1)
            if len(raw) > _MAX_BYTES:
                raise HostHoldError("github_response_oversize")
            value = json.loads(raw)
        except urllib.error.HTTPError as exc:
            raise HostHoldError("github_rate_or_access_limited" if exc.code in (403, 429) else "github_api_unavailable") from exc
        except http.client.HTTPException as exc:  # IncompleteRead/BadStatusLine 等
            # review 第四轮 P2-2：协议层失败归入 unavailable（HOLD）而非未处理
            # 异常逃逸成假终态
            raise HostHoldError("github_api_unavailable") from exc
        except (OSError, ValueError) as exc:
            raise HostHoldError("github_api_unavailable") from exc
        if not isinstance(value, dict):
            raise HostHoldError("github_response_invalid")
        return value


def load_workflows(client: Any, base: str) -> dict[int, str]:
    """Read policy at the exact base, never at the candidate or caller payload."""
    if not is_sha_hex(base):
        raise HostHoldError("base_invalid")
    raw = client.get(f"contents/{_POLICY}?ref={base}")
    try:
        policy = json.loads(base64.b64decode(raw["content"]))
        checks = policy["checks"]
        if policy["schema"] != "lfl.required_checks.v1" or not isinstance(checks, list):
            raise ValueError
        if not {item["purpose"] for item in checks} >= _REQUIRED_PURPOSES:
            raise ValueError
        workflows: dict[int, str] = {}
        for item in checks:
            wid, path = item["workflow_id"], item["workflow_path"]
            if type(wid) is not int or wid <= 0 or not isinstance(path, str) or not path.startswith(".github/workflows/"):
                raise ValueError
            if wid in workflows and workflows[wid] != path:
                raise ValueError
            workflows[wid] = path
        return workflows
    except (KeyError, TypeError, ValueError) as exc:
        raise HostHoldError("base_ci_policy_invalid") from exc


def _associated(run: dict[str, Any], pr: int, base: str, head: str) -> bool:
    associated = run.get("pull_requests")
    # review 第五轮 P1（权衡裁决）：空 pull_requests 数组是 GitHub 常态——
    # 第四轮的 title 含 "#<pr>" 次级锚定会丢弃普通标题的 valid runs，使
    # observe() 永挂 pending（P1 级伤害）远重于"同 commit 他 PR run 极罕见
    # 计入"（P2 级、且 PR identity 已在 observe() 经 pulls/{pr} 独立核验）。
    # 空数组 → 计入；**非列表畸形**与"数组存在但不匹配（他 PR 的 run）"
    # → 严格排除（fail-closed 不变）。
    if not isinstance(associated, list):
        return False
    if not associated:
        return True
    return any(
        isinstance(a, dict) and a.get("number") == pr
        and isinstance(a.get("head"), dict) and a["head"].get("sha") == head
        and isinstance(a.get("base"), dict) and a["base"].get("sha") == base
        for a in associated
    )


def observe(client: Any, pr: int, base: str, head: str, workflows: dict[int, str]) -> dict[str, Any]:
    """Observe all pinned workflow terminal states for an exact open PR."""
    if type(pr) is not int or pr <= 0 or not is_sha_hex(base) or not is_sha_hex(head) or not workflows:
        raise HostHoldError("ci_identity_invalid")
    actual = client.get(f"pulls/{pr}")
    actual_base, actual_head = actual.get("base"), actual.get("head")
    if not isinstance(actual_base, dict) or not isinstance(actual_head, dict):
        raise HostHoldError("pr_identity_unverifiable")
    if (actual.get("state") != "open" or actual_base.get("ref") != "main"
            or actual_base.get("sha") != base or actual_head.get("sha") != head):
        return {"state": "superseded", "reason": "pr_identity_changed"}
    # 分页拉取（review P2-3：单页 per_page=100 上限——>100 匹配 runs 的 head
    # 会在旧单页 total==len 判定下永挂；显式页预算 5 页/500 条，超限给 bounded
    # 错误而非无限重试，fail-closed 方向不变）。
    values: list[Any] = []
    total_count: int | None = None
    for page in range(1, 6):
        resp = client.get(
            f"actions/runs?event=pull_request&head_sha={head}&per_page=100&page={page}"
        )
        page_values = resp.get("workflow_runs")
        if not isinstance(page_values, list):
            raise HostHoldError("workflow_runs_incomplete")
        values.extend(page_values)
        total_count = resp.get("total_count")
        if not isinstance(total_count, int) or len(page_values) < 100:
            break
    if not isinstance(total_count, int) or len(values) < total_count:
        raise HostHoldError("workflow_runs_page_budget_exceeded")
    latest: dict[int, dict[str, Any]] = {}
    for run in values:
        if not isinstance(run, dict):
            raise HostHoldError("workflow_run_invalid")
        wid = run.get("workflow_id")
        path = run.get("path")
        if (type(wid) is not int or wid not in workflows or not isinstance(path, str) or path.split("@", 1)[0] != workflows[wid]
                or run.get("event") != "pull_request" or run.get("head_sha") != head
                or not _associated(run, pr, base, head)):
            continue
        rank = (run.get("run_number"), run.get("run_attempt"), run.get("id"))
        if any(type(x) is not int or x <= 0 for x in rank):
            raise HostHoldError("workflow_run_identity_invalid")
        previous = latest.get(wid)
        if previous is None or rank > (previous["run_number"], previous["run_attempt"], previous["id"]):
            latest[wid] = run
    if set(latest) != set(workflows) or any(run.get("status") != "completed" for run in latest.values()):
        return {"state": "pending"}
    conclusions = {str(wid): {"run_id": run["id"], "conclusion": run.get("conclusion")} for wid, run in latest.items()}
    if any(not isinstance(item["conclusion"], str) or not item["conclusion"] for item in conclusions.values()):
        raise HostHoldError("workflow_conclusion_missing")
    return {"state": "terminal", "workflows": conclusions}


def wait_terminal(client: Any, pr: int, base: str, head: str, *, timeout: int, interval: int) -> dict[str, Any]:
    """No network I/O in Scheduler locks; bounded Job process owns the wait."""
    if not 1 <= timeout <= 1800 or not 60 <= interval <= 300:
        raise HostHoldError("wait_bounds_invalid")
    workflows = load_workflows(client, base)
    deadline = time.monotonic() + timeout
    while True:
        result = observe(client, pr, base, head, workflows)
        if result["state"] != "pending":
            return result
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return {"state": "timeout", "reason": "ci_not_terminal"}
        time.sleep(min(interval, remaining))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--pr", type=int, required=True)
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--timeout", type=int, default=900)
    parser.add_argument("--interval", type=int, default=120)
    args = parser.parse_args()
    result: dict[str, Any]
    try:
        result = wait_terminal(PublicCIReader(args.repo), args.pr, args.base, args.head, timeout=args.timeout, interval=args.interval)
    except HostHoldError as exc:
        result = {"state": "hold", "reason": exc.reason}
    result.update({"authority": "ci_wake_hint_only", "merge_authorized": False, "pr": args.pr, "base": args.base, "head": args.head})
    print(json.dumps(result, sort_keys=True))
    if result["state"] != "terminal":
        return 3
    return 0 if all(item["conclusion"] == "success" for item in result["workflows"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
