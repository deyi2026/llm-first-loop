---
method_id: gate-receipt-hash-mismatch-is-domain-question-verify-readonly-rehash-0032c3d73d21
name: gate-receipt-hash-mismatch-is-domain-question-verify-readonly-rehash
description: 准入闸受理回执的 candidate 哈希与任务给定的 tree/patch SHA 全都对不上时，第一未知量是『哈希域』而非『工件是否被审错』：回执自带绑定元数据（material_chars、target 绑定 command/worktree 而非 git 对象）已表明该值挂在送审冻结材料域上。用一次批量只读 git 核验闭环冻结面（HEAD=base？脏项恰为 declared paths？base→工作树 diff 重算 sha256 是否等于给定 patch SHA？），随后继续原定轮询；本地复算不出的值如实标『不可独立验证』，不虚构等价关系。全程零写入——资格绑定 candidate 哈希，任何改树都会作废在途审查。
aliases: 审查回执哈希跟给定的SHA对不上, 材料哈希和git哈希不是一个域, 冻结面patch哈希本地重算核验, 闸返回的candidate值不一致怎么判, 树SHA复算不出来标不可验证
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:9ac827f1-89a9-46ad-b045-12f04caa354b:17:6b9655527de2720949b1
evidence_refs: learning:learn:17d07781cb26
created_at: 2026-11-27T05:04:28.689227+08:00
updated_at: 2026-11-27T05:04:28.689227+08:00
---
## Trigger
准入/审查闸（review_admission 类）的受理回执返回 candidate 哈希，与任务给定的冻结面 SHA（tree SHA、patch SHA）逐字符均不相同，且回执无任何『内容不符/校验失败』类错误标记；任务要求保留冻结树并逐项核对。

## Discriminator
回执自身在第一跳就给出哈希的绑定面：material_chars（≈送审材料字符数）与 target（绑定 command+worktree，非 git 对象）——说明该哈希挂在『送审材料』域；tree/patch/material 是三个不同哈希域，mismatch 在域差异假设下自然消解。这条当时已可见的事实足以先排除『审错工件/内容漂移』两个高代价假设，不必先重跑审查或检查全部文件。

## Short path
- 读回执绑定元数据（material_chars、target、kind）形成材料域假设；不据此重跑闸、不改 worktree、不中断审查
- 在冻结 worktree 内一次批量只读核验解决三个未知量：rev-parse HEAD 是否=给定 base；status --porcelain 脏项是否恰等于 declared scope paths；对 base→工作树（暂存态）diff 管道 sha256sum 重算 patch 哈希
- 重算值与给定 patch SHA 逐字符一致 → 冻结面确认，回执哈希归类为材料域，按既定协议继续有界轮询
- 给定 tree SHA 非 HEAD/任何本地对象、无法复算 → 报告中如实标注『不可独立验证』，与另两个值分域呈现
- 终态后引用 child 结论仍按既有指纹绑定做法执行（正文 fingerprint 与 candidate 哈希前缀比对），本卡不覆盖该半段

## Stop conditions
- 重算 patch 哈希与给定值逐字符一致，冻结面核对闭环，域问题消解，回到原定审查轮询
- 重算不一致或 HEAD≠base：这不是域问题而是工作树相对冻结候选漂移——停止推进闸流程并如实上报，禁止用『域不同』解释漂移
- 只读核验通道不可用（无 worktree 访问/纯远端）：无法消解也无法证伪，直接上报三值不可互证，不下 corruption 结论

## Verification
- 本地重算 diff SHA256 与给定 patch SHA 逐字符相等
- porcelain 脏项清单与 declared scope paths 逐路径、逐数量对应（如 5M+1A=6）
- HEAD 与给定 base 一致，佐证候选为未提交暂存态、与审查材料同源
- 最终报告把 tree/patch/candidate 三个哈希按域分开，逐项标注本地可核验/不可独立验证

## Counterexamples
- 回执哈希与给定 tree 或 patch SHA 之一相同：无域问题，直接继续流程，不要为『验证域』做多余重算
- 本地重算 patch 哈希与给定值不一致：工作树已漂移，本卡禁止套用——应走漂移上报而非域归类
- 任务未给定任何冻结面 SHA、无从比对：无触发面，不适用
- 回执明确报校验失败/内容不符类错误：那是闸侧工件问题信号，不走域消解路径
