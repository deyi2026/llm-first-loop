---
method_id: prove-hidden-workspace-binding-via-durable-witnesses-and-setter-enumerat-d9b5a480eff8
name: prove-hidden-workspace-binding-via-durable-witnesses-and-setter-enumeration
description: 需要证明进程内运行时上下文值（当前Run权威workspace、会话-工作区绑定）而该值外部不可直读时：不试跑候选入口、不要求进程自省，改为三角定位durable见证——按workspace路径编码的会话分区、run.lock、registry的current指针、task_state声明、工具默认cwd——并用精确符号枚举该上下文变量的有限赋值点（run准入/宿主verify/子代理lease）。『同一会话能否合法换绑到另一worktree』由此变成逐入口的代码级裁决（新进程无pin、分区不存在、SID≠owner即不可行），并显式标注不可直读部分的局限与须宿主确认项。
aliases: 同一个session能不能挂到另一个worktree上跑, 当前run实际绑在哪个目录, 换工作区后原有会话还认不认, 进程里才有的值在外面怎么证明, 入口可行不可行先读链路别试跑
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:1ab6939c-2820-4ab4-85fa-118232e1787e:1210:de99753a61cdc100de28
evidence_refs: learning:learn:4295fcca49c2
created_at: 2026-12-05T12:19:22.811438+08:00
updated_at: 2026-12-05T12:19:22.811438+08:00
---
## Trigger
任务要求证实当前Run的权威workspace_root/绑定事实，并裁决同一会话能否合法换绑到另一worktree/工作区；目标值是进程内contextvar、宿主进程外不可直读，但存在按其取值编码的持久化产物与有限个代码赋值点。

## Discriminator
当时已可见：①任务状态回执已声明workspace值；②权威治理文档已写死换绑约束（如root-workspace会话不能由签发命令换绑到其他worktree）；③上下文变量赋值点在代码中是有限集合、会话存储按workspace路径编码分区——这三个事实在动手前就把『值是什么/谁能改/哪条路合法』从开放枚举缩成定点核验。

## Short path
- 先取已声明事实：任务状态回执的workspace字段+治理文档的换绑硬约束条款；未知量=权威值与禁止性条款
- 先解决会话存储的分区/寻址方案（读设计声明或一次探测），再定点检查：该SID分区目录、run.lock、registry current指针；未知量=durable见证指向哪个workspace
- 用精确符号名grep上下文变量赋值点并直读run准入处，确认绑定在run准入时捕获；未知量=谁有权改绑定、何时冻结
- 沿唯一可行的换绑链核对会话pin与data_dir独立性；未知量=切换后同SID解析与账本可达是否保持
- 对其余候选入口给代码级否决理由而非实跑（新进程无pin→分区缺失→Session not found；新SID≠owner_session_id→binding mismatch）；未知量=是否还有第二条合法路径
- 汇总输出：绑定证明+唯一合法路径+须宿主确认项+最小受管替代，停止

## Stop conditions
- ≥2路独立durable见证与代码setter口径一致，权威workspace已证
- 每个候选换绑入口都被代码级事实裁决（可行给链路，不可行给原因），无需执行验证
- 用户所需的唯一可批准请求及其scope已核对（freshness/snapshot一致）并输出

## Verification
- 见证相互独立且指向同一值；任何不一致即停，不得据此批准或提交
- 被否决入口的否决理由可指到具体代码行或分区缺失，而非『可能不行』
- 显式标注不可直读部分（进程内contextvar）及当前证据的局限

## Counterexamples
- 上下文值有自报接口（CLI paths自报、status端点）时：直接读，不做三角定位
- 会话存储不分workspace分区（平铺单目录）时：分区见证不存在，只能靠setter代码+宿主确认
- 判决对象是已签发工件（lease/审批记录）自身属性时：直读工件本身，不枚举setter
- 文档条款与代码事实冲突且无见证可裁决时（如文档占位符被当作已批准解释器路径）：升级宿主确认，不代认
