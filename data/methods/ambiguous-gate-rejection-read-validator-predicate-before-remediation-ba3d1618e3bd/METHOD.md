---
method_id: ambiguous-gate-rejection-read-validator-predicate-before-remediation-ba3d1618e3bd
name: ambiguous-gate-rejection-read-validator-predicate-before-remediation
description: 具名但欠具体的闸门拒绝码出现时，第一未知量不是'下一个补救动作'而是'精确接受谓词'。先用只读祖先/拓扑检查分辨两类过期：工件真落后 vs 账本字段过期——工件已含声称缺失的 base 时（merge 报已最新），只修字段、不动工件、不重跑测试。若同一拒绝码在合理修复后复现，或仓库内可达校验器源码（回执常已暴露路径），直接读源码抄出判据，再逐项核对环境：把不可满足项归属到具体持有者（如他会话在途工作不可动），改走通告+定时续走，而不是继续枚举补救。
aliases: 拒绝码没说哪个字段先去读校验逻辑, 同一拒绝两次别换姿势瞎试, 合并前先查谁真落后谁只是记录旧了, 账本记的基线过期不代表分支落后, git merge 说已最新就不用重跑测试
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:a9b5778e-4414-47cb-966f-b4616f7316fb:1177:978e0151cbd242ea8ebd
evidence_refs: learning:learn:16ea2edcbdf5
created_at: 2026-11-28T19:54:28.390711+08:00
updated_at: 2026-11-28T19:54:28.390711+08:00
---
## Trigger
闸门/准入类工具返回具名拒绝码（如 stale 类），但码不指明是哪个字段、哪个值不满足；或同一拒绝码在一次合理修复后原样复现，且校验器实现位于本仓库可达范围内。

## Discriminator
当时已可见的事实：拒绝码只有类别无字段级细节；恢复的会话状态已写明账本 base 字段记的是'主 checkout 本地 main'（说明账本字段与工件拓扑是两回事）；回执列出的改动清单里已暴露 admission/review_host 校验器源码路径。存在可读的权威判据面时，应提取谓词而非迭代补救。

## Short path
- 收到拒绝码先只读核拓扑：merge-base、branch --contains 等祖先检查，判定是工件真落后还是账本/字段过期
- 若工件已包含声称缺失的 base（merge 报 Already up to date），不对工件做补救、不重跑测试，只修正过期账本字段
- 同一拒绝码复现或码本身欠具体时，定位并读闸门校验器源码，抄出精确接受谓词（如'本地 main==origin/main==账本 base 三者全等'）
- 用谓词逐项核对当前环境，锁定唯一不可满足项及其持有者（他会话在途 staged 工作→不动，改投通告+定时自查续走）

## Stop conditions
- 校验器谓词已取得，且能同时解释历史上每一次同码拒绝；当前环境逐项核对完成、阻塞项归属明确
- 拒绝码自描述到字段级缺失/取值——直接机械差分补参重发，无需读源码
- 权威回执显示动作已接受（闸门放行）

## Verification
- 读出的谓词与此前每次同码拒绝的回执行为全部一致（能解释第一次为何拒、第二次修复后为何仍拒）
- 结论由机械证据支撑：祖先关系命令输出 + 校验器源码具体判据，而非推测

## Counterexamples
- 拒绝码本身指名缺失字段/取值（自描述合同差分）——按字段补值重发即可，读校验器是浪费
- 校验器为外部闭源服务、源码不可达——只能按文档契约或回执当 oracle，系统性变化重试
- 祖先检查证实工件确实落后（分支不含新 base）——此时对工件做 merge 补救才是对的
- 一次性、零共享状态、重试成本极低的探测——直接试一次当 oracle 合理，不必先读码
