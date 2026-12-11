---
method_id: content-fingerprint-matrix-first-in-multi-ref-reception-adjudication-764c9c973675
name: content-fingerprint-matrix-first-in-multi-ref-reception-adjudication
description: 多分支/lane 对同一文件『是否已被对方候选精确接收/收编』的裁决：把内容身份当作第一个未知量，先用确定性内容指纹（git blob/hash-object，且必须把未提交的工作树副本作为第四版本纳入矩阵）做机械等值判定，再决定是否读 diff 正文。字节相同即机械成立『精确接收』——该文件零剩余增量、无需保全；已提交版本指纹互异时，唯一可能的接收证据就在尚未指纹化的工作树副本上。只有指纹不等、且任务要求的版本对才读 diff，其 diff 即剩余增量。方向（谁吸收谁）是身份回答不了的独立问题，用 mtime vs 对方引入该 blob 的提交时间判定，且不影响保全决策。
aliases: 同一文件两个分支谁收编了谁, 未提交修改和对方提交一模一样还要保全吗, 先比内容哈希还是先看diff, 多lane同路径冲突怎么裁决, 工作树脏文件是独有增量还是已被接收
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:df5fc59a-8e70-4a5d-b161-72c252c3bc7f:4724:24607168fdadad0bbc1a
evidence_refs: learning:learn:86fcb6cb8231
created_at: 2026-12-07T01:21:08.672939+08:00
updated_at: 2026-12-07T01:21:08.672939+08:00
---
## Trigger
任务要求裁决同一文件在多个并发版本（main/他方候选/本 lane head/未提交工作树）之间的接收、收编或重复关系，且各版本引用与路径已被点名；或 porcelain 显示共享文件有未提交修改且存在他方版本，需要判定它是独有未保存增量还是已与对方一致。

## Discriminator
当时已在手：三个已提交版本的 blob 互不相同、对方候选未入 main ⇒ 『精确接收』若为真只能由尚未指纹化的工作树副本证明；而 porcelain 的 M 标记无法区分『独有未保存增量』与『已字节等于对方』——一次 hash-object 即可在读任何 diff 正文之前机械裁决。

## Short path
- 一条无哨兵触发形态的命令完成指纹矩阵：对 main/对方候选/本 lane head/工作树副本四处文件做 hash-object，并用 --is-ancestor/merge-base 定位引用关系；未知量=内容身份关系
- 若工作树指纹==对方 blob：『精确接收』机械成立，该文件零剩余增量、无需保全；剩余问题转为时间方向（本方 mtime vs 对方首次提交该 blob 的时间），仅供报告不 gating 动作
- 只对指纹不相等、且任务明确要求的版本对读 diff 正文（如 main→head、main→候选、head→候选 residual），产出精确差异报告
- 把同样的指纹比对扩展到本 lane 全部自有路径 vs 对方树，分类 identical/absent/diverged，仅保全 absent/diverged（仓外副本+清单+逐份校验）
- 经正式回传通道交付指纹结论+diff 锚点+保全位置后停止，不做任何未授权账本写

## Stop conditions
- 指纹矩阵全部完成、不相等版本对的 diff 正文已枚举，接收状态与剩余义务分类（相同/缺失/分歧）均可由哈希与 diff 回执支撑
- absent/diverged 项已完成仓外保全并逐份哈希校验，正式回传成功

## Verification
- 任何『已精确接收/字节相同』结论必须引用双侧哈希相等回执（blob id/sha256），不得以叙述或 mtime 单独支撑
- 不相等对的语义描述必须引用 diff 正文；等价性只在 diff 正文层级声明，更深层语义等价显式标为未验
- 保全清单逐份 verify（哈希+bytes）通过后再写入报告

## Counterexamples
- 任务要的是语义等价而非字节一致（如『对方是否用不同实现覆盖了我方某段增量』）——指纹无法回答，必须读双侧实现，且只能标未验
- 指纹不相等但 diff 显示纯重构（import 形态/常量名等价替换）——不得据此报『未接收/有独有分歧』，必须读 diff 正文再定性；不等≠分歧
- 内容不可内容寻址（无 git、外部系统且无法双侧取哈希）——指纹矩阵无法建立，退回 diff 裁决
- 极小文件或模板化样板字节相同可能是巧合，下『已接收』结论前需抽样语义确认
