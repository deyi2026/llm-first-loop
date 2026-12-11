---
method_id: adjudicate-relayed-gate-credentials-by-identity-and-ownership-before-reu-1c8e40dc78e7
name: adjudicate-relayed-gate-credentials-by-identity-and-ownership-before-reuse
description: 接力/接管类交付声称候选已具备部分质量门资格（他方会话的准入PASS、旧树job回执、口头'已绿'）时，对每条声称凭证先做两条机械轴裁决再决定复用或重做：①工件身份轴——凭证绑定sha256/tree是否等于本会话rev-parse实测的当前冻结候选；②执行者所有权轴——该准入child是否归属当前会话（status回执直接给not_owned）。任一轴不符即降级为历史证据留档；双轴均匹配才复用，不因求稳重做有效资格。重做须在本会话正规重新准入并启动绑定实测新树的真实job，再把新凭证sha256与对方报告值逐位比对交叉验证；full_test准入≠合并独审资格，语义修改后两线并行，旧审查复用性由系统内建obligation判定回执给出。
aliases: 上一手说已经绿了能不能直接信, 其他会话跑过的检查对这棵树还算数吗, 接力交付先核身份还是先核归属, 重新准入还是接着用，判据是什么, 跨会话的质量凭证认不认
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:4d443578-66bf-4154-b0ef-0dd286411702:1495:3e5895811856c1c4e38b
evidence_refs: learning:learn:cff37a5183ca
created_at: 2026-12-09T18:55:32.954983+08:00
updated_at: 2026-12-09T18:55:32.954983+08:00
---
## Trigger
接力/接管消息声称当前候选已有部分门禁资格（他方PASS准入、旧树job、口头'双绿'），指令为'绑定相符才复用、不符则正规重做'，需逐条裁决哪些资格真实可用，既不能轻信叙事也不能盲目全重做。

## Discriminator
任务书当时已声明关键缺口（如jobs API无新树真实job、类型校验属语义修改），且每条凭证回执自带两条可机械读出的绑定：绑定candidate_sha256/tree（对照实测候选身份）与执行者所有权（status查询回执的not_owned判定）；job回执绑定其运行时树身份，换树即失效。

## Short path
- 先实测当前候选身份（rev-parse HEAD/^tree/porcelain）作为一切裁决的基准
- 逐条查询声称的凭证（admission status/job回执），读出其绑定sha与所有权判定，不靠转述
- 身份不符或非本会话所有→该凭证降级为历史证据留档，不作为资格
- 判定不可复用→本会话正规重新准入（绑定实测新树）并启动真实job，回传具名job_id/child_id
- 交叉验证：新准入回执sha256与对方报告值逐位一致，才确认双方冻结同一产物
- full_test准入≠合并独审资格：语义修改后并行启动独审线，旧审查可复用性交由系统内建obligation判定回执裁决，不凭标题猜

## Stop conditions
- 存在身份与所有权双轴均匹配的有效凭证，已按其复用接续，不重做
- 全部声称凭证裁决完毕，替代线（新准入+绑定新树的真实job+独审计划）均已具名启动并注册终态接续

## Verification
- 新凭证回执的candidate_sha256与对方报告值逐位一致（交叉验证同一冻结产物）
- job_id/child_id为本会话可查的具名回执，非他方转述
- 被否凭证已留档为历史证据（含其绑定旧树身份），未混入资格判定

## Counterexamples
- 门禁只读回执已明确报告当前精确候选有有效独立审查PASS（state=pass、trusted_reuse类reason_code、具名child）→走既定复用签发链，不重做、不重新准入
- 凭证绑定身份与本会话实测候选一致且为本会话所有→直接复用，重新准入是浪费
- 纯重启/无代码产物变更的受管发布→不触发这套资格裁决，只核绑定与启动配置
- 对方口头'已批准/已绿'但无任何可查回执绑定→既不是凭证也不是裁决输入，先取回执再裁决
