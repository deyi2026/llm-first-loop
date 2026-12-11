---
method_id: repoint-clone-origin-to-authoritative-remote-before-gated-push-d97a70a5cbad
name: repoint-clone-origin-to-authoritative-remote-before-gated-push
description: 从本地镜像 shared clone 出工作克隆、而交付目标（PR/CI）在 GitHub 时，clone 命令已把 origin 继承为本地路径。若不先改 URL 就提交闸审，PASS 资格会被一次注定失败的 push（打到本地主仓库、unpacker error）消耗，被迫重新受理约 20 分钟的第二轮审查。clone 后立即 git remote set-url origin 指向权威远端是零成本动作，必须在提交/受理之前完成。与『比较前钉死权威远端』的区别：这是动作路由问题（push 去哪），不是结论比较问题。
aliases: clone自本地镜像push被remote rejected, 审查PASS资格被错误方向的push消耗, 克隆完先把origin改成GitHub再提闸, push打到本地主仓库unpacker error白跑一轮审查, shared克隆远端指向不对被迫重跑第二轮审查
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:60178c68-fce2-4139-ab20-8de4cd35fa3c:7857:57e75b0c209b0374538d
evidence_refs: learning:learn:059a924946cf
created_at: 2026-11-28T23:06:28.715002+08:00
updated_at: 2026-11-28T23:06:28.715002+08:00
---
## Trigger
为最终要推送到权威远端（GitHub）的候选创建了本地 shared clone（来源是本地镜像路径），即将提交候选/发起闸审或 push

## Discriminator
clone 命令回执本身可见：git clone --shared /本地镜像路径 意味着 origin=该本地路径（git clone 总是继承源地址）；而任务交付面（PR、远端 CI、合并）只认 GitHub 远端。两处指向不一致且在首个高成本动作前未被纠正，即是可预见的失败点

## Short path
- clone 完成后第一步核对 origin 指向（clone 回执已含答案，或 git remote -v 一次，零额外成本）
- origin 指向本地镜像而交付目标为 GitHub → 立即 git remote set-url origin https://github.com/<org>/<repo>.git
- 再做 merge/候选提交并发起闸审，使受理回执的 anchor 绑定真实远端当前 head
- PASS 回执到手后 push 一次直达权威远端，由远端 CI 全量真跑作为交付证据

## Stop conditions
- origin 已指向权威远端，或本次任务明文不需要远端 push（纯本地实验/离线交付）
- push 回执 To 行为目标远端且 CI 已触发；不再重复 push 或重复受理

## Verification
- set-url 后 git remote -v 确认 URL；闸受理回执的 anchor（push_remote_commit）应与该远端当前 head 一致
- push 回执的 To 行必须是权威远端 URL；一旦出现本地路径即判定为路由错误：停手改 URL，不重试同型 push、不把失败记成成功

## Counterexamples
- clone 源本身即权威远端（直接 clone GitHub URL），或任务只做本地验证不 push——无需改 URL
- 交付制度刻意规定先推本地中转再同步（离线/审计场景明文规定）——保留原 origin，不套用本方法
- 对象已在远端存在，本次仅是 fetch/checkout 同步操作不涉及 push——改 URL 不产生收益
