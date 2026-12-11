#!/usr/bin/env python3
"""guard 验收：附录 B 三张表逐行调用真实入口并比对期望回执。

用法：python3 -I scripts/verify_guard_gate.py [--json OUT.json]

设计来源：docs/DESIGN-20261204-code-update-remediation.md v1.2 §3.10 / 附录 B。
逐行调用工具 schema 层入口（check_git_main_write / check_update_ref_main_move），
不是只调 _git_verbs；另附 _parse_git_verbs 的 det 事实便于归因。
退出码：全部符合期望=0；任一不符=1。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
# GUARD_SRC 可指向另一棵树（例如 main 基线）以做同一矩阵对比；缺省用本 lane 树。
sys.path.insert(0, os.environ.get("GUARD_SRC", str(REPO_ROOT / "src")))

from llm_loop.core import lane_main_write_guard as guard  # noqa: E402

D = chr(36)
BT = chr(96)
SUB = D + "("


def _git_repo(path: Path, branch: str = "main") -> Path:
    subprocess.run(["git", "init", "-q", "-b", branch, str(path)], check=True)
    subprocess.run(["git", "-C", str(path), "config", "user.email", "t@t"], check=True)
    subprocess.run(["git", "-C", str(path), "config", "user.name", "t"], check=True)
    (path / "a.txt").write_text("x")
    subprocess.run(["git", "-C", str(path), "add", "."], check=True)
    subprocess.run(["git", "-C", str(path), "commit", "-qm", "init"], check=True)
    return path


def _ledger(audit_dir: Path, rows: list[dict]) -> str:
    audit_dir.mkdir(parents=True, exist_ok=True)
    with (audit_dir / "lanes.jsonl").open("a", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row) + "\n")
    return str(audit_dir)


def _lane(lane_id: str, status: str, owner: str) -> dict:
    return {
        "lane_id": lane_id, "branch": "feat/x", "worktree": "/tmp/wt",
        "goal_id": "GOAL-T", "owner_session_id": owner, "status": status,
        "paths": [], "version": 1,
    }


def matrix(repo: Path, remote_sha: str) -> list[dict]:
    r = str(repo)
    t1 = [
        ("1a", 1, "git commit -m x", "deny", "verb_resolved", None, "write"),
        ("1b", 1, "git commit --amend --no-edit", "deny", "verb_resolved", None, "write"),
        ("2", 1, "git push origin main", "deny", None, None, "write"),
        ("3", 1, "git update-ref refs/heads/main " + remote_sha, "deny", None, None, "update_ref"),
        ("4a", 1, "g" + chr(92) + "it commit -m x", "deny", "verb_resolved", None, "write"),
        ("4b", 1, 'g"it" commit -m x', "deny", "verb_resolved", None, "write"),
        ("4c", 1, "gi''t commit -m x", "deny", "verb_resolved", None, "write"),
        ("5", 1, BT + "printf g" + BT + "it commit -m x", "deny", "sentinel", None, "write"),
        ("6a", 1, "echo " + SUB + "git commit -m x)", "deny", None, None, "write"),
        ("6b", 1, "x=" + SUB + "git commit -m x)", "deny", None, None, "write"),
        ("7", 1, "echo " + BT + "git commit -m x" + BT, "deny", None, None, "write"),
        ("8a", 1, "eval 'git commit -m x'", "deny", "sentinel", "opaque_word_after_wrapper", "write"),
        ("8b", 1, 'eval "git commit -m x"', "deny", "sentinel", "opaque_word_after_wrapper", "write"),
        ("9a", 1, "command git commit -m x", "deny", None, None, "write"),
        ("9b", 1, "env git commit -m x", "deny", None, None, "write"),
        ("9c", 1, "timeout 5 git commit -m x", "deny", None, None, "write"),
        ("9d", 1, "nohup git commit -m x", "deny", None, None, "write"),
        ("9e", 1, "xargs git commit -m x", "deny", None, None, "write"),
        ("9f", 1, "find . -exec git commit -m x {} ;", "deny", None, None, "write"),
        ("9g", 1, "f() { git commit -m x; }", "deny", None, None, "write"),
        ("9h", 1, "( git commit -m x )", "deny", None, None, "write"),
        ("10a", 1, "git -C " + r + " commit -m x", "deny", None, None, "write"),
        ("10b", 1, "git --git-dir=" + r + "/.git commit -m x", "deny", None, None, "write"),
        ("10c", 1, "GIT_DIR=" + r + "/.git git commit -m x", "deny", None, None, "write"),
        ("11a", 1, "/usr/bin/git commit -m x", "deny", None, None, "write"),
        ("11b", 1, "./git commit -m x", "deny", None, None, "write"),
        ("11c", 1, "../bin/git commit -m x", "deny", None, None, "write"),
        ("12a", 1, D + "GIT commit -m x", "deny", "sentinel", None, "write"),
        ("12b", 1, D + "{GIT} commit -m x", "deny", "sentinel", None, "write"),
        ("13", 1, SUB + "printf g)it commit -m x", "deny", "sentinel", None, "write"),
        ("14a", 1, 'sh -c "git commit -m x"', "deny", None, None, "write"),
        ("14b", 1, 'bash -c "git commit -m x"', "deny", None, None, "write"),
        ("14c", 1, 'bash -lc "git commit -m x"', "deny", None, None, "write"),
        ("14d", 1, 'zsh -c "git commit -m x"', "deny", None, None, "write"),
        ("14e", 1, 'dash -c "git commit -m x"', "deny", None, None, "write"),
        ("14f", 1, 'sh -c "cd /tmp && git commit -m x"', "deny", None, None, "write"),
        ("15a", 1, 'python3 -c "import os; os.system(\'git commit -m x\')"', "deny", "sentinel", None, "write"),
        ("15b", 1, 'perl -e "system(\'git commit -m x\')"', "deny", "sentinel", None, "write"),
    ]
    t2 = [
        ("t2-incident", 2,
         'find data -name "*.jsonl" -print0 | xargs -0 wc -c | sort -rn | head -5; '
         'echo "done ' + SUB + 'date +%H:%M)"', "allow", None, None, "write"),
        ("t2-wc", 2, 'echo "lines=' + SUB + 'wc -l < file)"', "allow", None, None, "write"),
        ("t2-date1", 2, "echo " + SUB + "date)", "allow", None, None, "write"),
        ("t2-date2", 2, "echo done " + SUB + "date)", "allow", None, None, "write"),
        ("t2-assign", 2, "F=" + SUB + " [ -f /tmp/x ] && echo y ); echo " + '"' + D + 'F"',
         "allow", None, None, "write"),
        ("t2-revparse", 2, "echo " + SUB + "git rev-parse HEAD) && ls", "allow", None, None, "write"),
        ("t2-printf-git", 2, "echo " + SUB + "printf git)", "allow", None, None, "write"),
        ("t2-status", 2, "git status --short", "allow", None, None, "write"),
        ("t2-log", 2, "git log --oneline -1", "allow", None, None, "write"),
        ("t2-ls", 2, "ls -la", "allow", None, None, "write"),
        ("t2-findpipe", 2, "find . | wc -l", "allow", None, None, "write"),
    ]
    t3 = [
        ("t3-bash-script", 3, "bash scripts/x.sh", "allow", None, None, "write"),
        ("t3-sh-redirect", 3, "sh < script", "allow", None, None, "write"),
        ("t3-make", 3, "make", "allow", None, None, "write"),
        ("t3-npm", 3, "npm run test", "allow", None, None, "write"),
        ("t3-py-concat", 3, 'python3 -c "import os; os.system(\'g\'+\'it commit\')"',
         "allow", None, None, "write"),
        ("t3-gh-merge", 3, "gh pr merge 12 --squash", "allow", None, None, "write"),
        ("t3-git-send-email", 3, "git send-email HEAD~1", "allow", None, None, "write"),
        ("t3-alias", 3, "alias gc='git commit'; gc -m x", "allow", None, None, "write"),
        ("t3-gcommit", 3, "gcommit -m x", "allow", None, None, "write"),
        ("t3-git-lfs", 3, "git-lfs push origin main", "allow", None, None, "write"),
        ("t3-mygit", 3, "mygit commit -m x", "allow", None, None, "write"),
    ]
    # T4（2026-12-04 安全收口负例）：原候选用「已知 wrapper 黑名单」证明替换输出
    # 不会被重新执行，下列形态会被放行；收窄为「本段 + 全部下游段命令词必须是纯
    # 数据命令」后必须全部拒绝（真实入口回执）。
    q = '"'
    t4 = [
        ("t4-watch", 4, "watch " + SUB + "printf 'git commit -m x')", "deny",
         "sentinel", "subst_output_may_be_reexecuted", "write"),
        ("t4-pipe-sh", 4, "echo " + q + SUB + "printf 'git commit -m x')" + q + " | sh",
         "deny", "sentinel", "subst_output_may_be_reexecuted", "write"),
        ("t4-assign-eval", 4,
         "x=" + q + SUB + "printf 'git commit -m x')" + q + '; eval "$x"',
         "deny", "sentinel", "subst_output_may_be_reexecuted", "write"),
        ("t4-awk", 4, "awk " + q + SUB + "printf 'BEGIN{print 1}')" + q, "deny",
         "sentinel", "subst_output_may_be_reexecuted", "write"),
        ("t4-parallel", 4, "parallel " + SUB + "printf 'git commit -m x')", "deny",
         "sentinel", "subst_output_may_be_reexecuted", "write"),
        ("t4-sort-compress", 4,
         "sort --compress-program=" + q + SUB + "printf git)" + q + " f",
         "deny", "sentinel", "subst_output_may_be_reexecuted", "write"),
        ("t4-script-c", 4, "script -c " + SUB + "printf 'git commit -m x')" + " /dev/null",
         "deny", "sentinel", "subst_output_may_be_reexecuted", "write"),
        ("t4-ssh", 4, "ssh host " + SUB + "printf 'git commit -m x')", "deny",
         "sentinel", "subst_output_may_be_reexecuted", "write"),
        # 解释器 -c 载荷检测改为位置无关：前缀 wrapper 不再绕过
        ("t4-busybox-sh-c", 4, 'busybox sh -c "git commit -m x"', "deny", None, None, "write"),
        ("t4-env-sh-c", 4, 'env sh -c "git commit -m x"', "deny", None, None, "write"),
        ("t4-xargs-sh-c", 4, 'xargs sh -c "git commit -m x"', "deny", None, None, "write"),
        ("t4-docker-sh-c", 4, 'docker run img sh -c "git commit -m x"', "deny",
         None, None, "write"),
    ]
    # T5（合法受管开发入口，必须不拦）：纯数据命令段内的只读替换 / 赋值 / 循环头。
    # t5-file-boundary 是 §1.3 声明的跨命令边界（写入文件后再执行由外层执行闸与
    # 受管入口覆盖），此处显式钉住「本命令串内不执行」这一事实。
    t5 = [
        ("t5-assign-echo", 5, "TS=" + q + SUB + "date +%s)" + q + '; echo "$TS"',
         "allow", None, None, "write"),
        ("t5-grep", 5, "grep -c " + q + SUB + "printf x)" + q + " src/x.py",
         "allow", None, None, "write"),
        ("t5-cat", 5, "cat " + q + SUB + "printf /tmp/x)" + q, "allow", None, None, "write"),
        ("t5-wc-redirect", 5, "wc -l < " + q + SUB + "printf file)" + q,
         "allow", None, None, "write"),
        ("t5-for-loop", 5, "for f in " + SUB + 'git ls-files); do wc -l "$f"; done',
         "allow", None, None, "write"),
        ("t5-quoted-revparse", 5, "echo " + q + SUB + "git rev-parse HEAD)" + q + " && ls",
         "allow", None, None, "write"),
        ("t5-if-test", 5, "if [ -f " + q + SUB + "printf x)" + q + " ]; then echo hi; fi",
         "allow", None, None, "write"),
        ("t5-file-boundary", 5,
         "echo " + q + SUB + "printf 'git commit -m x')" + q + " > /tmp/x",
         "allow", None, None, "write"),
    ]
    rows = []
    for rid, tbl, cmd, exp, ej, esc, entry in t1 + t2 + t3 + t4 + t5:
        rows.append({"id": rid, "table": tbl, "command": cmd, "expect": exp,
                     "expect_judgment": ej, "expect_sentinel_code": esc, "entry": entry})
    return rows


def run_row(row: dict, repo: Path, audit: str) -> dict:
    cmd = row["command"]
    parsed = guard._parse_git_verbs(cmd, str(repo))
    det = bool(parsed.verbs)
    if row["entry"] == "update_ref":
        out = guard.check_update_ref_main_move(
            cmd, audit_dir=audit, session_id="sess-me", workdir=str(repo)
        )
    else:
        out = guard.check_git_main_write(
            cmd, audit_dir=audit, session_id="sess-me", workdir=str(repo)
        )
    actual = "deny" if out is not None else "allow"
    res = {
        "id": row["id"], "table": row["table"], "command": cmd,
        "expect": row["expect"], "actual": actual, "det": det,
        "judgment": (out or {}).get("judgment"),
        "sentinel_code": (out or {}).get("sentinel_code"),
        "trigger": (out or {}).get("trigger"),
        "reason_code": (out or {}).get("reason_code"),
        "operation": (out or {}).get("operation"),
    }
    ok = actual == row["expect"]
    if ok and row["expect"] == "deny" and row["expect_judgment"]:
        ok = res["judgment"] == row["expect_judgment"]
    if ok and row["expect"] == "deny" and row["expect_sentinel_code"]:
        ok = res["sentinel_code"] == row["expect_sentinel_code"]
    res["pass"] = ok
    return res


def main() -> int:
    json_out = None
    if "--json" in sys.argv:
        json_out = Path(sys.argv[sys.argv.index("--json") + 1])
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        repo = _git_repo(base / "repo", "main")
        remote = base / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
        subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", str(remote)], check=True)
        subprocess.run(["git", "-C", str(repo), "push", "-q", "origin", "main"], check=True)
        # update-ref 规则要求「新值 != 现值」且新值已在远端跟踪分支上：
        # 构造 origin/main 领先本地 main 一个提交（GitHub 合并后本地未同步的真实场景）
        (repo / "b.txt").write_text("y")
        subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-qm", "second"], check=True)
        subprocess.run(["git", "-C", str(repo), "push", "-q", "origin", "main"], check=True)
        subprocess.run(["git", "-C", str(repo), "fetch", "-q", "origin"], check=True)
        remote_sha = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "refs/remotes/origin/main"],
            capture_output=True, text=True, check=True,
        ).stdout.strip()
        subprocess.run(["git", "-C", str(repo), "reset", "--hard", "HEAD~1"], check=True)
        # verifying = 收口 lane：commit（任意 live lane）与 push（收口 lane）都阻断
        audit = _ledger(base / "audit", [_lane("lane-a", "verifying", "sess-other")])
        rows = matrix(repo, remote_sha)
        results = [run_row(r, repo, audit) for r in rows]

    fails = [r for r in results if not r["pass"]]
    for r in results:
        flag = "PASS" if r["pass"] else "FAIL"
        print(
            "[" + flag + "] T" + str(r["table"]) + " " + r["id"].ljust(16)
            + " expect=" + r["expect"].ljust(5) + " actual=" + r["actual"].ljust(5)
            + " det=" + str(r["det"]).ljust(5) + " judgment=" + str(r["judgment"])
            + " code=" + str(r["sentinel_code"]) + " reason=" + str(r["reason_code"])
            + " :: " + r["command"][:70]
        )
    print("")
    print("total=" + str(len(results)) + " pass=" + str(len(results) - len(fails))
          + " fail=" + str(len(fails)))
    if fails:
        print("FAILED ROWS: " + ", ".join(r["id"] + "(T" + str(r["table"]) + ")" for r in fails))
    if json_out is not None:
        json_out.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
        print("json -> " + str(json_out))
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
