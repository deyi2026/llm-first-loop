---
method_id: verify-entrance-fix-provenance-before-live-acceptance-probe-ef02ca3f8d84
name: verify-entrance-fix-provenance-before-live-acceptance-probe
description: 验收要求对具名行为/安全修复做『真实入口活体实测』时，先证明待测入口进程实际加载的代码包含该修复：读一次运行态回执取每进程 pinned git_head 与 code_current（多进程常混版本，陈旧入口 code_current=false），用 git log 限定模块路径定点定位修复 merge commit，再对每个待测入口 merge-base --is-ancestor 核验；任一入口不含修复，其探针结果不构成修复有效性证据，应先重启/重部署而非怀疑修复本身。应拦用例必须无害化设计（如 workdir 指向非 git 目录，万一漏放时受保护动作自然 no-op），并配对不误伤用例。防止把探针打在旧代码入口上得到假阴性、误判修复失效并引发连锁排查。
aliases: 探针别打在跑旧代码的入口上, 漏放也不出事的拦截测试怎么设计, 实测前先确认闸进程里有没有这个修复, 多服务混版本时验收结果算不算数, 活体拦截测试先查代码版本
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:d501a094-250d-4855-96bd-b6ceab028b0c:0:0506821b4529bfc039df
evidence_refs: learning:learn:ef09478e5192
created_at: 2026-12-04T01:24:27.036476+08:00
updated_at: 2026-12-04T01:24:27.036476+08:00
---
## Trigger
任务/验收标准要求对某个具名行为或安全修复做『真实入口活体实测』（应拦+不误伤对照），而运行态由多进程/多服务承载、各自 pinned git_head 可能不一致，回执中已出现 code_current=false 的陈旧入口时。

## Discriminator
运行态回执逐进程给出的 pinned git_head 与 code_current（cli@63fde69c2 code_current=false，web/feishu@69d275a0d），加上由模块 git 历史定点定位到的修复 merge commit（PR#132=2f1d68096）：『修复 commit 是否为待测入口 pinned HEAD 的祖先』决定该入口的实测结果是否构成有效证据——此事实在探针运行前即可核验。

## Short path
- 从验收标准具名修复与模块（goal 文本已点名 review_host_admission._strip_heredoc_units），沿项目 src 布局定点到模块路径
- 读一次运行态/进程回执，取每个候选入口的 pinned git_head 与 code_current，识别混版本入口
- git log 限定该模块路径（或 -S 行为标记）一次定位修复 merge commit，不做全工作区文件枚举
- 对每个待测入口执行 merge-base --is-ancestor <fix> <pinned_head>：全真→实测可采信；有假→该入口结果不作证据，先重启/重部署或换入口
- 设计对照探针：应拦用例无害化（workdir 指到非 git 目录，万一漏放 push 因非 repo 自然 no-op）；不误伤用例用纯写文档命令
- 两例结果与验收预期对照一致、回执落盘即停止；实测中发现的闸提示语与实际行为不一致等副作用发现如实另行记录

## Stop conditions
- 所有待测入口已证实含修复，且应拦/不误伤两例结果均符合验收预期，回执落盘
- 任一待测入口 pinned HEAD 不含修复：不在该入口采信探针结果，转处理版本问题（重启/重部署）而非怀疑修复本身
- 应拦用例无法无害化（miss 会真实执行受保护动作）：不运行该探针，改走受管审查/干跑路径

## Verification
- 每个被测入口留有 merge-base --is-ancestor 退出码 0 的记录（修复 commit ∈ 入口 pinned HEAD）
- 应拦用例回执显示闸拦截且『动作未执行』；不误伤用例 exit 0 且产物内容正确
- 应拦探针的漏放后果在设计上已被中和（如非 repo 目录），且该设计与探针调用同记录留痕

## Counterexamples
- 单入口且回执 code_current=true、进程启动晚于修复合入：无需祖先链核验，直接实测
- 修复对象是配置/数据而非代码提交（无 commit 可查祖先）：走配置生效端点验证（启动时间 vs mtime、行为产物），不套本方法
- 入口不可 pin（外部托管服务、无进程回执）：实测只能证明端点行为，不构成修复版本证据，不得据此宣布修复已验证
- 闸拦截失败会造成真实不可逆副作用且无法无害化：硬边界，禁止构造该探针
