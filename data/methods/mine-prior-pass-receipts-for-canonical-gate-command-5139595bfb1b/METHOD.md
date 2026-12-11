---
method_id: mine-prior-pass-receipts-for-canonical-gate-command-5139595bfb1b
name: mine-prior-pass-receipts-for-canonical-gate-command
description: rebase/修复后需要重新通过准入闸复验（合并收口前置）时，“上一轮 suite 具体怎么跑的”是无关未知量——闸门往往只认单一规范命令，手拼等价命令注定被判形态不匹配，还要多付一轮读判定器源码的代价。规范命令形态通常已印在闸门自己的回执面里：队列视图中兄弟记录的 verify_ref、审计账本里的历史 PASS 串。先读回执提取规范命令名并单段提交；被拒时按自描述拒绝码逐维修复（复合命令→拆段、基线落后→fetch 后 rebase 远端默认分支而非本地 main 指针），不要靠改措辞重试。
aliases: rebase 后复验命令怎么写, 过审命令别自己拼, 历史 PASS 回执里有标准命令, 看别的 lane 是怎么过审的, 合并前置复验从哪进, 复验别考古昨晚怎么跑的
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:9370aa26-f1b0-426f-b1de-2e84977f4f83:835:5589fb57948a763c691b
evidence_refs: learning:learn:6c8d4e057bcc
created_at: 2026-11-29T09:38:07.455909+08:00
updated_at: 2026-11-29T09:38:07.455909+08:00
---
## Trigger
对当前产物要重新发起独立审查/准入（rebase 后复验、合并前置），需要提交一条会被闸门分类器认可的验证命令，而本轮尚无任何回执给出该命令形态，历史确切命令也无现成记录可查。

## Discriminator
提交前即可见的回执面已逐字展示闸门接受的形态：lane 队列视图里兄弟 lane 的 verify_ref 写着 'review_admission PASS(...) + ci_gate job-… exit0'——说明该闸只认单一规范命令（本集为 scripts/ci_gate.sh），任何手拼的 pytest 子集/管道复合命令都会被判 mismatch。

## Short path
- 先调闸门所属记录系统的只读视图（队列视图或对账本做一次定向 grep），求解唯一未知量：本 kind 被接受过的命令形态长什么样
- 从兄弟记录的 verify_ref/历史 PASS 串提取规范命令名，并在工作树确认该文件存在可执行（规范门禁通常比手拼子集是更强的复验，直接采用）
- 以规范命令、单段（无管道/命令替换）提交 review_admission(start)，冻结当前 HEAD
- 被拒时按自描述拒绝码逐维修复后以同一规范命令重提：compound→拆段；base_behind→git fetch && rebase <远端默认分支>（锚以闸门回执报的 first-push 锚为准，不是本地 main 指针）
- 以审查回执（REVISE/PASS）为权威事实推进：REVISE→逐条核修→重审；PASS→排队/人工确认；已分类的写通道 EPERM（回填/checkpoint 类写腿）直接改道用户终端，不再同通道重试

## Stop conditions
- review_admission 返回 accepted 且审查已启动——命令形态未知量关闭，后续只处理审查发现
- 拒绝码指向环境前提（基线落后、资格不跨会话）——修复前提后按同一规范命令重提即可，不再寻找形态
- 回执面找不到任何本 kind 的 PASS 形态线索——转入读判定器源码或向用户求证，停止考古历史命令行

## Verification
- 提交回执 diagnostics：canonical 布尔为 true 且 classified_kind=requested_kind
- 审查冻结的 base/head 与 git rev-parse 输出一致，冻结 diff 只含本次交付路径
- 若仍报形态不匹配，一次性读判定器源码中的规范命令正则做最终核对，不做换措辞重试

## Counterexamples
- 闸门接受任意等价命令：诊断里没有 canonical 布尔、历史 verify_ref 形态五花八门——此时手拼按需命令是正常路径
- 挖到的历史 PASS 属于不同 kind（如 probe/smoke vs full_test）——其命令形态不可迁移，必须先确认 kind 同名再套用
- 该 kind 从未有 PASS 记录（首次引入的验证类型）——无形态可挖，直接读闸门源码/文档定义规范命令
