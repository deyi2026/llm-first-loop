---
method_id: verify-object-anchored-claims-via-ref-and-pinned-copy-not-stale-worktree-8e80ced9a155
name: verify-object-anchored-claims-via-ref-and-pinned-copy-not-stale-worktree
description: 当待核事实的出处锚定在命名 git ref、blob SHA 或 commit 固定发布副本（如 .releases/<sha>/）上，而当前 checkout 已观测为 detached/与该 ref 分叉（或路径在 worktree 缺失但 ls-tree 显示存在）时：核验读取直接打在锚面——git ls-tree、git show ref:path | shasum、pinned 路径直读直 hash；不要在过期 checkout 上 hash/grep。worktree 缺文件或空 grep 只证明 checkout 过期，应作为 HEAD≠锚 的分叉发现单独上报，不是断言的反证，也不触发 branch/worktree 全量身份排查；锚哈希命中即同时完成断言核验与仓库身份确认，运行时门禁常量也从与运行服务 git_head 对齐的 pinned 副本读取。
aliases: main分支有但本地工作区没这个文件, detached HEAD下怎么核对blob内容, 去releases目录读线上真实代码, 空grep其实是分支过期, 对着引用的commit哈希核事实
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:edb5895a-15dd-4903-bba6-4b9850b0ccd5:2918:6c3928a5af25558572e6
evidence_refs: learning:learn:7a1666197aac
created_at: 2026-12-05T11:43:48.292089+08:00
updated_at: 2026-12-05T11:43:48.292089+08:00
---
## Trigger
指令/待核断言引用 refs/<name>:path、blob SHA 或 commit 固定发布副本，且本地 checkout 已观测 HEAD≠该 ref（detached、落后或分叉），或该路径在 worktree 缺失而 ls-tree 存在。

## Discriminator
引用面本身是对象寻址、可直接读取的（git show/cat-file、pinned 目录直读），且同一输出已显示 HEAD 与被引 ref 的 SHA 不一致——说明 checkout 是过期读面，被引用的锚面才是断言的权威面。

## Short path
- 对每条 ref 锚定断言各一次定点探针：git ls-tree refs/<r> <path>、git show refs/<r>:<path> | shasum；对 .releases/<commit>/ 副本直接 shasum/grep 该路径
- 顺带一行 git rev-parse HEAD <ref> 把分叉记录为发现上报；不枚举 branches/worktrees 去'找对的仓库'
- 门禁常量/运行协议等事实改从 pinned 副本读取，且该副本须与运行中服务回执的 git_head 同 commit
- 锚面哈希与断言引用一致 ⇒ 断言裁决完成且仓库身份同时确认，直接进入下一未知量

## Stop conditions
- 锚面哈希/内容与断言引用一致，被争议事实已裁决
- 锚面不可达（git 对象缺失/副本目录不存在）——此时仓库身份与发现才升级为第一未知量

## Verification
- shasum(git show refs/<r>:<path>) 等于断言引用的内容哈希；.releases 固定副本哈希与之一致
- 所读 pinned 副本对应运行中服务回执的 git_head（如 architecture_status services[].git_head），确认读的是真实运行版本

## Counterexamples
- 断言针对当前 worktree 的自身状态（dirty、未提交修改、本地实验产物）——checkout 本身就是锚面，本方法不适用
- 目标是修改文件而非核验断言——写操作必须先落到正确分支/worktree，对象库只读不写
- ref/pinned 副本不可达或目录布局完全不符——权威仓库定位成为第一未知量，需先做身份发现
- 引用只有裸文件名/行号、无 ref 或版本锚，且 checkout 未观测异常——按普通 worktree 读取处理
