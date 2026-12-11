#!/usr/bin/env python3
"""wbteam 端到端自验 —— 在临时 git 仓库里跑完整编排并断言行为。

场景：
  1. preflight：文件集互不重叠 → PASS
  2. preflight：文件集重叠 → DEGRADE(exit 2)，指向官方「single-session or sub-agents」建议
  3. setup：建出 N 个 worktree/分支，生成成员 PROMPT.md / CONTRACT.md / lead_prompt.md
  4. check：成员越界改他人文件 → FAIL(exit 1)；合规改动 → PASS
  5. merge：成员级 CI 全绿但集成级 CI 失败（跨成员不一致）→ 闸门拦住；
     修复后重放 → PASS，集成分支同时含两侧改动

退出码 0 = 全部场景符合预期。用法：python3 demo_e2e.py [--keep]
"""

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import wbteam  # noqa: E402

CI_PY = r"""import pathlib, sys
root = pathlib.Path(__file__).resolve().parent

def read(rel):
    f = root / rel
    return f.read_text(encoding="utf-8").strip() if f.exists() else ""

a = read("svc-a/a.txt")
b = read("svc-b/b.txt")
spec = read("docs/spec.md")
scope = sys.argv[1] if len(sys.argv) > 1 else ""

def fail(msg):
    print("CI FAIL: " + msg)
    sys.exit(1)

if scope == "svc-a":
    if not a:
        fail("svc-a/a.txt 为空")
    print("CI OK (svc-a)")
    sys.exit(0)
if scope == "svc-b":
    if not b:
        fail("svc-b/b.txt 为空")
    print("CI OK (svc-b)")
    sys.exit(0)
if scope == "docs":
    if "spec-v2" not in spec:
        fail("docs/spec.md 未声明 spec-v2")
    if "svc-a=" not in spec or "svc-b=" not in spec:
        fail("docs/spec.md 缺少 svc 声明")
    print("CI OK (docs)")
    sys.exit(0)

for name, tag in (("svc-a", a), ("svc-b", b)):
    if "spec-v2" not in spec:
        fail("spec 未升到 spec-v2")
    if "%s=%s" % (name, tag) not in spec:
        fail("spec 声明与实际不一致：%s 实际 %s=%s" % (name, name, tag))
print("CI OK (full)")
sys.exit(0)
"""

BASE_FILES = {
    "svc-a/a.txt": "A1",
    "svc-b/b.txt": "B1",
    "docs/spec.md": "spec-v1\nsvc-a=A1\nsvc-b=B1\n",
}


def run(cmd, cwd, check=True):
    p = subprocess.run([str(c) for c in cmd], cwd=str(cwd), capture_output=True, text=True)
    if check and p.returncode != 0:
        raise RuntimeError(f"命令失败 {cmd}\n{p.stdout}{p.stderr}")
    return p


def git(repo, *args, check=True):
    return run(["git", "-C", str(repo)] + list(args), cwd=repo, check=check)


def write(root, rel, content):
    p = Path(root) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")


def commit(repo, msg):
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", msg)
    return git(repo, "rev-parse", "HEAD").stdout.strip()


def build_repo(root):
    run(["git", "init", "-q"], cwd=root)
    git(root, "symbolic-ref", "HEAD", "refs/heads/main")
    git(root, "config", "user.email", "demo@example.com")
    git(root, "config", "user.name", "wbteam demo")
    write(root, "ci.py", CI_PY)
    for rel, content in BASE_FILES.items():
        write(root, rel, content)
    commit(root, "base")


def make_plan():
    return {
        "team": "feature-x",
        "base_branch": "main",
        "wt_dir": ".wbteam",
        "integration_branch": "integration/feature-x",
        "ci_command": "python3 ci.py",
        "ci_command_template": "python3 ci.py {scope}",
        "mode": "worktree",
        "ci_each_merge": False,
        "ci_final": True,
        "shared": [],
        "members": [
            {
                "name": "impl-a",
                "scope": "svc-a",
                "owns": ["svc-a/"],
                "branch": "team/feature-x/impl-a",
                "task": "把 svc-a 升到 A2",
                "acceptance": ["svc-a/a.txt 内容为 A2", "python3 ci.py svc-a 通过"],
                "tasks": ["改 a.txt", "跑 ci.py svc-a", "报告"],
            },
            {
                "name": "impl-b",
                "scope": "svc-b",
                "owns": ["svc-b/"],
                "branch": "team/feature-x/impl-b",
                "task": "在 svc-b 增加 extra.txt",
                "acceptance": ["svc-b/extra.txt 存在", "python3 ci.py svc-b 通过"],
                "tasks": ["写 extra.txt", "跑 ci.py svc-b", "报告"],
            },
            {
                "name": "writer",
                "scope": "docs",
                "owns": ["docs/"],
                "branch": "team/feature-x/writer",
                "task": "把 docs/spec.md 升到 spec-v2",
                "acceptance": ["spec.md 含 spec-v2 与两个 svc 声明", "python3 ci.py docs 通过"],
                "tasks": ["更新 spec", "跑 ci.py docs", "报告"],
            },
        ],
    }


def wt(repo, name):
    return Path(repo) / ".wbteam" / "wt" / name


def main():
    keep = "--keep" in sys.argv
    tmp = Path(tempfile.mkdtemp(prefix="wbteam-demo-"))
    repo = tmp / "repo"
    repo.mkdir()
    results = []

    def scenario(name, fn):
        try:
            fn()
            results.append((name, True, ""))
            print(f"  PASS  {name}")
        except AssertionError as e:
            results.append((name, False, str(e)))
            print(f"  FAIL  {name}：{e}")
        except Exception as e:  # noqa: BLE001
            results.append((name, False, f"{type(e).__name__}: {e}"))
            print(f"  ERROR {name}：{type(e).__name__}: {e}")

    print(f"临时仓库：{repo}")
    build_repo(repo)
    plan = make_plan()

    def s1():
        rc = wbteam.do_preflight(plan, repo, verbose=False)
        assert rc == wbteam.EXIT_OK, f"期望 PASS(0)，实际 {rc}"

    scenario("S1 preflight 文件集不重叠 → 放行", s1)

    def s2():
        bad = make_plan()
        bad["members"][1]["owns"] = ["svc-b/", "svc-a/a.txt"]
        rc = wbteam.do_preflight(bad, repo, verbose=False)
        assert rc == wbteam.EXIT_DEGRADE, f"期望 DEGRADE(2)，实际 {rc}"

    scenario("S2 preflight 文件集重叠 → 降级拒绝(2)", s2)

    def s3():
        rc = wbteam.do_setup(plan, repo, verbose=False)
        assert rc == 0, f"setup 失败 {rc}"
        for m in plan["members"]:
            assert wt(repo, m["name"]).is_dir(), "缺 worktree {}".format(m["name"])
            spec_dir = Path(repo) / ".wbteam" / "spec" / m["name"]
            assert (spec_dir / "PROMPT.md").exists(), "缺成员 prompt"
            assert (spec_dir / "CONTRACT.md").exists(), "缺契约"
        lead = Path(repo) / ".wbteam" / "lead_prompt.md"
        assert lead.exists(), "缺 lead prompt"
        txt = lead.read_text(encoding="utf-8")
        if plan.get("mode") == "team":
            assert "Delegate Mode" in txt and "Clean up the team" in txt, (
                "lead prompt 缺官方机制指令"
            )
        else:
            assert "wbteam check" in txt and "wbteam merge" in txt, "lead prompt 缺收敛闸指令"
        for m in plan["members"]:
            assert m["name"] in txt, "lead prompt 缺成员 {}".format(m["name"])

    scenario("S3 setup 生成 worktree/成员 prompt/lead prompt", s3)

    # 成员各自交付
    write(wt(repo, "impl-a"), "svc-a/a.txt", "A2")
    commit(wt(repo, "impl-a"), "impl-a: a.txt -> A2")
    write(wt(repo, "impl-b"), "svc-b/extra.txt", "E1")
    sha_b = commit(wt(repo, "impl-b"), "impl-b: add extra.txt")
    # writer 依据旧 spec 写（svc-a 仍是 A1）→ 成员级全绿、集成级不一致
    write(wt(repo, "writer"), "docs/spec.md", "spec-v2\nsvc-a=A1\nsvc-b=B1\n")
    commit(wt(repo, "writer"), "writer: spec -> v2")

    def s4_ok():
        rc = wbteam.do_check(plan, repo, verbose=False)
        assert rc == wbteam.EXIT_OK, f"期望 PASS(0)，实际 {rc}"

    scenario("S4a check 合规改动 → 放行", s4_ok)

    def s4_bad():
        write(wt(repo, "impl-b"), "svc-a/a.txt", "HACK")
        commit(wt(repo, "impl-b"), "impl-b: 越界改 svc-a")
        rc = wbteam.do_check(plan, repo, verbose=False)
        assert rc == wbteam.EXIT_FAIL, f"期望 FAIL(1)，实际 {rc}"
        git(wt(repo, "impl-b"), "reset", "--hard", sha_b)

    scenario("S4b check 越界改动 → 拦截(1)", s4_bad)

    def s4c():
        tplan = make_plan()
        tplan["mode"] = "team"
        write(repo, "unauthorized.txt", "x")
        rc = wbteam.do_check(tplan, repo, verbose=False)
        (repo / "unauthorized.txt").unlink()
        assert rc == wbteam.EXIT_FAIL, f"期望 FAIL(1)，实际 {rc}"

    scenario("S4c team 模式未授权改动 → 拦截(1)", s4c)

    def s5_bad():
        rc = wbteam.do_merge(plan, repo, verbose=False)
        assert rc != wbteam.EXIT_OK, f"期望被集成闸拦住，实际 {rc}"
        state = (Path(repo) / ".wbteam" / "state.json").read_text(encoding="utf-8")
        assert "final_ci_failed" in state, "未记录 final_ci_failed"
        assert '"state": "merged"' in state or '"state":"merged"' in state, "成员未进入 merged"

    scenario("S5a merge 跨成员不一致 → 集成闸拦住", s5_bad)

    def s5_fix():
        write(wt(repo, "writer"), "docs/spec.md", "spec-v2\nsvc-a=A2\nsvc-b=B1\n")
        commit(wt(repo, "writer"), "writer: spec 对齐 A2")
        rc = wbteam.do_merge(plan, repo, verbose=False)
        assert rc == wbteam.EXIT_OK, f"期望 PASS(0)，实际 {rc}"
        itp = Path(repo) / ".wbteam" / "wt" / "_integration"
        assert (itp / "svc-a" / "a.txt").read_text(encoding="utf-8").strip() == "A2", (
            "集成结果缺 impl-a 改动"
        )
        assert (itp / "svc-b" / "extra.txt").exists(), "集成结果缺 impl-b 改动"
        spec = (itp / "docs" / "spec.md").read_text(encoding="utf-8")
        assert "spec-v2" in spec and "svc-a=A2" in spec, "集成结果缺 writer 修复"

    scenario("S5b merge 修复后重放 → 全绿且含三方改动", s5_fix)

    passed = sum(1 for _, ok, _ in results if ok)
    print(f"\n汇总：{passed}/{len(results)} 场景符合预期")
    for name, ok, why in results:
        if not ok:
            print(f"  未通过：{name} —— {why}")
    if keep:
        print(f"保留临时仓库：{repo}")
    else:
        shutil.rmtree(tmp, ignore_errors=True)
    return 0 if all(ok for _, ok, _ in results) else 1


if __name__ == "__main__":
    sys.exit(main())
