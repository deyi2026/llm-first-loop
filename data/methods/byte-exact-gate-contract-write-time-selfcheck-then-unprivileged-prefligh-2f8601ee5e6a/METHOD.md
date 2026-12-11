---
method_id: byte-exact-gate-contract-write-time-selfcheck-then-unprivileged-prefligh-2f8601ee5e6a
name: byte-exact-gate-contract-write-time-selfcheck-then-unprivileged-preflight
description: fail-closed 签发器对自产待签文件抛出命名校验码（encoding_invalid 类）时，接受判据是字节级的、只存在于门禁源码里：raw 必须逐字节等于 canonical(request)+b'\n'，canonical 取门禁自己的 sort_keys+紧凑分隔符+ensure_ascii=False 序列化，不能从 reason 名猜。行动序：先文件实测 sha 对齐调用参数排除传错件；grep reason 码直读包住它的 require() 拿确切判据；生成器改为按门禁序列化重建并在落盘前自校验字节不变式/大小上限/新指纹；再用门禁自身未授权校验干跑预检，逐层剥掉后续拒绝（生命周期不满足归 owner、新鲜度窗过期须限期重生成），全绿后才花特权/人工确认的一次性尝试。工件身份一律磁盘实测，不引用上轮记忆值。
aliases: 签发器拒收请求文件先查哪一边, 尾随换行引起的校验不过, 重签前的干跑校验, 生成脚本落盘时就自检字节, sudo 重试别带旧指纹
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:edb5895a-15dd-4903-bba6-4b9850b0ccd5:7477:fc61a58b514f39895fa1
evidence_refs: learning:learn:4f340e559493
created_at: 2026-12-08T01:49:54.797057+08:00
updated_at: 2026-12-08T01:49:54.797057+08:00
---
## Trigger
fail-closed 门禁/签发器对『我方生成器产出的待签文件』返回命名校验拒绝码，且重试入口是一次性/特权/需人工确认的（sudo + APPROVE token + 新鲜度窗）。

## Discriminator
回执 reason 已命名校验维度；文件实测 sha256 与调用传入参数一致（排除拿错文件）；文件为自产、可再生成；门禁源码里存在单一机械判据（reason 码所在 require() 的条件 + 序列化函数定义），确切字节合同可读出而非猜出。

## Short path
- 字节实况核对：ls/sha256/file 类型/首尾字节 hex/BOM，与调用传入指纹比对，确认被拒的就是目标文件
- grep 门禁源码中的 reason 码，直读包住它的 require() 得到字节级判据；顺带读其引用的序列化函数定义
- 修生成器：输出 canonical(req)+b'\n'，落盘前自校验字节不变式、大小上限、sha256 并打印新指纹；不手改旧文件字节
- 用门禁自身未授权/构造级校验干跑预检：不落盘半成品、不消耗特权尝试；新暴露的命名拒绝按其维度处置
- 干跑全绿且在新鲜度窗内，才用新指纹发起特权签发；旧失败文件保留为证据、不复用

## Stop conditions
- 本地字节不变式与门禁未授权校验均通过 → 停止修复动作，进入特权签发
- 预检暴露需他人权限或外部动作的拒绝（如 lane 状态非活跃、须 owner 重激活）→ 停在本 run，报告等待 owner，不做轮询
- 门禁源码不可读或判据无法定位 → 停止编码试错，向 owner 索取合同定义

## Verification
- 重新实测新文件 sha256，与生成器打印值一致，且 ≠ 旧失败件指纹
- 用独立解释器逐字节复验 raw == canonical(json.loads(raw)) + b'\n' 后才提交
- 特权签发命令只引用干跑通过时打印的新指纹；任何工件身份声明以磁盘实测为准，不沿用上轮答复的记忆值

## Counterexamples
- 门禁是黑盒二进制或远端服务、判据不可读：不能靠试错枚举编码，改为向 owner/文档索取合同
- 被拒文件不是自产而是第三方或 owner 输入：不得自行重写，报告字节差异请求重出
- 门禁只做 schema/字段级校验并接受任意合法 JSON：无需字节级重建，走字段差分修补的既有方法
- 门禁自身的预检路径有副作用或本身消耗一次性配额：只做本地静态自检，不跑构造级重建
