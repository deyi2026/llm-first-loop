---
method_id: operation-history-instances-name-the-convention-before-broad-sweep-a749adb6c111
name: operation-history-instances-name-the-convention-before-broad-sweep
description: 未知量是『本仓库对某交付操作（推送/合并/发布等）的既有流程约定』时，刚为状态核实取回的近期操作史（merge commit 标题、PR 列表、部署/策略回执）本身就是该约定的实例样本。先从实例读出机制假设（如 main 近期合并全部是经分支走 PR 的形态、策略回执标明存在受管门），再对被点名的机制做一次定向读取验证其合同（受管集成脚本的 docstring/HOLD 条件/必需检查清单），然后直接执行。只有史内无实例、实例含糊或与权威合同矛盾时，才启动 docs 检索、技能清单、远端分支枚举等多面发现。
aliases: 推送合并约定先看最近提交, 从 merge 记录学 PR 流程, 别全库翻文档 历史里有现成例子, 仓库流程惯例 历史采样优先, 约定考古前先看 git log
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:b5319fe8-3ce7-43bb-a8c5-fee0e6300d80:2805:fab64f6a2a7ef0c1f88b
evidence_refs: learning:learn:41dca14ac346
created_at: 2026-12-19T19:16:26.315299+08:00
updated_at: 2026-12-19T19:16:26.315299+08:00
---
## Trigger
需要确定仓库/系统对某交付操作的既有流程约定，且刚为其他目的（状态基线核实）取回的提交历史、PR 列表或部署/策略回执里已能看到该操作的完成实例。

## Discriminator
进入任何发现动作前，手头回执已含两件事实：(1) 策略回执标明受管门存在（remote_publish_full_r9=true、scope=local_integrate），说明交付走具名受管机制而非临时约定；(2) main 的近期 merge commit 全部是『Merge pull request #N from …/release/…』形态——交付约定（分支→PR→合并）已被实例演示。两者都出现在扫掠开始之前。

## Short path
- 状态基线照常取（本地 main、远端 main、lane/部署回执）——这本来就是为回答位置问题服务的
- 先扫一眼刚取回的历史与回执：目标操作有没有已完成实例？
- 有实例 → 从实例命名机制假设（近期合并全为 release 分支 PR 形态 → 交付=推送分支→开 PR→合并）
- 对被点名的机制做一次定向读取验证其合同（读受管集成脚本的 docstring/HOLD 条件/必需检查）
- 合同与实例一致 → 停止发现，按该机制执行；无实例或合同矛盾 → 才转 docs/技能/分支枚举

## Stop conditions
- 史内实例已解释机制，且一次定向读取确认其操作合同（脚本自述合并权限、HOLD 语义、必需检查）→ 停止发现开始执行
- 定向读取与史内实例矛盾 → 以权威合同为准更新假设，仍不做多面枚举
- 史内无该操作实例、也无具名受管脚本线索 → 本方法让位，转 broad discovery 或直接问用户

## Verification
- 机制假设能覆盖史内全部实例，而非只解释单条
- 定向读到的合同与假设一致，且可回指（脚本/docstring/必需检查清单）
- 后续每个流程动作都能指回一个具体实例（PR 号/commit/脚本名）或合同条款

## Counterexamples
- main 历史全是直接 push、从无 PR 合并实例：史内证据不足以命名机制，须读贡献文档/流程文档或问用户
- 已有权威文档明确给出流程且与历史实例冲突或更细：以文档为准，历史可能只是旧惯例
- 操作在本仓库无先例（新仓库或全新操作类型）：历史采样无意义
- 用户已在任务消息里明说流程处方：直接照做，不做历史采样（该情形由既有投递渠道方法覆盖）
