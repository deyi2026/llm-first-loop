---
title: 命令闸保守哨兵的两类高频误拦：命令替换+git 字样、同命令内管道之后的 git commit
scenario: 多会话并行（存在他人 live lane）时用 execute_command 跑含 git 字样的命令。
root_cause: 命令闸对无法静态解析的执行形态一律保守哨兵（设计如此，不是误判缺陷）；但回执文案没有把“哨兵”与“真实解析出 main 目标”区分到模型可见的程度。
solution: |
  被拒回执为 main_commit_other_lane 且自己并没有写 main 时，先判是否哨兵：
  1) 去掉命令替换 `$(…)`、反引号、进程替换——只读查询改用显式 SHA 或分两步取值；heredoc 正文里也避免出现独立的 git 字样（必要时把含 git 的正文换成不含该词的等价写法或拆到 edit_file 写文件）。
  2) 含 git commit 的提交命令单独一条线性命令（只用 && 串 cd），不要在同一条里先出现 `|`、`||`、`&`；带管道的检查放下一条调用。
  3) 提交目标是自己的 lane 分支时无需换路，按上述改写即可；不要用脚本包装去绕闸。
evidence: 2026-11-26/27 本会话三次真实被拒回执：(1) `git merge-base HEAD main` 与 `$(git merge-base …)` 并存的只读命令；(2) heredoc 正文含 git_push 子串、命令尾部含 `$(wc -c < file)`；(3) 同一命令前段出现 `git status --short | grep …`，后段的 `git commit -m … -- <docs 路径>` 被判 main_commit_other_lane（当时 cwd 是 lane 工作树、分支是 lane 分支）。改为单一线性 `cd <lane> && git commit …` 后成功（981145504）。
tags: [execute_command, lane_main_write_guard, sentinel, git]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-11-27T01:15:54.233736+08:00"
updated_at: "2026-11-27T01:15:54.233736+08:00"
---

代码锚点：src/llm_loop/core/lane_main_write_guard.py —— _git_verbs 在原文含 git 字样（\bgit\b）时进入解析；遇到命令替换/反引号/进程替换（"$("、"`"、"<("、">("）返回保守哨兵 ("commit", [], "")，目标仓库不明 ⇒ 保守当 main；_SEG_SUBSHELL（| & ||）把 shell_cwd 置 ""（未知）且不恢复，其后的 commit 动词同样按 main 处理。他人 live lane 存在时即返回 main_commit_other_lane。回执里的通用文案不含哨兵原因标签，容易误以为真的写了 main。

代价：每次被拒浪费一轮；把只读查询误当“需要换路”会绕远。

适用边界：仅在存在他人 live lane 时触发；自己的 lane 分支提交本身是被允许的。