---
method_id: verify-frozen-request-binding-and-channel-prerequisites-before-authoriza-2728aa6f9ed4
name: verify-frozen-request-binding-and-channel-prerequisites-before-authorization
description: 为隔离 worktree 的受管特权写（如 git commit）取得或使用授权前，先用一次组合 git 探针实测目标绑定（toplevel/分支/HEAD/status/声明文件 SHA256/gitdir 可写性）；待用审批冻结的 host_cwd/仓库与实测不一致即本会话永不使用（即使随后被批准），撤回查无模型侧入口则报告 Owner 拒绝；每个候选正式通道从治理文档+工具源码读契约、从任务图与签发器实况测前置；前置缺失且治理禁止补建时不生成请求，报告真实阻塞与 Owner 正式路径（精确命令+验收），不拿低能力 grant 替代能力缺口、不改账本、不自行审批或补建禁建对象。
aliases: 审批绑错仓库还能用吗, 授权请求工作区对不上, 隔离工作区提交谁来授权, 任务图为空签不了租约, 错误审批怎么正式撤回, 拿文件写授权凑不出 git 提交
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:71f9cd02-d7fd-4b43-bcdb-2973cce75204:123:5a14b78a6ac5b74e51f8
evidence_refs: learning:learn:6414cc3a6d6d
created_at: 2026-12-01T13:19:33.073397+08:00
updated_at: 2026-12-01T13:19:33.073397+08:00
---
## Trigger
任务需要为受管/沙盒环境中的特权写（典型：隔离 worktree 里的 git commit）取得或使用授权，且存在待用审批可能冻结绑定在错误工作区，或需要在多个正式通道（低层 grant、escalation、Task Lease、Owner 本地操作）间裁决并生成请求。

## Discriminator
进入任何请求生成/使用前已有两个可测事实：①组合 git 探针回执给出目标绑定真值（toplevel/分支/HEAD/status/声明文件 SHA256）与 gitdir/objects 在沙盒内只读，而待用审批冻结的 host_cwd 指向共享主区——绑定不一致的请求即使被批准也不可用；②各通道契约与前置可定点读取权威真值：治理文档写明前置（同 owner 会话 in-progress Task+活动 Lane、HOLD 不是请求、禁止仅为授权新建 Task），工具源码写明能力边界（单文件/命令 grant 不含 git 元数据写入），registry 实测任务图为空，签发器已安装，store 方法面无 withdraw/cancel。

## Short path
- 先一次组合探针实测目标绑定与可写性（toplevel/分支/HEAD/status/声明文件 SHA256/gitdir 可写性），同时确定请求应精确绑定的字段、以及模型侧是否本可直做
- 对照待用审批的冻结绑定：不一致→本会话永不使用（即使随后被批准）；撤回需求先 grep 该 store 的方法面查有无 withdraw/cancel 入口，无入口→明确报告需 Owner 拒绝，不改账本
- 对每个候选正式通道：读治理入口文档+工具源码取得契约与前置，再到 registry 面（任务图/lane 状态）与文件系统（签发器是否已安装）实测前置是否成立
- 前置齐→生成精确绑定请求；前置缺失且治理禁止补建（如不得仅为获得授权新建 Task）→停止生成（HOLD 不是请求），报告真实阻塞+Owner 正式路径（精确命令与验收条件），保存断点，不等待审批

## Stop conditions
- 已得到可操作的正确授权请求 ID，或已确证真实阻塞并给出 Owner 正式路径与验收条件
- 待用审批冻结绑定与实测一致且覆盖本次操作类→直接使用，终止通道裁决
- 探针证明模型侧本可直做（gitdir 可写且无门禁）→直接完成操作，不进入授权流程

## Verification
- 拟生成/使用请求的绑定字段（工作区/分支/HEAD/声明文件/SHA256/verbs）与探针回执逐项一致
- 每个通道结论都能引用定义面（文档行、源码行、方法面清单）或实测回执支撑，而非推测
- 最终报告只含可操作请求 ID 或真实阻塞；确认未使用禁用审批、未拿低能力 grant 替代、未自建禁建前置对象

## Counterexamples
- 待用审批的冻结绑定与实测目标一致且能力类覆盖本次操作→直接使用，不必重新逐通道裁决
- gitdir 在沙盒内可写且无治理门禁→本地直接提交即止，不需要任何授权通道
- 通道前置缺失但治理允许补建前置对象→应先补齐前置再生成请求，而不是直接报真实阻塞
- 仓库外的一次性实验、无账本/审批体系→整套授权通道裁决不适用
