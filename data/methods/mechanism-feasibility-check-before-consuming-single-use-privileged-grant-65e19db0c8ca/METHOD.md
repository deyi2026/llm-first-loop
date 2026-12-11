---
method_id: mechanism-feasibility-check-before-consuming-single-use-privileged-grant-65e19db0c8ca
name: mechanism-feasibility-check-before-consuming-single-use-privileged-grant
description: 当一条依赖特权原语的命令（sudo/setuid 安装、白名单外路径写等）需要经人工审批的单次 grant 执行时，消费授权前先做两件事：①把命令拆到原语级，与会话回执头部持续披露的环境降级清单对照（如 setuid exec 即拒 EPERM、仅白名单根可写）；②核验授权通道的真实执行语义——它是否解除该阻断，还是仅扩文件写、命令仍在沙箱 profile 内跑。若核心原语被披露硬阻断且通道不解除，则直跑、拆分、grant 扩权三条会话内路径都机制性必败：不烧单次授权，把获批命令转为 out-of-band 精确清单交真实管理员/Owner 手工执行，附前后 SHA/权限校验与零部分写入核验；报告如实写明缺项，不以部署冒充生效。首次机制性失败（EPERM 类）后即关闭该原语在本会话的全部路径，不换通道重试。
aliases: 命令注定失败就别烧人工授权, 批准前先核对通道执行语义, 越权安装交接管理员手工执行, 沙箱硬限制当硬约束先对清单, 提权申请前判机制可行性
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:c01dbd22-1efb-4f75-ab5f-86a22bedca3e:474:a6b055d63f3c715fe757
evidence_refs: learning:learn:de9d681f5b21
created_at: 2026-12-10T09:38:48.378537+08:00
updated_at: 2026-12-10T09:38:48.378537+08:00
---
## Trigger
准备发起提权申请或消费一条绑定特权命令（sudo 安装、授权路径写等）的单次人工 grant，而执行环境回执已持续披露能力降级（setuid exec→EPERM、可写根白名单、无网络等）。

## Discriminator
三个当时已可见的事实交叉：①回执头部披露的降级清单明确『setuid 二进制在沙箱内 exec 即拒 EPERM』；②拟执行命令的核心原语是 sudo（setuid）；③治理文档条款明确该安装属『真实管理员操作』，且审批回执自述授权语义为『扩授权文件写、命令仍在沙箱 profile 内执行』。三者共同判定：该命令在本会话任何路径上机制性必败。

## Short path
- 消费 grant/发提权申请前，把拟执行命令拆到原语级（哪个二进制、是否 setuid、写哪个路径、是否需网络），与最近回执头部披露的降级清单逐一对照
- 同时核验授权通道语义：是沙盒外完整执行还是仅扩授权文件写——语义不明先用无害只读探针或直接询问确认，不拿单次授权试
- 若判定机制性必败：不消费授权；把命令整理为精确最小 out-of-band 清单（备份→安装→SHA 校验→预期回执）交真实管理员/Owner，并附执行前后只读校验项
- 会话内并行完成可验证项（服务健康、端点正反例、UI、开关机制判定），报告区分『已验证』与『具体缺项』
- 若已执行且遭遇机制性失败：只读核验零部分写入（旧文件 hash 原样在位）后停止，关闭该原语全部会话内路径，不申请第二个 grant

## Stop conditions
- 判定命令核心原语属披露硬阻断且授权通道不解除 → 转 out-of-band，不再在会话内尝试任何变体
- grant 消费后命令机制性失败 → 只读核验零部分写入后停止，不重复申请
- 目标事实已由权威回执验证（健康/hash/开关机制）→ 停止补验

## Verification
- 安装前后 SHA256 对比：安装后须等于受保护 main 源码 hash
- ls -la 核对属主/权限符合治理条款（root:wheel 0555）
- 零部分写入核验：旧版本 hash 原样在位、无新增备份残片
- 激活类结论须落到具体缺项（开关为纯常量、无受管覆盖机制），禁止笼统『已生效』

## Counterexamples
- 披露降级仅涉进程/服务信息类（ps/launchctl list），命令核心是普通读写白名单根 → 不适用，直接走正规通道执行
- 环境从未披露该原语被阻断、命令也未试过 → 允许单次探针，不得凭空假设全部路径必败
- 授权通道语义明确为沙盒外完整/特权执行（而非仅扩文件写）→ 消费 grant 是正确路径
- 存在非 setuid 的等效受管实现（服务端代执行、专用受管工具）→ 先走等效实现，out-of-band 交接是最后手段
