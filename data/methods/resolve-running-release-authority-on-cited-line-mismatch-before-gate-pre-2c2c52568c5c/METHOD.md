---
method_id: resolve-running-release-authority-on-cited-line-mismatch-before-gate-pre-2c2c52568c5c
name: resolve-running-release-authority-on-cited-line-mismatch-before-gate-preflight
description: 指令以『生产/运行源码:行号』引用判据、且需在一次性正式动作前核验时，权威面是真正会执行裁决的那个版本，不是手边可漂移的工作树副本。先用运行服务回执里的 git_head 机械定位 releases 目录下对应副本，在权威面内定点检索并核对行号（引用行号应落在权威面符号行上），再逐项核验确定性判据（原样命令串、toplevel 相等、HEAD:脚本 sha==官方常量、字节大小一致）。工作树行号/结构对不上是版本漂移信号，应换权威面，而不是换关键词继续搜本地副本；核验命令保持单一简单形态，避免引号折叠/重定向复合体被保守哨兵整单拒绝。核毕即一次原样后台启动，以具名审计回执事件收口。
aliases: 引用行号对不上先查运行版本, 别拿工作树代码核生产门槛, 按服务回执钉权威版本, 去release目录核判据, 版本漂移信号怎么处理
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:edb5895a-15dd-4903-bba6-4b9850b0ccd5:3161:9040c61a8fca0ab6c6a5
evidence_refs: learning:learn:18d340471e01
created_at: 2026-12-05T12:56:14.307498+08:00
updated_at: 2026-12-05T12:56:14.307498+08:00
---
## Trigger
上游指令以『生产源码 file:line』形式引用判据或入口，要求在一次性正式调用（如受管闸门启动）前完成核验；本地工作树是与运行版本可能漂移的可编辑副本。

## Discriminator
指令中『生产源码』字样＋具体行号，与本地副本 grep 得到的符号行号对不上（如引用 6740–6769 vs 工作树 6102）＝版本漂移信号；同时运行服务回执暴露各进程 git_head、且 releases 目录按 head 存放完整副本——权威面可零推理定位，无需在本地副本上反复换措辞搜索。

## Short path
- 从服务回执取运行中进程的 git_head，定位 releases 下对应权威副本（未知量：哪个版本会执行裁决）
- 在权威副本内定点检索判据符号，核对引用行号是否落在其中（确认定位的是裁决版本而非巧合命中）
- 直读判据函数，列出全部确定性拒绝子句（未知量：接受条件是什么）
- 对实际目标 workdir 逐项核验：命令原样、toplevel 相等、HEAD:脚本 sha==官方常量、字节大小一致
- 按指令核无既有运行，再核执行器 Schema 中会改变命令形态的默认值（fail_fast 包装、isolation 互斥）
- 以原样命令＋后台方式启动一次；以具名审计回执事件（head/gate_sha/target/资格字段）与阶段日志收口，不做额外源码通读

## Stop conditions
- 权威面全部判据子句在目标 workdir 实测满足 → 直接进入单次启动，不再扩展读码
- 具名审计回执事件与本 run 匹配（head、gate_sha256、target 一致）→ 核验完成，转入报告
- 权威判据任一子句不满足 → 不启动，报告失败子句，交上游裁决

## Verification
- 引用行号区间覆盖权威副本中判据符号的实际行号（证明核的是裁决版本）
- 官方 SHA 常量（权威面内读取）== 目标 workdir HEAD:脚本 sha == 在盘文件哈希与字节大小
- 本 run 仅一条对应审计回执事件，其 head/gate_sha256/target 与判据一致，资格类字段（如 not_evaluated）如实转述不升格

## Counterexamples
- 服务回执显示 code_current=true 且 head==工作树 HEAD：工作树即运行版本，直接本地核验，无需 release 目录绕行
- 所引 file:line 属于文档/设计稿而非执行裁决代码：版本不影响答案，无需定位生产副本
- 任务对象本身就是工作树中未提交修改（如审查当前改动）：权威面就是工作树，套用本卡会核错对象
- 仓库无版本化 release 目录、无运行服务回执（单副本环境）：权威面缺省为工作树，本卡不可用
