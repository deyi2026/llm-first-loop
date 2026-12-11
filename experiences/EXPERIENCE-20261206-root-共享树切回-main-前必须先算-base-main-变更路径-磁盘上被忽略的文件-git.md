---
title: root 共享树切回 main 前必须先算「base→main 变更路径 ∩ 磁盘上被忽略的文件」：git status 给的是虚假安全
scenario: "2026-12-06 D1 续：root（~/Project/llm-first-loop-mirror）detached 在 0d52015d8，main=00cc1a003 已在 .worktrees/merge-lane-1873e282-merge 干净检出；评估 root 切回 main 的可执行前置。只看 git status（4779 条非忽略未跟踪）会得出\"只有 1 个碰撞\"的结论。"
root_cause: "git 只保护\"未跟踪且未被忽略\"的文件；被忽略文件在 checkout/switch/merge 时可被静默覆盖，而 git status 默认不列忽略文件，导致\"未跟踪清单\"看起来干净。"
solution: "切换风险必须用两个集合的交集算，不能只看 status：(1) git -c core.quotepath=false diff --name-only <base> main 得到切换要写盘的路径；(2) 对这些路径逐个测 `[ -e \"$p\" ] && git check-ignore -q -- \"$p\"`——命中者即\"存在于磁盘但被忽略\"，git 切换时不做覆盖保护，会静默写掉。实测命中 5 个 ctp/probe/runs/l3_v1* 文件：base 版 .gitignore:166 的裸 `runs/` 规则把它们忽略，main 版 .gitignore:206-211 做了定向再包含并入库；main 入库的是机械脱敏副本（<WORKSPACE> 替换），root 持有原件，且 main 的 ctp/probe/runs/l3_v1/README-evidence.md:27 记录的 4 个原件 SHA-256 与 root 磁盘 shasum 实测逐位一致 → 原件只存在于 root 工作树，切换即丢。另 1 个非忽略碰撞（ctp/receipts/20261130-l3-v1-reread.md）会阻断切换（保护性），但若用移动/删除来\"解冲突\"同样丢原件。结论动作：切换前把这 6 个文件按字节复制到仓外，并记录 sha256。"
evidence: "本会话命令回执：git check-ignore -v 指向 .gitignore:166 runs/；git show main:.gitignore 第206-211行定向再包含；git hash-object 对 5 个文件与 main blob 全部 DIFF；shasum -a 256 得 6557a310/d426202d/11bc04d7/75d60c4b 与 git grep main 命中 README-evidence.md:27 记录的原件 SHA-256 逐位一致；comm 交集得非忽略碰撞 1 条。"
tags: [git, worktree, gitignore, 静默覆盖, 保全, root回归main]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-12-06T15:00:48.426503+08:00"
updated_at: "2026-12-06T15:00:48.426503+08:00"
---