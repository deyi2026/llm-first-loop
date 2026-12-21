---
method_id: publish-tip-before-restart-when-desired-head-behind-authoritative-tip-f874823e0241
name: publish-tip-before-restart-when-desired-head-behind-authoritative-tip
description: 收敛类动作（restart/redeploy）被裁定未生效、准备重发时，先拿部署回执给出的 desired_git_head 与权威 tip（已与 origin 同步的 main）做一次差集对比再定顺序：desired 落后 tip 时直接重启只会把服务锚定在旧 head，之后还得再走一轮发布+重启；正确顺序是先 publish(tip) 再 restart 一次到位。是否需要重建由差集按产物类分类的文件数决定（如 webui 文件数=0 → 产物绑定沿用，发布免重建）。分支吸纳是独立问题：纯 docs 分支不挡重启，落后过多须 rebase 后另走合并闸。
aliases: 重启会漏掉最新提交吗, 该先合并还是先让服务生效, 线上版本落后主干时的操作顺序, 重启前要不要先推主干, 带旧版本重启白跑一趟
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:676bf20e-173b-4c50-ba6d-c2ed05374531:2941:b8f672a2b93799c2539b
evidence_refs: learning:learn:cfdefbc95a7c
created_at: 2026-12-18T07:32:48.074310+08:00
updated_at: 2026-12-18T07:32:48.074310+08:00
---
## Trigger
权威部署回执显示某服务未收敛（live head ≠ desired_git_head，或既往重启 action 终态 failed），下一步在『直接重发重启』与『先发布/先吸纳分支』之间做排序裁决，且回执已逐字给出 desired_git_head 作为本次重启携带集上界。

## Discriminator
desired_git_head 相对权威 tip 的差集（提交列表＋按产物类分类的变更文件计数）。knowledge-at-time：部署回执当时已给出 desired_git_head；本地 main 与 origin/main 对比 0/0 后即为权威 tip；两条 git 对比当时已给出差集提交清单和『产物类文件数=0』。差集>0 ⇒ 直接重启收敛到旧 head；产物类计数=0 ⇒ 发布该 tip 不需重建绑定产物。

## Short path
- 读权威部署回执，取 desired_git_head、逐服务收敛字段与既往 action 终态；未知量：线上实际跑哪版、上次重启是否终态成功
- 核本地 main 与 origin/main ahead/behind=0，钉死权威 tip；未知量：『最新代码』以哪个 head 为准
- 一次 git 差集：tip 相对 desired_git_head 的提交与变更文件，按产物类计数；未知量：重启携带的是不是最新
- 分支吸纳独立裁决：查合并队列＋对具名分支做 ahead/behind；未知量：哪些分支真有未入主干内容
- 产出顺序建议：desired 落后 tip ⇒ publish(tip)→restart 一步到位，产物类 delta=0 注明免重建；纯 docs 分支不挡重启，单独走合并闸
- 呈报破坏面前置（如干净树要求）与回执，等一句授权再执行，不绕过

## Stop conditions
- desired_git_head == 权威 tip（差集为空）⇒ 直接重启 desired，本方法不适用
- 差集含绑定产物类文件（如 webui>0）⇒ 必须走完整构建+独立审查门，不在本捷径内重启
- tip 未同步或未验证（origin/main ≠ 本地 main）⇒ 先钉死权威远端/同步 tip，再谈操作顺序
- 用户明确要求立即最小重启解卡且接受后续再发布 ⇒ 先重启到 desired，顺序另议

## Verification
- publish 后核对 release 绑定的 git_head == tip
- restart 终态查询后核对 live head == tip（而非仅 == 旧 desired）
- 重启前核 git 树干净性；被未跟踪文件拒绝时如实上报回执，不绕过

## Counterexamples
- desired head 与权威 tip 一致：重启直接收敛到最新，先发布属多余动作
- 差集触及 webui 等绑定产物类：『零产物 delta 免重建』不成立，必须重建+过审后发布
- tip 本身未推送或未审查（本地 main 领先 origin/main）：『最新 tip』不可信，先同步远端再排序
- 有会话正被重启阻塞的紧急解卡场景：先重启到 desired 解卡、发布随后单独走，紧迫性压倒一步到位
