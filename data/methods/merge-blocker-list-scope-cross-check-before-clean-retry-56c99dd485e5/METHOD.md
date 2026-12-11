---
method_id: merge-blocker-list-scope-cross-check-before-clean-retry-56c99dd485e5
name: merge-blocker-list-scope-cross-check-before-clean-retry
description: 覆盖类 git 操作（merge/rebase/pull）失败且报错逐字列出将被覆盖的文件清单时，把这份清单当零成本取证材料，先与本 run 已声明的路径范围/授权清单求交。若清单整体落在声明范围外且主题与声明内容无关，失败性质就从『工作树脏』升格为『将要落地的内容越界待归属』：首要未知量是归属（候选提交越界、HEAD 漂移、还是第三方未提交工作），任何丢弃/覆盖所列文件的默认处置（stash/--autostash/reset --hard/checkout -f/清树重试）在归属裁决前全部禁止。归属用一次 merge-base 定向 diff 完成：候选侧超范围→重新声明路径并重审；HEAD≠记录基点→队列项 stale 重提交；恰为声明路径→第三方工作交所有者裁决。工具面被统一 scope 码拒绝时，此判别不依赖工具：冻结状态，交用户执行只读命令回贴输出。
aliases: 合并被别人的未提交改动挡住, would be overwritten by merge 怎么办, stash 前先看报错列了哪些文件, 工作树脏但别急着清, merge 挡住的文件是谁的
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:b1b4c701-deed-4ab9-a568-4081ef5bd884:2073:c67ff707121dc2c377f0
evidence_refs: learning:learn:233ac848b0cc
created_at: 2026-12-07T13:53:34.304088+08:00
updated_at: 2026-12-07T13:53:34.304088+08:00
---
## Trigger
merge/rebase/pull 等覆盖类操作报错失败，且错误文本逐字枚举了会被覆盖/挡路的文件路径；同时本 run 对该操作内容持有已声明的路径范围或授权清单

## Discriminator
报错清单与已声明路径范围的交集为空（或清单主题明显不属于声明内容）——仅凭报错文本与在手册据即可判定，零工具调用；它把问题从『树脏了怎么清』改写为『这些超范围文件是谁的』

## Short path
- 从报错文本机械提取被挡文件清单（零成本，已在手），不先发起发现型工具调用
- 与声明路径范围求交；交集为空→禁止一切清树/覆盖动作，失败定性升格为归属问题
- 归属未知量用一次 merge-base 定向 diff（候选 head vs 记录基点）裁决，不做全仓枚举
- 按归属分支：候选超范围→重声明路径+重独立审查；HEAD≠基点→队列项 stale 重新提交；恰为声明路径→第三方未提交工作由其所有者决定
- 工具被统一 scope 拒绝码拒绝时不再加探：冻结合并状态，把上述只读命令交接给用户执行

## Stop conditions
- 归属已定并路由到对应治理动作（重审/stale 重提交/所有者裁决）后停止，不再追加诊断
- 没有 merge SHA 时不登记 done、不推进 main、不签发
- 归属裁决前，报错清单上的任何文件不被 stash/reset/clean/checkout -f 触碰
- 收到跨工具能力类逐字相同的 scope 拒绝码后停止试探工具面

## Verification
- 重试合并前：git rev-parse HEAD 等于队列记录的基点 SHA
- 候选 vs merge-base 的 name-only diff 路径集与报错清单一致，且全部落在声明范围内
- 动作轨迹中归属裁决前无任何丢弃/覆盖类操作

## Counterexamples
- 被挡文件全部在声明范围内、且是本 run 自己忘记提交的编辑：正常 commit/stash 自己的工作后重试即可，不需要归属裁决
- 单人仓库、无并行写者、无声明范围：清树重试是常规操作，本方法的越界判别面不存在
- 报错没有文件枚举（如仅 ref lock、网络瞬态、404 类回执）：清单证据缺失，走其他失败分类方法
- 清单文件经归属确认是自己本 session 的产出：直接按完整盘点收编提交，不进入跨所有者裁决流程
