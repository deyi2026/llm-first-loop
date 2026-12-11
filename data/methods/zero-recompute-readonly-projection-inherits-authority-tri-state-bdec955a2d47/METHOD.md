---
method_id: zero-recompute-readonly-projection-inherits-authority-tri-state-bdec955a2d47
name: zero-recompute-readonly-projection-inherits-authority-tri-state
description: 任务要求以新建只读接口暴露某类解析事实（轮次预算/输出预算/来源/迁移），而权威解析逻辑与字段契约属另一 lane/组件、且已在你的基线内时：投影层零重算——每个字段直接调用权威 resolver；其来源/失败枚举按原样继承，『事实不可读』是独立状态 unknown，不得折叠成 null（已声明为空）或 0；未持久化的每请求事实如实标 not_observed。用 forbid-extra 契约模型在测试里校验真实响应，配负例（依赖缺失/显式值/非法回退/接续）与路由面断言（仅 GET、无凭据）。动手前先检查现有端点能否无契约变更复用；新文件先登记 lane 再创建。
aliases: 投影端点不要自己重算预算, unknown和null别混着报, 事实不可读不能报成空值, 只读门面继承上游语义, 跨lane预算契约对接投影, 负例测试钉三态契约
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:1ab6939c-2820-4ab4-85fa-118232e1787e:1805:9b95e9792989f1f5b92d
evidence_refs: learning:learn:5f3bea655dbf
created_at: 2026-12-05T18:49:03.961012+08:00
updated_at: 2026-12-05T18:49:03.961012+08:00
---
## Trigger
需要新建只读接口/视图向外暴露某组件的解析结果（预算、来源、状态类事实），而该解析的权威实现与字段契约定属另一条 lane/组件，且其代码与契约文档已存在于当前工作基线（combo/staged 清单可直接定位）。

## Discriminator
实现前基线内权威材料已明确枚举来源/失败状态字面量（如 SOURCE_UNKNOWN / SOURCE_INVALID_FALLBACK，注释写明『有界回退』而非『历史默认』）并声明『预算与来源是每请求事实、不写共享状态』——即取值词表（unknown≠已声明空 null≠已声明值）与零重算边界已在上游钉死；同时任务点名了权威属主与模块（『D 负责 runtime_params/output_budget』）。初版实现把不可读事实投影成 None，正是无视了这条已在手的契约事实，被 RED 负例抓出后返工。

## Short path
- 按任务点名的权威模块/字段在基线内做一次定向定位（staged 路径 grep：命中契约提交 JSON、resolver 模块、权威测试簇），不做全 docs 关键词扫。
- 读权威契约与 resolver 常量/签名，抄录来源枚举与『每请求事实不持久化』声明；同时检查现有端点能否无契约变更地复用同等事实。
- 实现为薄只读门面：字段=对权威 resolver 的直调（零重算）；依赖不可读→unknown，已声明为空→null，已声明事实→值；未持久化每请求事实→observed:false/not_observed。
- 用 forbid-extra 契约模型对真实响应 model_validate；写负例测试：依赖属性缺失/抛错→unknown（非 None/0）、显式值不被历史默认夹断、非法值有界回退、接续 run→接续来源；断言路由方法表仅 GET、payload 不含凭据。
- 新文件先 lane 登记（expected_version CAS）再创建；向下游发精确 SHA+契约摘要；定向测试绿即停，不做全量回归、不提前统一冻结。

## Stop conditions
- 权威契约已由基线内材料确认、含负例的定向测试全绿且抓到的缺陷已修复并钉住；他 lane 的确认回执未到只记『未验』，不阻塞本交付。
- 现有端点已能无契约变更暴露同等事实→复用并停止，不新增端点。
- 权威实现/契约不在当前基线内（仅在他 lane 未合入 worktree）→不套用本方法，转权威存在性分诊。

## Verification
- 负例：engine 属性缺失/抛错时，响应的 status/effective_round_budget/fixed_hard_stop 全为 'unknown'，绝非 null 或 0。
- forbid-extra 契约模型对实际端点响应 model_validate 通过。
- 路由方法表断言仅 {GET}；响应 JSON 扫描不含 api_key/base_url/secret。
- staged 清单与保全物哈希逐项复核未变（index 未动）。

## Counterexamples
- 本 lane 就是解析语义属主、任务要求改语义：直接改 resolver 本体，不做门面投影。
- 权威只存在于他 lane 未合入 worktree、不在本基线：先做权威存在性分诊，不对不可合入的权威实现编码。
- 现有端点已以相同契约暴露同等事实（指令明示能复用就复用）：复用旧端点；本集 /api/info 无 engine 访问、模型目录的 max_output_tokens 属声明层事实，才构成合法新增理由。
- 上游契约没有独立失败状态（仅成功/失败二元）：三态钉住属过度设计，普通错误映射即可。
