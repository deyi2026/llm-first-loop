---
method_id: resolve-pinned-sha-location-via-git-index-not-plausible-path-guess-390150b7e56a
name: resolve-pinned-sha-location-via-git-index-not-plausible-path-guess
description: 交接/指令钉死精确对象身份（完整 commit/tree sha）但未给出文件位置时，把该身份当主键直接查系统的 identity→location 索引（git worktree list / branch --contains），一跳得到分支与工作区路径，再核 HEAD/tree/porcelain 与钉死值逐字一致即停止发现。禁止两件事：用语境拼一个貌似合理的目录名当第一跳；手里已有精确哈希却先做全文件名/全目录宽搜索。只有 git 索引查无此对象或工件不在版本控制内时，才升级到名称/目录类宽发现面。
aliases: 拿到提交号先反查分支, 别拼目录名先查仓库索引, 按对象哈希定位代码位置, 指令没给路径怎么找候选代码, 哈希锚点定位工作区
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:4d443578-66bf-4154-b0ef-0dd286411702:2149:0c99e26c3d87c2616647
evidence_refs: learning:learn:b7086a20d656
created_at: 2026-12-10T00:39:46.255426+08:00
updated_at: 2026-12-10T00:39:46.255426+08:00
---
## Trigger
指令或交接文本已给出目标工件的精确内容身份（如完整 commit/tree sha），但该工件在文件系统中的实际位置（仓库根/worktree 路径）没有任何回执给出，需要先定位才能继续核验、冻结或搭验证环境。

## Discriminator
当时已知的权威锚点只有指令钉死的完整 sha 与 git 仓库本身；git 元数据正是 sha→branch→worktree 的确定性索引。而任何被拼出来的『像样』目录名（如 <feature>-worktree）在指令文本与已有回执中零出处——『身份有出处、路径无出处』这个差就是首跳必须走 git 索引而非猜路径的分流信号。

## Short path
- 一次 pwd 确认执行沙盒内真实可达的仓库根（未知量：根路径）。
- 用指令中逐字给出的 sha 发一次 git 元数据查询（worktree list / branch --contains），解析 identity→branch→worktree 路径（未知量：该提交落在哪个工作区）。
- 直读定位到的 worktree，核 rev-parse HEAD 与 tree 是否与指令钉死值一致、porcelain 是否为 0。
- 一致即停止发现，进入冻结/验证环境搭建；查无此对象或不一致才转入宽发现面。

## Stop conditions
- git 回执给出唯一分支与 worktree 路径，且 HEAD/tree 与指令中的 sha 逐字一致。
- git 报告该 sha 不属于任何本地 worktree/分支——此时才升级到目录/名称检索类发现。

## Verification
- 定位链条上每一步的下一跳都可追溯到上一条工具回执；不存在对拼造路径的失败重试，也不存在 sha 在手却先做的全文件名/全目录枚举。
- 最终 worktree 的 rev-parse HEAD 与 tree id 与指令文本逐字相等，porcelain=0。

## Counterexamples
- 指令只给模糊称谓（『那个 v13 的树』）而无精确身份锚点：git 索引无从查起，应先澄清或走名称检索，本方法首跳不适用。
- 早前回执已给出该工件的准确路径：直接使用，不必再查索引。
- 目标工件不受 git 管理（纯数据目录/外部资源）：不存在 identity→location 索引，需按该存储自身的寻址方案定位。
- 本地仓库未含该对象（未 fetch 或在另一 clone）：按『索引缺失』升级获取来源，而不是对同一查询反复换参数重试。
