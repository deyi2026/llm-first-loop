---
method_id: gated-op-contract-from-newest-same-gate-receipt-before-doc-keyword-sweep-06fc63748c4e
name: gated-op-contract-from-newest-same-gate-receipt-before-doc-keyword-sweeps
description: 规划受门禁/审计操作（push 受保护分支、publish、受管部署）的准入路径时，权威合同不在 prose 文档而在同门禁类的历史回执里：按文件名中的门禁类+日期索引 receipt store，读最新一条同门禁回执即一次取得完整合同（规则号、准入路径、required checks、审查门及其点名工具）。检索命中点名该回执类就是直连边；凭 id 猜文件名、对 docs 做流程关键词枚举都是绕远。合同（怎么进）与活状态（现在是什么，用 fetch/status 探针）两类未知量分开闭合后即停止取证，不再回搜文档。
aliases: 受保护分支推送流程在哪查, push 被门禁挡了怎么走, 部署前的门禁要求先看旧回执, 老回执就是操作手册, 门禁单据按日期挑最新一条
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:f4291526-b71f-4997-a075-c6fea884089a:1300:302b04cab0878b7a15ec
evidence_refs: learning:learn:b6aa665916cf
created_at: 2026-12-21T12:07:51.810619+08:00
updated_at: 2026-12-21T12:07:51.810619+08:00
---
## Trigger
任务要求执行受门禁/审计的变更操作，需先确定当前准入路径与前置要求；环境中存在按门禁类命名的回执 store（文件名含门禁类+日期），或 records 检索命中已点名此类回执作为裁决证据。

## Discriminator
取证当时已可见：同门禁类的历史回执存在且文件名可按日期排序，最新一条记录着最近一次真实通过该门的完整准入合同（含当时生效的规则号与 checks）；同期对流程关键词的 prose 文档搜索命中为空——回执才是这类问题的权威源，而文档关键词枚举是低命中率的宽搜索。

## Short path
- 由操作名定门禁类（push/merge/publish…），列出该前缀回执按日期取最新一条，不凭 id 拼凑猜测完整文件名
- 读最新同门禁回执，机械提取合同：规则号、准入路径、required checks 清单、审查门与其点名的工具
- 只加载合同点名的门禁工具 schema，不全量读工具
- 合同与活状态分开闭合：fetch/ls-remote 刷远端拓扑，status 读当前期望代，互不替代
- 按合同执行并逐项核对；合同事实+活状态齐备后停止取证，直接进入执行

## Stop conditions
- 准入合同已从最新同门禁回执读出、当前状态已由活探针闭合：停止证据获取，直接执行；继续搜文档=重开已闭合未知量
- store 内无同门禁回执（该门首次运行）：换源到设计文档/ADR/operator，不再对 docs 做关键词枚举

## Verification
- 实际走线与回执合同逐项一致：准入通道、required checks 全绿后才合并、审查用合同点名的工具与 kind
- 远端核验：ls-remote 确认分支 tip 已到候选提交；合并后本地 main 与远端一致（ahead/behind 0）

## Counterexamples
- 同门禁类没有任何历史回执（门禁/仓库首次启用）：store 索引为空，此时 prose 文档/ADR/operator 才是正确来源
- 有证据表明合同已变更：checks/规则类清单的更新晚于最新回执 → 回执视为过期，须对照活配置与远端实况核验，不得照抄
- 未知量是设计理由或架构而非准入流程：应读 ADR/设计文档，回执不含这类答案
- 问的是远端实时状态（保护开关、拓扑、当前代）：用 fetch/status 活探针；任何回执只是历史证据
