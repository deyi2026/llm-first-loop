---
method_id: preflight-candidate-delta-vs-authoritative-base-before-full-review-d1d0aca529f0
name: preflight-candidate-delta-vs-authoritative-base-before-full-review
description: 向慢且贵的第三方全量验证（full_test 独审/R9、长 CI）提交分支/worktree 候选前，先用一条本地命令重算验证器将消费的材料表面：merge-base(候选, 权威基线 origin/main) + diff --name-only，与声明的增量清单对账。表面超出声明范围（成片还原加固/删除测试）或 fork 点落后于并行推进的 main 时，先吸收基线重建候选再受理。二手『仅N文件增量』断言是可核验的机械事实，不是免检通行证。受理被拒时第一步 rev-parse 权威 ref 与 HEAD 分支归属一次定位，不连续换假设重试。本集一次约24分钟全量审查打回、三次 main 直写拒绝、plumbing 绕行与 no_delta 误诊，均可由受理前这条秒级对账消除。
aliases: 送审前自己先diff一遍, 旧基线没跟上main就跑全量审查, 审查打回发现一大片revert, 二手增量结论别直接采信, 长审查前的材料预检
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:60178c68-fce2-4139-ab20-8de4cd35fa3c:5783:7d766c4473a377e2ea0f
evidence_refs: learning:learn:f55f0b524c9f
created_at: 2026-11-27T00:35:29.876111+08:00
updated_at: 2026-11-27T00:35:29.876111+08:00
---
## Trigger
即将为分支/worktree 候选支付慢且贵的第三方全量验证（full_test 独审/R9、长 CI），而候选相对权威基线 origin/main 的 committed delta 表面尚无本地机械对账；依据仅有二手或子集范围的『仅N文件增量』断言，且 main 正被并行会话推进。

## Discriminator
受理当时已可见、一条 merge-base+diff --name-only 即可核验的事实：回执断言『仅4文件增量』，而候选 fork 自旧基线且 main 同期前进。对账表面若与断言不符（几十个 scripts/tests 路径被还原），即证明基线过旧——先重建，不受理。

## Short path
- 明确未知量：候选相对当前 origin/main 的真实 committed delta 表面是否等于声明增量？在候选树内一次 git merge-base HEAD origin/main + git diff --name-only <base>..HEAD 对账
- 表面超出声明（成片还原）→ 判定基线过旧：在最新基线重建候选（clone@origin/main + 迁移声明文件），不支付旧材料的审查预算
- 重建时核验分支归属：checkout -b 不经管道吞退出码，git symbolic-ref HEAD 确认不在 main 上，避免直写守卫拒绝与 ref 误挪
- 受理前二次对账：git rev-parse refs/heads/main == 权威远端 sha，且 diff --name-only 相对 merge-base 恰为声明清单
- 一次受理全量验证并按 waiting protocol 等终态；终态 FINGERPRINT 匹配受理回执 candidate_sha256 即停

## Stop conditions
- 对账表面与声明增量一致且 merge-base == 权威远端 HEAD 时才提交受理；不一致则先修基线
- 审查终态回执（verdict + FINGERPRINT == candidate_sha256）到达即停止等待，无 post-sufficiency 轮询
- 受理被拒（如 no_delta）时，第一步 rev-parse 权威 ref 实际指向与 HEAD 所属分支，一次定位真因后即重受理，禁止连续换假设

## Verification
- 受理前 diff --name-only 相对 merge-base 的路径集合与声明增量清单逐路径一致
- git rev-parse refs/heads/main == ls-remote 权威 sha；git symbolic-ref HEAD 在功能分支而非 main
- 审查终态 FINGERPRINT 与受理回执 candidate_sha256 一致

## Counterexamples
- 受理回执已由审查器自身计算并给出材料（material_chars/scope/delta 已在案）时，本地重算属重复劳动——本方法针对材料未被任何一方机械计算过的受理
- 无上游权威基线的独立仓库，或审查对象就是基线本身（审 main 自身）时，merge-base 对账不适用
- 大 delta 表面本身就是声明意图（显式 revert/rebase 型 PR）时，表面大不是异常信号，不触发重建
- 验证器消费的是工作树/未跟踪文件而非 committed delta 时，应对账它实际消费的那个表面，而非提交差
