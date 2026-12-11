---
title: guard 的 cd 链被管道永久污染导致非 main 分支提交被误拒，且回执措辞把「目标不可解析」误报为「commit 目标 main」
scenario: 在存在他人 live lane 时，需要在 linked worktree 的非 main 分支上执行 git commit（本例：preserve/root-d1-20261206 隔离工作树）。用「cd 路径 && … | … && git commit」这种常见链式写法会被 lane_main_write_guard 拒绝，而当前分支并非 main。
root_cause: ""
solution: "根因（main 00cc1a003 源码核实）：_SEG_PERSIST={&&, ;} 保持 cd 链；_SEG_SUBSHELL={|, ||, &, |&} 在 lane_main_write_guard.py:453-458 把 shell_cwd 置 \"\" 且只有新 cd 或 ) 弹栈才恢复——即命令里只要出现过一次管道，其后所有动词的 cwd 永久不可解析；_collect_main_write_hits 对 unresolved_cwd 保守补 branches=[\"main\"]，于是后续 commit 被判「main 直写」。姿势修正：改用 execute_command 的 workdir 参数 + 单条无 &&/无管道命令，guard 即可解析目标仓库并放行（非绕过）。附带缺陷：_commit_denial 用 all(cwd==\"\") 选措辞，只要命令里还有一个 cwd 可解析的动词（如末尾 ; git log），就会落到 verb_resolved 档，回执写成「命令含 git commit 目标 main」，与真实判定（conservative_target）不符——回执误导。另一独立限制：本沙箱对 .git/worktrees/ID/index.lock 报 EPERM（结构性），故 linked worktree 内无法产出提交对象，保全不能依赖 commit。"
evidence: "本会话实测：① 链式命令被拒，回执「命令含 git commit 目标 main，且存在他人 live lane：lane-5b063995/lane-f61694ea/lane-b8ee0c4b」；② 改用 workdir 参数 + 单条 git commit 后 guard 放行（无 denial），随后失败于沙箱 stderr「fatal: Unable to create '.git/worktrees/preserve-root-d1-20261206/index.lock': Operation not permitted」；③ 代码位置：main:src/llm_loop/core/lane_main_write_guard.py:453-458（_SEG_SUBSHELL 置 shell_cwd=\"\"）、:761-762（_SEG_PERSIST/_SEG_SUBSHELL 定义）、:1772-1780（unresolved_cwd 补 main + commit_hits）、:1874-1945（_commit_denial 三档措辞，all(cwd==\"\") 判据）。"
tags: [lane_main_write_guard, 误拦, cd链污染, 回执诚实性, 隔离工作树提交, sandbox EPERM]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-12-06T14:35:45.601295+08:00"
updated_at: "2026-12-06T14:35:45.601295+08:00"
---