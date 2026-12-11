---
method_id: runtime-contract-authority-not-dirty-checkout-source-c05ed1d5f55f
name: runtime-contract-authority-not-dirty-checkout-source
description: 当未知量是"某个由宿主运行时实际执行的工具/闸如何行为"（参数语义、scope 规则、canonical 命令）时，证据源有明确层级：运行时真实下发的 schema/真实调用回执 > 分支引用钉定的 blob（git show refs/heads/main:<path>，记录其 SHA）> 任意检出的工作区文件；detached/脏检出的磁盘文件对"运行版本"零证明力。先一次判检出状态（rev-parse+porcelain 或采信已有核实），再定点读 blob 与运行时下发的定义交叉绑定，随即发起真实调用并以实际回执闭环；已核实的 SHA/路径不再重复核对。
aliases: 脏检出代码不能当运行版本, detached 工作区的源码不作数, 别分析旧主检出的文件, 查闸行为先取运行时下发的定义, 以main分支引用的blob为准, 真实回执说了才算数
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:edb5895a-15dd-4903-bba6-4b9850b0ccd5:6545:0a5dda455262a4d071f9
evidence_refs: learning:learn:d763f99756ed
created_at: 2026-12-06T19:15:20.808070+08:00
updated_at: 2026-12-06T19:15:20.808070+08:00
---
## Trigger
需要确认由宿主/运行时实际执行的工具或准入闸的参数语义或行为契约，而手边恰有一个包含其源码的本地检出，诱使直接读该检出的文件来推导行为。

## Discriminator
该检出 detached/脏（或未经证明 clean+attached 且即运行部署版本）——其磁盘文件不能代表运行版本；而该工具由运行时服务：真实 get_tool_schema 可直接下发权威契约，refs/heads/main 等分支引用钉定权威源码 blob。两者都当时可得，足以把"读哪份源码"从任意检出缩成两个权威物。

## Short path
- 先定性未知量：要的是"运行时如何行为"，不是"某检出里的文件写了什么"
- 一次判检出状态：rev-parse --abbrev-ref HEAD + status --porcelain（或采信已有核实结论）；detached/脏 ⇒ 该检出文件出局
- 真实 get_tool_schema 取运行时契约；git show refs/heads/main:<path> 定点取唯一权威 blob 并记录其 SHA
- 从 blob 的目标段落提取判别语义（如 scope 合法组合、joint 限定条件），与 served 契约交叉绑定 canonical 命令
- 立即发起真实调用，以实际回执字段（accepted、child_id、candidate_sha256、scope.effective）为准闭环；停止源码发现，不重复核对已核实事实

## Stop conditions
- 真实回执已回显 accepted 且身份/范围字段与推导一致——发现阶段结束，进入等待/执行
- 运行时下发的定义或 ref-pinned blob 已完整回答当前未知量——不再读任何检出文件
- 未知量实为"某显式给定 SHA 的历史提交内容"——直接读该 blob 后停止，与运行版本无关

## Verification
- 所引行为段落确在 git show <ref>:<path> 的 blob 内，并记录了该 blob 的 SHA
- 最终结论与运行时真实回执字段一致（accepted、scope.effective/reason、candidate_sha256）
- 本轮未对先前已核实的 SHA/路径做重复核对

## Counterexamples
- 该检出本身就是被闸命令的工作目录且实测 clean+attached（如候选 worktree porcelain=0 行）——其文件即候选内容，直接读
- 被闸脚本由当前树内直接执行（如 bash scripts/ci_gate.sh 在候选树运行）——该树文件就是运行版本
- 目标是历史提交内容且已显式给定其 commit SHA——直接读该 blob，检出状态无关
