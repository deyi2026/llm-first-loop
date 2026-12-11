---
method_id: answer-governed-object-questions-at-registry-surface-not-repo-sweep-7dc14778b771
name: answer-governed-object-questions-at-registry-surface-not-repo-sweep
description: 多会话受管仓库中，「这个候选是否已有 Goal/Lane/审查凭证」属于 registry 作用域问题：答案只存在于权威登记面（目标协调视图、共享 lane 账本、凭证 history 工具），不在仓库文件内容里。清单回执被截断时，去该登记面的后备账本文件做一次精确串探针，而不是对整树做内容扫描；一次全树内容搜索已返回空（或已超时）后，不得对同一语料重跑同型扫描。全树内容搜索只留给内容作用域未知量，且至多一次。登记/启动类写操作只在探针干净后发生。
aliases: 队列回执被截断了去哪查, 查 lane 占用别全库 grep, 登记前查重的权威数据源是哪个, 全库搜索超时换定向探针, 审查凭证去哪个面查重
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:71f9cd02-d7fd-4b43-bcdb-2973cce75204:0:38f8fdee85da31f2f863
evidence_refs: learning:learn:0ce229abb7e6
created_at: 2026-12-01T12:46:55.678185+08:00
updated_at: 2026-12-01T12:46:55.678185+08:00
---
## Trigger
交接/登记任务要求裁决受管对象（goal、lane、审查凭证）对某具名候选（branch/SHA）的存在性或占用；原生清单回执被截断（条目数大于摘录），或一次全树精确串内容搜索刚返回空/超时。

## Discriminator
摩擦点上已可见的事实：(a) 每个治理问题都有结构化原生回执——goal 视图逐条列 goal、lane 队列逐条含 lane_id/branch/head_sha、凭证 history 显式返回 found 字段；(b) lane 队列回执自称『队列 140 项』，即清单型登记数据，答案在登记面而非任意文件内容；(c) 同型全树内容搜索刚返回空一次，且在此大树上已被证明会 60s 超时。三者共同把候选动作空间从『再扫一次仓库』缩成『对登记面做精确串探针』。

## Short path
- 开局把每个未知量分类为 registry 作用域或内容作用域；registry 探针（goal 视图 / lane 队列 / 凭证 history）与只读 git 身份核验并行发出。
- 清单回执被截断时不扫仓库：定位该登记面的后备账本文件（路径以治理方法卡点名为准），对 branch/SHA 精确串做一次定向 grep。
- 探针按 fail-closed 解读：精确串 0 命中=干净可登记；命中在途记录且 owner≠本会话=占用，零写入并上报接续 ID。
- 仅当该未知量不存在任何登记面可用时，才允许一次全树内容搜索；返回空后禁止重跑同型扫描，转而复核未知量分类。

## Stop conditions
- 权威登记探针给出结构化终局答案（0 命中，或已存在记录及其 owner/凭证字段）。
- 凭证 history 回执显式 found=false/true——对『是否需要新启审查』即为终局，不再从文件内容旁证。
- 占用成立即停止一切写操作（create_goal/lane_open/审查启动），仅上报占用事实与可接续 ID。

## Verification
- 登记报告以账本精确串探针回执（命中数）加 git 身份核验作为『无既有 Goal/Lane』的依据，而非一次空内容搜索。
- 审查恰好启动一次：child_id、reviewer、冻结哈希逐字引自受理回执；后续 run 仅以 status 查询接续，绝不重启动。

## Counterexamples
- 未知量是内容作用域（某功能在哪个文件实现、某模块包含什么）：登记面探针无关，直接走源码/内容检索。
- 该对象类没有任何账本或原生查询面，且树足够小：内容搜索本来就是正确且唯一的探针，单次执行即可。
- 清单回执并未截断、且明确显示目标分支不存在：无需再去后备账本 grep，直接按回执行动。
- 原生清单工具本身支持过滤/分页参数：优先用工具侧精确过滤取全量，而不是绕过工具去 grep 后备文件。
