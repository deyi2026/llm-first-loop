---
method_id: policy-blocked-host-probe-verify-via-service-selfreport-endpoint-409da65693b4
name: policy-blocked-host-probe-verify-via-service-selfreport-endpoint
description: 宿主级测量通道（进程采样/资源占用等宿主工具）被沙盒策略以二进制 EPERM 拦截，或被管道掩蔽成 exit-0 空内容的成功形回执时：分类为确定性能力边界，立即停止同通道换参重试；改打目标服务自报的权威端点（如 /health）核验它真正能回答的开放未知量（版本身份、knowledge/配置状态、quarantine），并将其无法回答的子未知量（如 per-process CPU 曲线）显式列为移交项，不冒充已验证。首探禁止 stderr 抑制与管道尾吞错，让错误类在第一跳显形。
aliases: 沙盒禁用ps后怎么确认服务状态, curl health查运行版本, 拿不到CPU占用怎么交接, 命令exit 0却没数据先查沙盒, 被拒权限别硬重试换服务自报接口
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:60178c68-fce2-4139-ab20-8de4cd35fa3c:8727:450cf3b9442d7c9d185f
evidence_refs: learning:learn:b431aec9213a
created_at: 2026-11-29T08:55:52.418558+08:00
updated_at: 2026-11-29T08:55:52.418558+08:00
---
## Trigger
需要对运行中服务做宿主级测量/检查（进程采样、资源占用、文件态）时，回执出现二进制级 'Operation not permitted'/EPERM，或 exit-0 却缺失应有内容行的成功形回执，且同会话回执横幅已宣告沙盒/exec 降级。

## Discriminator
当时已可见的两条判别事实：(1) stderr 指向二进制本身的 EPERM 是策略拦截——确定性、非瞬态、也非'进程不存在'；(2) 权威服务回执已确认该 PID 存活，而被拦通道的回执 exit-0 却无进程行——回执互相矛盾指向'通道不可信'而非'目标缺失'。两者任一出现即终止该通道的参数枚举。

## Short path
- 先用权威回执（desired/live 快照）确证存活与身份，列出真正开放的未知量；已被权威面回答或已被操作方预留的未知量不再另起通道重测
- 若仍需宿主级测量：首探保留错误类（不抑制 stderr、不用管道尾命令吞退出码），一跳拿到可分类的信号
- 策略类 EPERM 被证实 → 停止同通道换参枚举，改打服务自报权威端点
- 把原未知量按替代面能力拆分：它能逐字段回答的（git_head/版本号/quarantine/配置生效）就地核验；不能回答的（进程级资源曲线）显式移交操作方，可附间接证据但标注强度
- 自报端点载荷与 desired 回执逐字段一致后停止

## Stop conditions
- 服务自报端点已逐字段确认全部 in-bounds 开放未知量，剩余子未知量已显式写入移交项
- 策略类 EPERM 且不存在任何 in-bounds 替代面 → 立即移交，不再发起同通道或相邻猜测调用
- EPERM 证据为瞬态/资源类（timeout、资源暂不可用）→ 本方法不适用，走重试/降载分支

## Verification
- 自报端点载荷中的 git_head/version/build 字段与权威 desired/live 回执逐字段一致，才可宣称'版本身份生产生效'
- 交付物中必须区分已验证项（引用自报端点字段）与显式 pending/移交项（被拦截的测量），不得用相邻端点数据冒充被拦指标
- 间接证据（如响应即时）只作降级佐证并明示其强度上限

## Counterexamples
- 沙盒未降级、宿主工具可用且该指标是本方必须闭环的验收未知量 → 直接采样，不要绕道自报端点
- 服务自报端点同样不含开放未知量所需数据（如需进程级数据而服务不暴露）→ 不烧这次调用，直接移交
- 错误为瞬态类（timeout/资源暂时不可用）而非策略类权限拒绝 → 重试或降载，不套用'立即改道'
- 服务回执与 desired 冲突或来源不可信时，其自报端点不构成权威面，需换独立证据源而非自证
