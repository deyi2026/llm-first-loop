---
method_id: verbatim-replay-reviewed-command-on-target-mismatch-0f2bf3d48109
name: verbatim-replay-reviewed-command-on-target-mismatch
description: 受管/受保护动作的审查资格绑定『提交时字面 command+workdir』的哈希，不绑定语义。复用资格的调用被 target_mismatch 拒（回执给出资格哈希≠当前解析哈希、并注明 command/workdir 与审查时不一致）或被 compound_protected_shell_requires_split_commands 拒（命令被拆成多段）时，不要改写命令形式（refspec↔分支名、加 2>&1 / ; echo 等装饰），也不要先拿关键词猜档案/证据库。唯一未知量是『审查时提交的那串字符』：一次 event_stream(scope=current_session) 即可取回 review_admission start 的原始 command 字面值，同 workdir、逐字符同串、单段重发即放行。
aliases: target_mismatch 怎么恢复, push 被拒后按审查原命令重试, 命令带 2>&1 被拆成多段, 从事件流找回原始 push 命令, 复用审查资格但命令串不一致, refspec 形式推不过门禁
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:63ac6c28-533d-4f7a-98f3-0b4e311f6fee:104:302b2e0218792b4bc9ef
evidence_refs: learning:learn:d34884d8195c
created_at: 2026-11-30T09:40:06.376539+08:00
updated_at: 2026-11-30T09:40:06.376539+08:00
---
## Trigger
复用既有独立审查资格执行受管动作（如 git push）时，回执报 target_mismatch（command/workdir 与审查时不一致）或 compound_protected_shell_requires_split_commands（命令含多段/重定向装饰）。

## Discriminator
阻断回执自身已证资格存在且覆盖本动作：显式给出已授权 target 哈希与当前解析哈希并写明『command/workdir 与审查时不一致』；同会话 event/action trace 中存在 review_admission start 的原始 command 字面串。二者在拒继行就已可得，指向『取回字面串重放』而非『推导语义等价命令』。

## Short path
- 读 target_mismatch 回执：确认资格在，把未知量收窄为『审查时的字面 command+workdir』
- 一次 event_stream（scope=current_session，query 带 git_push/review_admission）读出 start 调用的 command 字面值
- 与拟发命令逐字符比对：同 workdir、同串、单段——无分号/管道/2>&1/echo 尾巴、不改 refspec 形式
- 原样重发一次；成功后做既定事后核验（如远端 ref SHA 与冻结候选一致）即停

## Stop conditions
- 命令以审查时字面形式被受理且事后核验通过
- event_trace 中找不到该 start 调用或字面串不可恢复——停止变体尝试，改走回执建议（按当前目标重新审查或查资格状态）
- 回执表明问题不是字面不一致而是资格不存在/已消费/目标实质变化——本方法不适用

## Verification
- 发送前把整条命令（含参数顺序）与 trace 中 start.command 做逐字符 diff
- 断言命令为单段：无 ;、&&、管道与重定向装饰
- 成功回执后核验外部事实（远端 SHA / 资源状态）与任务冻结值一致

## Counterexamples
- 资格确实缺失或已消费（回执只说『不存在覆盖当前产物的有效独立审查资格』、无双哈希 target_mismatch）→ 应新起审查而非重放旧串
- 任务目标本身已变（候选 SHA、目标 ref 或 workdir 需要不同）→ 字面重放必然再次 mismatch，须按当前目标重新审查
- 命令内容确需修改（修参数、换分支）→ 修改后就是新 target，必须重新走审查，本方法不提供放行
