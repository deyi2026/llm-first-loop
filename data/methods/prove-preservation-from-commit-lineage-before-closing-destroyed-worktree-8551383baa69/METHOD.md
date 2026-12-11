---
method_id: prove-preservation-from-commit-lineage-before-closing-destroyed-worktree-8551383baa69
name: prove-preservation-from-commit-lineage-before-closing-destroyed-worktree-lane
description: 受管 lane 账本取证：当旧 lane 登记的 worktree 与本地 branch ref 已消失、工作区本体无法直接检查时，'有无未提交成果/删除前是否已保全/可否关闭释放路径'不由恢复工作区或宽扫备份回答，而由提交链证据链回答：登记 HEAD 是当前 main 祖先 + 登记路径清单在该 HEAD 提交树逐一 EXISTS + 关键语义内容标记 grep 命中 + 远端 ref 仍钉住同一 SHA。四证据齐备→裁定已保全、可安全关闭并分级给交接意见；任一缺失→降级为明确未知并转向备份/原会话取证。对仍存在的 worktree 另用 HEAD+porcelain 判未提交成果。
aliases: 删掉的工作区成果丢没丢怎么查, 旧分支没了任务还能放心关吗, 关历史lane前怎么证明没丢东西, 登记的文件都在主线里算不算已保全, 交接前核对已合并证据
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:60178c68-fce2-4139-ab20-8de4cd35fa3c:9669:2d510dbef009ef660157
evidence_refs: learning:learn:16ef27649aea
created_at: 2026-12-04T08:05:35.386753+08:00
updated_at: 2026-12-04T08:05:35.386753+08:00
---
## Trigger
受管交付中对旧 lane 做只读取证：其登记的 worktree 与本地 branch ref 已不存在，需裁决有无未提交成果、删除前是否已保全、可否关闭并释放登记路径，而工作区已不可直接检查

## Discriminator
读账本后当时已知该 lane 的登记 HEAD SHA、登记路径清单与远端 ref：登记 HEAD 是否当前 main 的祖先、登记路径在该提交树是否逐一 EXISTS、内容标记可否 grep 命中、远端 ref 是否钉同一 SHA——这条链当时即可把'工作区消失'从疑似丢失缩成已保全，无需恢复工作区

## Short path
- 用 lane 精确 id 一次账本内容搜索，取出登记 HEAD SHA、登记路径清单、worktree/branch 声明；未知量=权威身份与登记内容面
- 机械探针核消失事实：ls worktree 路径、show-ref 查本地+远端 branch、merge-base --is-ancestor 对 current main；未知量=登记态与现实差异
- 保全取证只沿登记路径清单做：限定提交区间的 diff --name-only + 逐路径 EXISTS + 语义内容标记 grep 计数；未知量=删除前内容是否已进 main 链
- 核远端 ref 是否仍钉住登记 SHA；未知量=Git 对象可达性（对象未丢）
- 对仍存在的 lane/worktree：HEAD 在 main 链 + porcelain 是否为空；未知量=留作记录还是同批关闭
- 四证据合成→出具分级交接意见（同意关闭/可留/明确未知），停止

## Stop conditions
- 登记 HEAD 是 main 祖先、登记路径全部 EXISTS 于该提交、内容标记命中、远端 ref 同 SHA：保全已证实，出具关闭/释放意见
- 任一证据缺失（路径缺失/标记未命中/远端不含 SHA/HEAD 非祖先）：不下'已保全'结论，明确标注未知并指向备份与原会话取证

## Verification
- 每条任务前置恰好映射一个机械探针与一条可引用回执（is-ancestor 通过、逐路径 EXISTS、grep 计数、porcelain=0），不做额外枚举
- '无未提交成果'须由 ancestry+内容存在（worktree 存在时再加 porcelain 空）多证据合成，不靠单一信号；全程只读，不改任何对象

## Counterexamples
- 登记 HEAD 不是当前 main 祖先且远端 ref 也已消失：可能真丢工作，本方法不适用，转备份/reflog/原会话恢复取证
- worktree 仍存在且 porcelain 非空：先按未提交清单做保全/salvage，不能只凭提交链下'已保全'结论
- 账本登记 paths 为空或与该提交变更面对不上：路径 EXISTS 无法证明保全，需换证据源
- 任务是允许写入的实际关闭/登记而非只读取证：需另加 schema 与 CAS 前置，本方法只覆盖取证裁决面
