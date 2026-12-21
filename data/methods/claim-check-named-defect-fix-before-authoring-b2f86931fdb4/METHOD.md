---
method_id: claim-check-named-defect-fix-before-authoring-b2f86931fdb4
name: claim-check-named-defect-fix-before-authoring
description: 多会话共享仓库中，指令要求为已点名的缺陷/符号实施修复并开 lane 时，先不要产出任何工作制品（任务、文档、代码）。用两次只读探针回答唯一未知量『这修复是否已被并发完成或认领』：(1) 权威分支当前代码里具名符号的实现形态；(2) 共享 lane 账本按目标文件/分支名模式过滤。宿主已部署产物中出现带修复语义命名的变体也是并发修复的早期信号。任一命中即从『实施』切换为『复核/跟随』：不开新 lane、不向他人 worktree 写文件，并撤销已建的重复产物（取消任务、删除重复文档、保持 porcelain 干净）。两探针皆阴性才开 lane 实施，并在登记写入边界再复查一次账本。
aliases: 先查是不是已经有人修过了, 修复任务撞车检查, 别重复开修复分支, 开修之前先看 main 现状, 别在别人 worktree 里落盘
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:5678b03f-10ec-4369-ba9c-3293d8263186:8895:0c6abc86b9282ab594d7
evidence_refs: learning:learn:32d2f6a57b19
created_at: 2026-12-21T08:31:42.469105+08:00
updated_at: 2026-12-21T08:31:42.469105+08:00
---
## Trigger
多会话共享仓库中，指令要求为已点名的具名缺陷（函数/符号/文件级）开 lane 实施修复，且环境存在共享认领账本与并发活跃会话（宿主非空闲、board 有 inflight）。

## Discriminator
『该修复是否已被并发完成或认领』可由两次只读探针机械回答：(a) 权威分支当前代码中具名符号的实现形态（git show main:<路径> 定点读，缺陷是否仍在）；(b) 共享 lane 账本按目标文件/分支名模式过滤（owner≠本会话的活跃或已合并条目）。宿主部署目录中出现带修复语义命名的已装变体，是并发修复已在进行的早期可观察信号。

## Short path
- 探针一回答『缺陷是否仍在权威分支』：定点读 main 上具名符号当前实现（git show main:<路径> + 定位行），一次调用即清空半个未知量
- 探针二回答『是否已被认领』：按目标文件/分支名模式过滤共享 lane 账本，而非全库 git status/rev-parse 枚举所有 worktree
- main 已含修复：代码级复核语义 → 落账收口 → 撤销本会话已建重复产物（取消任务、删重复文档）→ 停止
- 他人 lane 认领中：不开新 lane、不向对方 worktree 写任何文件，转只读跟随至其终态再核验
- 两探针皆阴性：才开 lane 实施；登记写入前对账本做最后一次复查

## Stop conditions
- 权威分支当前代码已含目标修复且逐行核验语义成立 → 转只读复核与落账，不再产出实施制品
- 账本命中 owner≠本会话、覆盖同一缺陷的 lane（活跃或已合并）→ 只读跟随，本会话让位
- 两探针均阴性且 lane 已登记 → 转入正常实施流程，不再重复探针

## Verification
- 以 main 当前代码内容（而非 commit 标题或文档叙述）核验修复语义逐项成立
- 跟随他人 lane 时核对其终态与 verify_ref/审查回执
- 撤销重复产物后确认共享 worktree git status --porcelain 干净、账本无本会话残留条目

## Counterexamples
- 缺陷在权威分支可复现、账本按模式过滤无命中 → 正常开 lane 实施，此方法不构成延迟实施的借口
- 修复目标是本会话独享的新文件/一次性产物，与他人无文件面或语义重叠 → 认领探针无意义，直接实施
- Owner 明确要求覆盖/重做既有实现 → 『已存在』不构成让位或停止理由
- 单写者环境（无并发会话、无共享账本）→ 只需核当前代码态，无需账本探针
