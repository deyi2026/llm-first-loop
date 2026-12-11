---
method_id: watcher-hold-exit-blockage-not-verdict-no-loop-relaunch-d7d7065df15b
name: watcher-hold-exit-blockage-not-verdict-no-loop-relaunch
description: 只读有界观察任务以 hold 类退出码（按观察器自身合同＝非成功/失败终态）唤醒，回执 state=hold 且 reason 指向外部限流/访问受限。此时唤醒前已知的两件事——观察器的退出码映射与 authority 声明——已机械判定：这是『未取得结论』的真实阻塞，既不是 CI 失败/通过，也不构成任何准入凭证（hint-only）。正确动作：停止、不循环重启、保留回执原文、显式列出未取得的结论清单、给出运营侧解锁选项（认证只读源或窗口后单次重跑）。与闸门 DENIED 卡不同：无需 grep 闸源码提取比较操作数——合同在等待窗内已可读，关键判断点是『退出码→无结论』的映射而非可控性取证。
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:6aad9d83-5beb-41e2-873f-e148e7a1ef6b:4070:97862771272d962a2c26
evidence_refs: learning:learn:f10af59b2f3d
created_at: 2026-12-02T17:18:53.802051+08:00
updated_at: 2026-12-02T17:18:53.802051+08:00
---
## Trigger
经终态唤醒收束的只读有界观察 job，退出码按观察者公开合同属 hold/pending/timeout 类，回执结构化字段 state=hold、reason 指向外部限流或访问受限（如未认证 API quota）、authority 为仅唤醒提示且无下游授权。

## Discriminator
唤醒前已可得的两条事实：(a) 观察器自身退出码合同（exit0=全成功，exit1=终态非成功，exit3=pending/timeout/hold）与 authority=hint-only 声明；(b) 终态回执的 state=hold + reason=外部限流字段。二者共同把结果从『CI 有结论』缩成『未取得结论的真实阻塞』，并排除同窗口重试（未认证限流必然复现）。

## Short path
- 只启动一个 durable 观察实例（原 workdir、规定参数），按合同做有界 wait 直到 job_terminal 唤醒，不改参重发、不中途反复探测输出
- 等待窗内只做合同类预备读：观察器退出码语义与 authority 条款、下游要用的权威 policy 清单；repeat_guard 触发时先落账本一次再继续有界等待
- 唤醒时按合同映射退出码+回执字段：终态判定（exit0/1）→进入下游资格核验；hold（exit3）→未取得结论
- hold 且 reason 为外部限流→归类为运营侧真实阻塞：停止，不循环重启，不补写任何结论
- 报告：回执关键字段原文 + 明确『本轮未取得』清单 + 运营侧解锁选项与下一步被闸动作所需凭证要求

## Stop conditions
- 回执按合同映射为 hold/无结论→保留证据、如实报告阻塞后收口，不重启观察
- 回执映射为真实终态判定（exit0/1）→直接转入合同规定的下游资格核验后停止
- 回执本身已给出目标事实或授权（authority 非 hint-only）→取得即停

## Verification
- 报告逐字引用回执关键字段（exit、state、reason、authority、merge_authorized 类授权位）
- 显式列出本轮未取得的结论（如各 required check 均无实测判定），不冒充 CI 失败或通过
- trace 中同一观察实例无重复重启、未执行任何被闸下游动作

## Counterexamples
- exit=1 且回执为终态非成功：这是真实 CI 判定（有 check 失败），必须如实报失败，不得包装成访问阻塞
- reason 属调用方可控差分（参数错误、repo 名不合法）：按合同单次修正重发一次，而不是直接报阻塞收口
- authority 字段本身授予资格（非 wake-hint-only）且终态成功：应继续下游动作，而非停在『仅提示』
- 长任务仍 durable 可恢复且 reason 属瞬态基础设施超时：先从 durable 回执恢复原调用并续跑一次，而非直接宣告阻塞
