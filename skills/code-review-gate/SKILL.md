---
name: code-review-gate
description: 代码审查闸（RULE-AI-28 第 1 条）——风险分级审查清单与回执格式（官方 R9 检查可并行）
---
# 代码审查闸（风险分级）

触发：冻结交付候选或实际受保护动作，按 RULE-AI-28 风险分级执行；普通开发、定向回归及中间 Task done 不自动触发本闸。官方 R9 检查可与审查并行。

## 前置义务与资格
除已批准的官方 R9 检查并行入口外，当前受保护动作的审查仍是强制前置义务。父 agent 主动安排对应独立审查子代理，取得覆盖当前产物的有效 PASS 回执后方可执行目标动作；缺失、未完成、未通过或失效时暂缓该动作，继续其他可推进工作。核实真实子会话终态、审查类型、产物指纹及实际覆盖；completed、工具文本中的 PASS 或父 agent 自查均不构成资格。改动后走窄复审并保留覆盖关系。泛化的“继续 / 按建议执行 / 授权发布”不构成免审；用户明确豁免须留痕。程序观测提示不等于有效回执。

**实现入口（唯一）**：`review_admission(action=start, kind=full_test, workdir=…, command=…)` 由 Host 冻结当前产物并启动不可被父会话 steer 的独立 reviewer；`review_admission(action=status, child_id=…)` 核验真实 terminal completed、P0/P1=0 与产物 SHA 一致后签发进程内一次性资格，再以同一目标重试被拦动作。自建 `spawn_subagent` 拿不到 `review_isolated`（该标记仅 Host 内部 start 可设），其 completed 或工具文本中的 PASS 不构成资格；资格 child 禁用 `agent_followup`（续话即失去独立 stance），要新结论须重开 `start`，修订后的窄复审同路径。

**资格存活期（PASS→目标动作零写窗口）**：PASS 回执绑定冻结的产物指纹，资格是易逝品。从取得 PASS 到执行目标动作（push / 全量测试 / 发布）之间**不做任何 tracked 写动作**——新提交、文件修改、方法卡入库、格式化都会使指纹漂移导致资格失效，失效后须重审。正确顺序：冻结交付树；官方 R9 与独审可并行，其他需资格的目标动作在 PASS 后按原冻结身份执行。后续开发放在另一隔离树，不等待或修改正在验证的候选。实证：2026-11-06 深夜两次资格失效均因 PASS 后继续提交中间产物；并行会话经验卡（lane-5af8407a push 闸三坑）同结论。

## 审查者纪律
- 未参与产出的专门独立子代理执行，不复用执行上下文；应能读取完整候选、关联上下文与证据，按需运行定向检查，不由审查者提前跑待准入的全量测试；工具面为必要只读感知 + 指定回执写入。
- 启动前按需检索相关 method/experience（如 patch-apply-verify-by-content-diff、release-pr-green-is-not-closure），历史坑优先复用；检索 limit ≤5。

## 审查清单（按序执行，逐项留痕）
1. **正确性**：逐文件读 diff 全文（不凭描述）；修改是否实现声明意图；逻辑分支覆盖。
2. **边界条件**：空输入/None/异常路径/并发与重入；错误处理是否吞错。
3. **安全面**：密钥/凭据硬编码；命令注入；路径逃逸；不受信输入直达执行面。
4. **回归面**：受影响模块的既有测试是否仍覆盖；`test_ai_rules_sync.py` 等 SoT/契约锚点是否被破坏；schema/接口变更是否同步了调用方。
5. **一致性**：与 docs/ai_rules.md、docs/governance/card-lifecycle.md 既有约定冲突；命名/结构与同目录现状一致。
6. **护栏实测（门槛类变更专项）**：护栏/门槛类变更（新增/修改拦截判据、阻断清单、正则、阈值）——核验应拦输入实测证据存在且对应真实入口（RULE-AI-35）；未实测的完成声明只可停在"代码已提交"，不得升级为"护栏已生效"。

## 发现分级与 verdict
- **P0**：错误行为/数据损坏/安全洞/契约破坏——必须修，否则 BLOCK。
- **P1**：明确缺陷或遗漏，影响正确性或可维护性——必改，修后窄复审。
- **P2**：改进建议（命名、结构、冗余）——记录，采纳与否由执行方答复时说明。
- verdict 三态：PASS / REVISE / BLOCK。REVISE 后窄复审只复核修订点 + 新增扫描，不全量重审。

## 2026-12-02 批次交付修订
连续完成批准的必要开发后再冻结批次；已运行审查/测试保留真实证据，后续只按可信覆盖链补审/补验。不要为每个修复重复启动全套流程。`merge_review_start(action=plan)` 是本地冻结候选的只读风险/测试范围建议，不签发资格。现有合并 Reviewer、人工批准、正式发布及未知风险门禁不变。

## 2026-11-27 修订
官方独立 R9 检查经 Host 核实入口后可与审查并行；不产生独审 PASS 或发布资格。其他入口和高风险合并仍保留旧门禁。低中风险非阻断交付须待可信风险分级接线验收后启用；已知 P0/P1 一律修复。

## 回执（落盘 docs/governance/receipts/，无回执不得声称已审查）
```json
{"gate": "code", "reviewer": "<subagent_id>", "verdict": "PASS|REVISE|BLOCK",
 "scope_files": [...], "findings": [{"id": "P1-1", "severity": "P1", "file": "...", "issue": "...", "fix_hint": "..."}],
 "applied": [...], "rejected": [{"id": "...", "reason": "..."}],
 "artifact_sha256": "...", "narrow_recheck": null | {"reviewer": "...", "verdict": "..."}}
```

## 沉淀循环
审查结束把新坑按载体归位：单次坑 save_experience；可复用流程 method_manage；清单缺陷改回本 skill；反复出现的系统性问题按 card-lifecycle 升格规则候选。
