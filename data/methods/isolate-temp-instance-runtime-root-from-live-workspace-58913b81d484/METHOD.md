---
method_id: isolate-temp-instance-runtime-root-from-live-workspace-58913b81d484
name: isolate-temp-instance-runtime-root-from-live-workspace
description: 当被测服务的临时验证实例运行在一个本身即生产/共享运行时根的工作区时，实例的持久化行为默认落在生产状态上。本集首轮 harness 以仓库根作 runtime root，配置端点 default-model 在 .env 已有 LLM_MODEL 时走持久化分支，把生产 LLM_MODEL 覆盖成 mock 模型，被迫事后恢复并在线复核。正确做法：启动前认出『仓库根=生产运行时根』信号（生产服务回执、活 .env/runtime.toml、活审计目录），为实例建独立 runtime root 并复制配置、独立端口；收口用 mtime/指纹证明共享文件未被动、在线只读回执确认生产配置复原。
aliases: 起临时服务别写坏生产配置, 验证脚本把生产env覆盖了, 共享工作区跑实例先换运行目录, 故障演练前复制配置到缓存目录, mock上游配置误写生产模型
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:92e0a995-8245-4ace-a79b-97f9011d3902:1642:80c305669bfc2c974ee4
evidence_refs: learning:learn:4f820b50a56a
created_at: 2026-12-21T10:25:12.313011+08:00
updated_at: 2026-12-21T10:25:12.313011+08:00
---
## Trigger
在多服务共享的工作区里为被测服务拉起临时实例做故障注入/行为验证，且验证流程会调用带持久化分支的配置端点（例如把 default-model 指向 mock upstream）时

## Discriminator
启动前已可观察的『仓库根即生产运行时根』信号：服务状态回执显示生产服务自此运行（gen/alive/verify ok）、仓库 .env/runtime.toml 为生产配置、data/audit 为活账本。该信号成立时，临时实例的默认 cwd/runtime root 就是共享可变状态，任何持久化写都会命中生产配置——与实例是否『本意只读』无关。

## Short path
- 明确未知量：如何在不触碰生产状态的前提下取得 429/超时/网络替补的实机回执
- 用已有服务状态回执确认仓库根=生产运行时根，判定『默认 cwd 起实例』不安全
- 先建独立 runtime root（缓存目录），复制 .env/runtime.toml，实例用独立端口，被测 src 固定 commit
- 在隔离实例上调用配置端点指向 mock upstream（127.0.0.1 独立端口），生产面零依赖
- 跑有界场景集，落 results/日志为证据
- 收口验证：共享文件 mtime/指纹前后不变 + 在线只读确认生产配置为原值，命中即停

## Stop conditions
- 生产侧共享文件（.env/runtime.toml/审计目录）末次运行前后 mtime 或指纹不变，且隔离实例证据齐备 → 停止，不再追加场景
- 检测到共享文件已被写 → 立即中止场景执行：先恢复生产配置并在线只读复核一致，修复 harness 隔离后才允许重跑

## Verification
- 在线只读 GET（providers/default-model）确认 configured_default_model == runtime_default_model == 恢复后的原值
- 记录并对照生产 .env 的 mtime/sha，末次运行前后不变
- 隔离实例证据（results.json、实例日志、被测 commit）可独立复现场景结果，且与生产服务无写路径交集

## Counterexamples
- 工作区是纯源码副本/沙箱：无生产服务自此运行、无活 .env → 无泄漏面，不需要整套隔离仪式（独立端口防冲突即可）
- 验证全程只读：实例以固定配置启动且不调用任何持久化端点 → 无写路径，不需要复制配置
- 验收本身要求实例访问生产数据（如联调活账本）→ 不可隔离数据，应改走快照或受管写通道，而不是硬套隔离根
