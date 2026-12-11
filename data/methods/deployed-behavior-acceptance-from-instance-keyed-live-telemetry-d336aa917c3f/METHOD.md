---
method_id: deployed-behavior-acceptance-from-instance-keyed-live-telemetry-d336aa917c3f
name: deployed-behavior-acceptance-from-instance-keyed-live-telemetry
description: 验收已部署系统最近的真实行为（缓存命中率/错误率等）时，权威数据面是以部署实例为键的活体遥测/日志，而不是源码内容搜索、陈旧历史账本或离线工具：先从部署回执固定实例键（runtime_pid、SHA、启动时间），一次廉价枚举 runtime 自身输出面（data/observability、event_logs、命名遥测通道）定位日志，再按实例键+部署时间过滤枚举部署后全部记录（任何单一快照都不是全集），按用户分段口径计算指标；正常样本不足才走预授权的短小有界补测（复用现有探针），并保留『离线≠实测、不混模型』边界。
aliases: 部署后验收从真实流量日志算命中率, cache.window 生产遥测取数, 内容搜索命中全是 site-packages 依赖代码, 旧观测账本先查时间戳再信, 离线哈希证据不能冒充实测命中率, 样本不足就保留待验别虚报完成
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:10a16575-2955-437e-be0b-d8a6668e8c77:1146:8da61b9e8a7d4e343d8a
evidence_refs: learning:learn:460dd04229d8
created_at: 2026-11-27T00:04:59.812903+08:00
updated_at: 2026-11-27T00:04:59.812903+08:00
---
## Trigger
需要对刚部署/重启的系统出『真实行为』验收指标，且部署回执已提供实例键（PID/SHA/启动时间），用户或可信方刚演示过针对当前部署的逐请求查询样例。

## Discriminator
进入搜索前已有两条事实：①用户消息中含一条当前 SHA 的逐请求用量样例（证明按部署实例记录的活体遥测存在且可查）；②部署回执给出每服务 runtime_pid/启动时间等实例键。目标事实因此位于 runtime 自身输出面、可用实例键+时间过滤；它不在源码提及该字段的位置、不在 .venv 依赖代码、不在陈旧账本。

## Short path
- 从部署回执固定实例键：runtime_pid、SHA、启动时间（同时完成部署证据登记）
- 一次廉价输出面枚举（ls data/、observability/event_logs）定位 runtime 自写的遥测通道；如需内容搜索，仅限项目自有目录并显式排除 .venv/site-packages
- 按实例键+部署时间过滤，枚举部署后全部记录，不把单一快照当全集
- 按用户分段口径（模型/Run；冷启动、规则/授权更新、provider 冷缓存、压力折叠）计算加权指标
- 正常样本不足时才走预授权补测：短小有界真实 provider 调用、复用现有探针与离线证据
- 核对遥测条目实例键与部署回执一致后登记证据、收口

## Stop conditions
- 部署后样本已按实例键取证并完成分段计算，登记后即停，不做『再确认几个』
- 正常样本不足 → 显式保留实测待验状态并列明所需样本，不虚报完成
- 遥测面不存在或无法按实例键过滤 → 切换到预授权有界补测，而不是继续加宽搜索

## Verification
- 抽取的遥测记录携带 runtime_pid/时间戳且与部署回执逐字段吻合
- 指标按模型/Run 分算不混算；合成对照样本（冷/热短调用）与生产遥测分开标注，离线证据只作机制佐证

## Counterexamples
- 验收对象是纯离线交付（无活体流量、无遥测面）：只能用离线哈希/测试证据并保留『非实测』标注，本卡不适用
- 用户已提供全部所需遥测数据且原始日志不可访问：直接复用其数字，不要进仓库自寻
- 验收对象是静态制品（配置是否生效、能力是否接线）：走链端点/定义面验证类方法，不套本卡
