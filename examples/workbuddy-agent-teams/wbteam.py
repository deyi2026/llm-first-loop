#!/usr/bin/env python3
"""wbteam — WorkBuddy/CodeBuddy Agent Teams 的外层加固编排器（仅标准库）。

依据官方 Agent Teams 文档（2026-11 核对）已确认的事实：
  - 成员 in-process 运行于同一终端；官方 Best Practice 明示
    "Two members editing the same file simultaneously will overwrite each other"；
  - 官方把 git worktrees 列在 Related Features 的 "Manual Parallelism"（手工多会话并行），
    不是 Agent Teams 的内建隔离能力；
  - Known Limitations 明示：无会话恢复（/resume、/rewind 不恢复成员）、任务状态可能滞后、
    一会话一队、不可嵌套、lead 角色不可转移、成员权限在 spawn 时固定；
  - 官方建议原文："For sequential tasks, same-file edits, or work with complex dependencies,
    single-session or sub-agents are more appropriate."

本脚本补官方未给的几层：
  1) 文件所有权 SSOT + 越界检测（成员级 check）
  2) 非 LLM 验证器闸（成员级 CI + 集成级 CI）
  3) 合并序列重放（每次从 base 重放，失败可丢弃分支重来）
  4) 降级判定（文件集重叠 ⇒ 拒绝并行启动并指向官方单会话/sub-agents 建议）

边界：不代替 CodeBuddy 执行；不自动解冲突；不自动修改成员代码；不代替人工放行合并。
"""

from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys
from pathlib import Path

EXIT_OK = 0
EXIT_FAIL = 1
EXIT_DEGRADE = 2

DEGRADE_HINT = (
    "官方建议：文件集重叠 / 有先后依赖的任务，改用 single-session 或 sub-agents；"
    "若仍要并行，先把重叠文件抽成独立任务并重切所有权。"
)


class WbError(Exception):
    pass


def sh(args, cwd=None, check=True):
    p = subprocess.run(
        [str(a) for a in args], cwd=str(cwd) if cwd else None, capture_output=True, text=True
    )
    if check and p.returncode != 0:
        raise WbError(
            "命令失败({}): {}\n{}{}".format(
                p.returncode, " ".join(str(a) for a in args), p.stdout, p.stderr
            )
        )
    return p


def git(repo, *args, check=True):
    return sh(["git", "-C", str(repo)] + list(args), check=check)


def norm(p) -> str:
    p = str(p).strip().replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    p = p.rstrip("/")
    return p or "."


def under(path: str, prefix: str) -> bool:
    """path 是否位于 prefix 之下（按目录边界匹配，避免 a/ab 命中 a/a）。"""
    if prefix in (".", ""):
        return True
    return path == prefix or path.startswith(prefix + "/")


def branch_of(plan, m) -> str:
    return m.get("branch") or "team/{}/{}".format(plan["team"], m["name"])


def wt_dir_of(plan, repo) -> Path:
    return Path(repo) / plan.get("wt_dir", ".wbteam")


def load_plan(path):
    try:
        plan = json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception as e:
        raise WbError(f"plan 读取失败 {path}: {e}") from e
    for k in ("team", "base_branch", "members"):
        if k not in plan:
            raise WbError(f"plan 缺必需字段: {k}")
    if not plan.get("ci_command"):
        raise WbError("plan 缺 ci_command：无自动化校验闸则不允许并行启动")
    if not plan["members"]:
        raise WbError("plan 成员为空")
    for m in plan["members"]:
        for k in ("name", "owns"):
            if k not in m:
                raise WbError("成员缺字段 {}: {}".format(k, m.get("name", "?")))
        if not m["owns"]:
            raise WbError("成员 {} 未声明 owns（无法做所有权校验）".format(m["name"]))
    return plan


def ownership_of(path, plan):
    """返回 (声明该路径的成员名列表, 是否为显式共享路径)。"""
    owners = [m["name"] for m in plan["members"] if any(under(path, norm(o)) for o in m["owns"])]
    shared = any(under(path, norm(s)) for s in plan.get("shared", []))
    return owners, shared


def find_overlaps(plan):
    """两两检查所有权集合是否重叠，返回 [(a, b, p, q)]。"""
    out = []
    ms = plan["members"]
    for i in range(len(ms)):
        for j in range(i + 1, len(ms)):
            a, b = ms[i], ms[j]
            for p in a["owns"]:
                for q in b["owns"]:
                    pn, qn = norm(p), norm(q)
                    if under(pn, qn) or under(qn, pn):
                        out.append((a["name"], b["name"], pn, qn))
    return out


def member_ci(plan, m):
    tpl = plan.get("ci_command_template")
    if not tpl:
        return plan["ci_command"]
    scope = m.get("scope") or norm(m["owns"][0])
    return tpl.replace("{scope}", scope)


def run_ci(command, cwd):
    cmd = shlex.split(command)
    if not cmd:
        raise WbError("CI 命令为空")
    return sh(cmd, cwd=cwd, check=False)


def render(template: str, mapping) -> str:
    out = template
    for k, v in mapping.items():
        out = out.replace(f"{{{{{k}}}}}", str(v))
    return out


def contract_mapping(plan, m, wt_path, spec_dir=None):
    mode = plan.get("mode", "team")
    if mode == "worktree":
        ws = "{}（独立 worktree，独立分支 {}，基于 {}）".format(
            wt_path, branch_of(plan, m), plan["base_branch"]
        )
    else:
        ws = "与团队其他成员共享同一工作目录（{} 的工作副本），同文件会互相覆盖，只能改下面列出的授权文件".format(
            plan["base_branch"]
        )
    return {
        "mode": mode,
        "workspace_line": ws,
        "contract": (Path(spec_dir) / "CONTRACT.md") if spec_dir else "",
        "team": plan["team"],
        "name": m["name"],
        "branch": branch_of(plan, m),
        "worktree": wt_path,
        "base_branch": plan["base_branch"],
        "owns": "\n".join(f"- {norm(o)}" for o in m["owns"]),
        "shared": ("\n".join(f"- {norm(s)}" for s in plan.get("shared", [])) or "- （无）"),
        "task": m.get("task", ""),
        "acceptance": "\n".join(f"- {a}" for a in m.get("acceptance", [])) or "- （未声明）",
        "tasks": "\n".join(f"- {t}" for t in m.get("tasks", [])) or "- （未拆解）",
        "member_ci": member_ci(plan, m),
        "ci": plan["ci_command"],
    }


def write_text(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


# ---------------------------------------------------------------- commands


def do_preflight(plan, repo, verbose=True):
    repo = Path(repo).resolve()
    errs, warns = [], []
    r = git(repo, "rev-parse", "--verify", "refs/heads/{}".format(plan["base_branch"]), check=False)
    if r.returncode != 0:
        errs.append("base_branch 不存在: {}".format(plan["base_branch"]))
    names = [m["name"] for m in plan["members"]]
    if len(set(names)) != len(names):
        errs.append(f"成员名重复: {names}")
    for m in plan["members"]:
        nt = len(m.get("tasks") or [])
        if nt > 6:
            warns.append(f"成员 {m['name']} 任务数 {nt} > 6（官方建议每人 5–6 个任务粒度）")
        if not m.get("acceptance"):
            warns.append("成员 {} 未声明 acceptance（无法做非 LLM 验收）".format(m["name"]))
    for s in plan.get("shared", []):
        warns.append(f"共享路径 {norm(s)}：只能串行合并，禁止并行修改")
    mode = plan.get("mode", "team")
    if mode == "team" and len(plan["members"]) > 1:
        warns.append(
            "mode=team：Agent Teams 成员 in-process 运行于同一终端/同一工作目录，"
            "官方明示同文件会互相覆盖；本模式无分支隔离，check 只能校验改动范围"
        )
    elif mode == "worktree":
        warns.append(
            "mode=worktree：每成员独立 worktree/分支（对应官方 Manual Parallelism 的多会话并行），"
            "跨会话协调靠人/脚本，不依赖 lead"
        )
    ovs = find_overlaps(plan)
    for a, b, p, q in ovs:
        errs.append(f"文件所有权重叠: {a}({p}) × {b}({q})")
    if verbose:
        print(
            f"[preflight] team={plan['team']} members={len(plan['members'])} base={plan['base_branch']}"
        )
        for w in warns:
            print(f"  WARN  {w}")
        for e in errs:
            print(f"  ERROR {e}")
    if not errs:
        if verbose:
            print("[preflight] PASS：文件集互不重叠，可以启动并行成员")
        return EXIT_OK
    if ovs:
        if verbose:
            print(f"[preflight] DEGRADE：拒绝并行启动。{DEGRADE_HINT}")
        return EXIT_DEGRADE
    if verbose:
        print("[preflight] FAIL：配置不合法，先修 plan 再启动")
    return EXIT_FAIL


def do_setup(plan, repo, verbose=True):
    repo = Path(repo).resolve()
    wtd = wt_dir_of(plan, repo)
    wtd.mkdir(parents=True, exist_ok=True)
    excl = repo / ".git" / "info" / "exclude"
    if not (repo / ".git").is_dir():  # linked worktree 的 .git 是文件而非目录
        raise WbError(
            f"--repo 指向 linked worktree（.git 为文件），无法写 {excl.parent}；请改用主检出根"
        )
    excl.parent.mkdir(parents=True, exist_ok=True)
    line = plan.get("wt_dir", ".wbteam") + "/"
    cur = excl.read_text(encoding="utf-8") if excl.exists() else ""
    if line not in cur:
        excl.write_text(
            (cur.rstrip("\n") + "\n" if cur.strip() else "") + line + "\n", encoding="utf-8"
        )
    tpl_path = Path(__file__).with_name("CONTRACT.template.md")
    tpl = tpl_path.read_text(encoding="utf-8") if tpl_path.exists() else "# 契约\n{{task}}\n"
    mode = plan.get("mode", "team")
    for m in plan["members"]:
        branch = branch_of(plan, m)
        wtp = (wtd / "wt" / m["name"]) if mode == "worktree" else repo
        spec_dir = wtd / "spec" / m["name"]
        if mode == "worktree" and not wtp.exists():
            exists = (
                git(repo, "rev-parse", "--verify", f"refs/heads/{branch}", check=False).returncode
                == 0
            )
            if exists:
                git(repo, "worktree", "add", str(wtp), branch)
            else:
                git(repo, "worktree", "add", "-b", branch, str(wtp), plan["base_branch"])
            if verbose:
                print(f"[setup] worktree {wtp} <- {branch}")
        elif mode == "worktree":
            if verbose:
                print(f"[setup] 已存在，复用 {wtp}")
        mp = contract_mapping(plan, m, wtp, spec_dir)
        write_text(spec_dir / "CONTRACT.md", render(tpl, mp))
        write_text(spec_dir / "PROMPT.md", render_member_prompt(plan, m, mp))
    write_text(wtd / "lead_prompt.md", render_lead_prompt(plan, wtd))
    if verbose:
        print("[setup] 生成 lead_prompt.md：%s" % (wtd / "lead_prompt.md"))
        print(
            "[setup] 每个成员把自己的初始 prompt 从 {}/spec/<member>/PROMPT.md 逐字喂给对应成员".format(
                plan.get("wt_dir", ".wbteam")
            )
        )
    return EXIT_OK


def render_member_prompt(plan, m, mp):
    return (
        "你是团队 {team} 的成员 {name}。\n"
        "\n"
        "【目标】{task}\n"
        "\n"
        "【你的工作目录】{workspace_line}\n"
        "【契约全文文件】{contract}\n"
        "【你被授权修改的文件（仅这些）】\n{owns}\n"
        "【共享文件（禁止自己改，需要时上报 lead）】\n{shared}\n"
        "\n"
        "【任务拆解（{name} 名下的任务）】\n{tasks}\n"
        "\n"
        "【验收标准（全部满足才算完成）】\n{acceptance}\n"
        "\n"
        "【必须执行的本地校验（跑不通就不算完成，报告里贴命令与输出）】\n{member_ci}\n"
        "\n"
        "【硬性纪律】\n"
        "1. 只改上面列出的文件；需要改别人的文件时立即停止并上报 lead，不要自行扩大范围。\n"
        "2. 不顺手重构、不新增依赖、不改 CI 配置。\n"
        "3. 先跑校验命令，确认通过后再把任务标记为完成（避免任务状态滞后卡住下游）。\n"
        "4. 需要共享文件或跨成员改动时，用消息发给 lead（@main），由 lead 派给文件属主。\n"
        "5. 报告格式：改了什么（文件清单）/ 校验命令与输出 / 未覆盖点与遗留风险。\n"
        "6. 接口或契约不清楚时，先向 lead 索要 spec，不要自行发明。\n"
    ).format(**mp)


def render_lead_prompt(plan, wtd):
    blocks = []
    for m in plan["members"]:
        p = Path(wtd) / "spec" / m["name"] / "PROMPT.md"
        blocks.append(
            "--- 成员 {}（初始 prompt 逐字复制）---\n{}".format(
                m["name"], p.read_text(encoding="utf-8")
            )
        )
    roles = "\n".join("- {}：{}".format(m["name"], m.get("task", "")) for m in plan["members"])
    mode = plan.get("mode", "team")
    if mode == "worktree":
        mode_note = (
            "当前形态：每成员一个独立 worktree/分支（对应官方 Manual Parallelism 的多会话并行）——"
            "为每个 worktree 起一个独立的 CodeBuddy Code 会话，跨会话协调靠人/脚本，不依赖 lead。"
        )
        header = (
            "并行会话编排：为每个成员开一个独立的 CodeBuddy Code 会话，工作目录用各自 worktree。"
            "分工如下：\n" + roles + "\n"
        )
        rules = (
            "运行纪律：\n"
            "1. 先由架构师成员产出接口/契约 spec，确认后再放并行成员动手。\n"
            "2. 按文件集切分而不是按功能切分；文件集必须互不重叠（plan 已校验）。\n"
            "3. 每个会话只在自己的 worktree/分支工作，禁止跨 worktree 读写。\n"
            "4. 跨会话协调靠人/脚本：任务与所有权以 plan.json 为准，不用 lead 转发。\n"
            "5. 每人保持 5–6 个任务粒度；定期看各会话的进度与 token 消耗。\n"
            "6. 全部交付后跑 wbteam check（越界检测）与 wbteam merge（成员级 + 集成级 CI 闸）。\n"
            "7. 成员报「需要改他人文件」时不要就地放宽边界，改派给文件属主或退回单会话。\n"
            "\n"
            "降级条件（命中任一就不要并行）：两个任务要改同一文件；任务有严格先后依赖；"
            "任务总数 < 3；成员拿不到自包含上下文。\n"
        )
    else:
        mode_note = (
            "当前形态：Agent Teams 原生（成员 in-process 运行于同一终端、共享同一工作目录）——"
            "同文件会互相覆盖，文件集必须严格互斥；本轮全部成员完成后由 lead 统一提交。"
        )
        header = f"请创建一个 {len(plan['members'])} 人团队，团队名 {plan['team']}。分工如下：\n{roles}\n"
        rules = (
            "运行纪律：\n"
            "1. 先让架构师成员产出接口/契约 spec，并要求 plan approval 通过后再放并行成员动手。\n"
            "2. 按文件集切分而不是按功能切分；每个成员的文件集必须互不重叠（已由 plan 校验）。\n"
            "3. 成员共享同一工作目录，同文件会互相覆盖；需要改他人文件时由 lead 转派。\n"
            "4. 按 Shift+Tab 切 Delegate Mode：你只做拆解、派活、聚合，不自己改代码。\n"
            "5. 每人保持 5–6 个任务粒度；Ctrl+T 看共享任务列表，@member-name 直接干预。\n"
            "6. 定期看状态栏与成员 focus 视图（进度、token 消耗、工具调用数），及时纠偏。\n"
            '7. 所有成员完成后再聚合；收尾执行 "Clean up the team" 释放团队资源。\n'
            "8. 成员报「需要改他人文件」时不要就地放宽边界，改派给文件属主或退回单会话。\n"
            "\n"
            "降级条件（命中任一就不要开团队）：两个任务要改同一文件；任务有严格先后依赖；"
            "任务总数 < 3；成员拿不到自包含上下文。\n"
        )
    return (
        mode_note
        + "\n"
        + header
        + "\n"
        + "各成员的初始 prompt 如下（成员不继承本会话历史，必须逐字复制给对应成员）：\n"
        + "\n".join(blocks)
        + "\n\n"
        + rules
    )


def do_check_team(plan, repo, verbose=True):
    """team 模式：成员共享工作目录，只能校验「改动集合是否落在已声明所有权内、且无两人争同一文件」。"""
    repo = Path(repo).resolve()
    out = git(repo, "status", "--porcelain").stdout
    wtd_name = plan.get("wt_dir", ".wbteam") + "/"
    paths = []
    for line in out.splitlines():
        if not line.strip():
            continue
        rel = line[3:].strip().strip('"')
        if " -> " in rel:
            rel = rel.split(" -> ")[-1]
        rel = norm(rel)
        if rel and not rel.startswith(wtd_name):
            paths.append(rel)
    violations = []
    for rel in paths:
        owners, shared = ownership_of(rel, plan)
        if len(owners) > 1:
            violations.append(
                ("team", rel, "多成员同时声明所有权（覆盖风险）：{}".format(",".join(owners)))
            )
        elif not owners and not shared:
            violations.append(("team", rel, "改动落在任何成员授权范围之外"))
    if verbose:
        print(f"[check(team)] 工作区改动 {len(paths)} 个文件")
        for _, rel, why in violations:
            print(f"         - {rel}：{why}")
    if violations:
        if verbose:
            print("[check(team)] FAIL：存在未授权或争用改动")
        return EXIT_FAIL
    if verbose:
        print("[check(team)] PASS：工作区改动都在已声明的所有权范围内")
    return EXIT_OK


def do_check(plan, repo, verbose=True):
    if plan.get("mode", "team") == "team":
        return do_check_team(plan, repo, verbose)
    repo = Path(repo).resolve()
    violations, rows = [], []
    for m in plan["members"]:
        branch = branch_of(plan, m)
        if git(repo, "rev-parse", "--verify", f"refs/heads/{branch}", check=False).returncode != 0:
            rows.append((m["name"], 0, ["分支不存在，跳过"]))
            continue
        out = git(repo, "diff", "--name-only", "{}...{}".format(plan["base_branch"], branch)).stdout
        changed = [x for x in out.split("\n") if x.strip()]
        bad = []
        for p in changed:
            owners, shared = ownership_of(norm(p), plan)
            mine = m["name"] in owners
            if len(owners) > 1:
                bad.append((p, "多成员同时声明所有权（覆盖风险）：{}".format(",".join(owners))))
            elif not mine and not shared:
                bad.append((p, "越界：不在你的所有权范围"))
            elif shared and not mine:
                bad.append((p, "共享文件只能串行合并，禁止并行修改"))
        rows.append((m["name"], len(changed), bad))
        for p, why in bad:
            violations.append((m["name"], p, why))
    if verbose:
        for name, n, bad in rows:
            suffix = "" if not bad else f"  ✗ {len(bad)} 处越界"
            print(f"[check] {name:<14} 改动 {n:2d} 个文件{suffix}")
            for p, why in bad:
                print(f"         - {p}：{why}")
    if violations:
        if verbose:
            print("[check] FAIL：存在越界改动，合并前必须处理")
        return EXIT_FAIL
    if verbose:
        print("[check] PASS：所有成员改动都在各自所有权范围内")
    return EXIT_OK


def do_merge(plan, repo, verbose=True):
    if plan.get("mode", "team") != "worktree":
        print(
            "[merge] team 模式没有 per-member 分支，无法用合并闸：Agent Teams 成员共享同一工作目录，"
            "聚合应由 lead 在单分支完成；要拿到分支隔离与合并闸，请把 plan.mode 设为 worktree。"
        )
        return EXIT_FAIL
    repo = Path(repo).resolve()
    wtd = wt_dir_of(plan, repo)
    integ = plan.get("integration_branch") or "integration/{}".format(plan["team"])
    itp = wtd / "wt" / "_integration"
    if not itp.exists():
        exists = (
            git(repo, "rev-parse", "--verify", f"refs/heads/{integ}", check=False).returncode == 0
        )
        if exists:
            git(repo, "worktree", "add", str(itp), integ)
        else:
            git(repo, "worktree", "add", "-b", integ, str(itp), plan["base_branch"])
    # 每次从 base 重放，保证可重复、可丢弃重来
    git(itp, "reset", "--hard", plan["base_branch"])
    results = []
    code = EXIT_OK
    broken = False
    # ci_each_merge: 是否每合一个成员就跑全量 CI（严格但对增量中间态常误报）
    # ci_final:     全部合完后跑一次全量 CI（跨成员一致性的最终闸，默认开）
    each_merge = bool(plan.get("ci_each_merge"))
    for m in plan["members"]:
        wtp = wtd / "wt" / m["name"]
        branch = branch_of(plan, m)
        if (
            not wtp.exists()
            or git(repo, "rev-parse", "--verify", f"refs/heads/{branch}", check=False).returncode
            != 0
        ):
            results.append({"member": m["name"], "state": "skipped", "why": "无分支"})
            continue
        ci = run_ci(member_ci(plan, m), wtp)
        if ci.returncode != 0:
            results.append(
                {
                    "member": m["name"],
                    "state": "ci_failed",
                    "why": (ci.stdout + ci.stderr).strip()[-400:],
                }
            )
            code = EXIT_FAIL
            continue
        mg = git(itp, "merge", "--no-ff", "-m", f"merge {branch}", branch, check=False)
        if mg.returncode != 0:
            git(itp, "merge", "--abort", check=False)
            results.append(
                {
                    "member": m["name"],
                    "state": "conflict",
                    "why": (mg.stdout + mg.stderr).strip()[-400:],
                }
            )
            code = EXIT_FAIL
            break
        if each_merge:
            full = run_ci(plan["ci_command"], itp)
            if full.returncode != 0:
                results.append(
                    {
                        "member": m["name"],
                        "state": "integration_ci_failed",
                        "why": (full.stdout + full.stderr).strip()[-400:],
                    }
                )
                code = EXIT_FAIL
                broken = True
                break
        results.append({"member": m["name"], "state": "merged", "why": ""})
    if not broken and plan.get("ci_final", True):
        full = run_ci(plan["ci_command"], itp)
        if full.returncode != 0:
            results.append(
                {
                    "member": "-",
                    "state": "final_ci_failed",
                    "why": (full.stdout + full.stderr).strip()[-400:],
                }
            )
            code = EXIT_FAIL
    head = git(itp, "rev-parse", "--short", "HEAD").stdout.strip()
    state = {
        "integration_branch": integ,
        "head": head,
        "results": results,
        "integration_worktree": str(itp),
    }
    write_text(wtd / "state.json", json.dumps(state, ensure_ascii=False, indent=2))
    if verbose:
        for r in results:
            why = r["why"][:160].replace("\n", " ")
            print(f"[merge] {r['member']:<14} {r['state']:<22} {why}")
        print(f"[merge] integration={integ} head={head}")
        if code != EXIT_OK:
            print("[merge] FAIL：闸门未通过，修复后重跑（每次从 base 重放，可丢弃分支重来）")
    return code


def do_status(plan, repo, verbose=True):
    repo = Path(repo).resolve()
    wtd = wt_dir_of(plan, repo)
    st = wtd / "state.json"
    if verbose:
        print("[status] plan={} team={}".format(plan["team"], len(plan["members"])))
        for m in plan["members"]:
            branch = branch_of(plan, m)
            ok = (
                git(repo, "rev-parse", "--verify", f"refs/heads/{branch}", check=False).returncode
                == 0
            )
            print(f"  {m['name']:<14} branch={branch:<32} {'存在' if ok else '缺失'}")
        if st.exists():
            print("[status] 最近合并结果：")
            print(st.read_text(encoding="utf-8"))
    return EXIT_OK


def main(argv=None):
    ap = argparse.ArgumentParser(description="WorkBuddy/CodeBuddy Agent Teams 外层加固编排器")
    ap.add_argument("cmd", choices=["preflight", "setup", "check", "merge", "status"])
    ap.add_argument("--repo", required=True, help="目标项目仓库根目录")
    ap.add_argument("--plan", required=True, help="plan.json 路径")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)
    try:
        plan = load_plan(args.plan)
        repo = Path(args.repo)
        if args.cmd == "preflight":
            return do_preflight(plan, repo, not args.quiet)
        if args.cmd == "setup":
            return do_setup(plan, repo, not args.quiet)
        if args.cmd == "check":
            return do_check(plan, repo, not args.quiet)
        if args.cmd == "merge":
            return do_merge(plan, repo, not args.quiet)
        return do_status(plan, repo, not args.quiet)
    except WbError as e:
        print(f"[error] {e}", file=sys.stderr)
        return EXIT_FAIL


if __name__ == "__main__":
    sys.exit(main())
