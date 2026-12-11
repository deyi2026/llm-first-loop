---
method_id: observed-write-denial-as-domain-terminal-route-to-formal-authority-chann-ae40215f7c73
name: observed-write-denial-as-domain-terminal-route-to-formal-authority-channel
description: 把宿主签发的一次权限拒绝回执当作整个能力域的终局判别事实，而非单次操作失败：同一沙箱强制机制覆盖域内所有同类写操作，换工具换参数重试注定同败。收到此类回执时应按『强制域』而非『单条命令』登记边界；当后续门禁/CI 要求该域内的新写操作时，跳过本地通道枚举，至多探测一次权限机制不同的受管入口，随即转入匹配的正式授权入口（冻结精确命令、持久化断点、如实回报 WAITING），并拒绝任何绕过安全钩子的技术旁路。
aliases: EPERM 写不进 .git 怎么提交, 沙盒挡住 commit 找谁授权, 权限被拒就别换命令重试, 门禁要新提交但本地只读, 无租约提交失败走正式审批入口
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:71f9cd02-d7fd-4b43-bcdb-2973cce75204:39:80af4e4f61ffcc2cf5f9
evidence_refs: learning:learn:e78e75711627
created_at: 2026-12-01T13:06:20.049097+08:00
updated_at: 2026-12-01T13:06:20.049097+08:00
---
## Trigger
受管/沙箱会话中，审查或 CI 门禁要求一次新的仓库写操作（如为满足提交门禁需补交 manifest、写入配置），而本会话更早的回执已实证同一能力域的 fail-closed 权限拒绝（如主仓 .git 下 lock 创建 Operation not permitted / EPERM，且策略行声明仅允许写工作区与缓存目录）。

## Discriminator
早期回执中的拒绝是宿主机械执行的权限类事实，域级有效：被拒路径类（.git/**）+ 显式策略行共同覆盖该域内一切同类写操作。权限类拒绝（EPERM/Operation not permitted）区别于瞬态锁竞争与自描述合同拒绝：前者不能靠重试或换通道消除，只能由更高权限方解除。

## Short path
- 收到权限拒绝回执时，按强制域登记边界事实及其出处（策略行+被拒路径），不窄化为单条命令失败
- 后续需求落入该域时，本地写通道零枚举；唯一例外是权限机制不同的受管入口（如带租约的受管提交），至多探一次
- 受管入口 fail-closed 即确认需求超出当前权限：先核对需求与授权类别匹配，再走对应的正式授权/人工入口并冻结精确命令
- 持久化断点（task-state + goal checkpoint）、更新 lane，以 WAITING/blocked 回报授权单 ID 与批准后接续清单；不采用绕过门禁钩子的 API/技术旁路

## Stop conditions
- 正式授权单已挂起且冻结命令与断点落盘，回报已含状态行
- 不同权限机制的受管写入口一次尝试即成功，需求在既有授权内闭环
- 需求被重新界定为沙箱可写工作区内即可满足的操作，域边界不适用

## Verification
- 边界登记后不再出现新的同域权限拒绝（同域写失败计数为零）
- 授权单 ID、冻结命令、断点引用均可审计；未授权动作未改动主仓 HEAD 与远端 ref
- 安全钩子链（pre-push 扫描、CI 门）未被任何旁路规避

## Counterexamples
- 拒绝是路径级而非域级：受保护审计目录拒写但普通工作区可写——工作区内的写文件照常进行，边界推断仅限被拒路径类
- 存在带租约或更高权限的受管写入口且尚未尝试：先试它一次，这是不同权限机制，不算重复探边界
- 失败是瞬态锁竞争（并发写者持锁）：走并发占用裁决方法，不升级授权
- 门禁回执 accepted:false 且 reason 自描述给出缺失字段/修正项：按合同差分机械补齐重发一次即可，不需要权限通道
