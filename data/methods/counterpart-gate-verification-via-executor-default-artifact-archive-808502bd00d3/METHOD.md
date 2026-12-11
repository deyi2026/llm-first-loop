---
method_id: counterpart-gate-verification-via-executor-default-artifact-archive-808502bd00d3
name: counterpart-gate-verification-via-executor-default-artifact-archive
description: 需要核验另一会话/终端的门禁执行（R9/CI/独审）而正式回执未达本会话消息通道时，若该门禁由已知共享脚本/工具执行、且已观测到其规范化落盘产物（同族 gate log 带结论行、默认归档路径如 *gate_last.log），就把未知量定位为『该门禁是否真实执行且通过』，直接读该归档最新结论行（✅/PASS+时间戳+HEAD/tree 绑定）作为执行证据；无落盘证据的项如实标 pending 等正式回执。禁止：换措辞反复轮询收件箱、代跑/重跑门禁、先做与未知量无关的投机性 write 面 housekeeping（如 remote add）再绕回核验。落盘证据只证明执行过且通过，不替代授权/准入类正式确认。
aliases: 跨会话回执没收到怎么核验门禁, 去脚本默认日志路径找通过结论, 收件箱查不到就翻落盘产物, 别干等回执直接看执行器证据, 共享工具归档里核验另一条线的门禁
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:60178c68-fce2-4139-ab20-8de4cd35fa3c:8104:5670b4291a719d467d85
evidence_refs: learning:learn:cb66411d9003
created_at: 2026-11-29T00:06:13.805105+08:00
updated_at: 2026-11-29T00:06:13.805105+08:00
---
## Trigger
另一会话/终端声称已启动或完成某门禁执行，需要真实执行证据核验，但回执未出现在本会话消息通道（收件箱 miss 或无对应条目）。

## Discriminator
该门禁的执行器身份已知且已被观测留下规范化落盘产物：同族 gate/R9 日志（含 ✅/PASS 结论行与 /tmp 归档命名约定）或共享脚本的默认归档文件——这些事实在收件箱 miss 后即已可用，本身就把『所有可能证据源』缩成一个定向读取的下一跳。

## Short path
- 明确未知量：该门禁是否真实执行且通过（而非『回执何时到达』）
- 从已知执行器线索（同一脚本名/同族日志命名约定）定位其默认归档/输出路径，一次读取最新 log 的结论行
- 核对结论行 ✅/PASS、mtime 落在宣称执行窗口、HEAD/tree 绑定与待核候选一致 → 记为该门禁真实执行证据
- 执行器无落盘证据的项（如另一终端承载的独审）→ 如实标 pending 等正式回执，不代跑不重跑
- 汇总各线证据与缺口，落账收口汇报

## Stop conditions
- 已从执行器默认归档取得带时间戳与候选绑定的结论行（该门禁核验完成，停止探测）
- 默认路径无本次执行产物 → 不扫盘考古；转为经任务指名的协调入口发一次有界回执请求

## Verification
- 结论行原文（如 ci_gate 全链路通过）与文件 mtime 和宣称执行窗口一致
- log 内 HEAD/tree/候选标识与待核对象一致，排除旧 log 冒充（单槽 last 归档可被后续执行覆盖）

## Counterexamples
- 执行器无已知落盘约定且无同族日志先例 → 直接向 counterpart 请求回执，不应猜路径扫盘
- 回执已随消息到达且绑定 SHA → 直接用回执，无需绕文件路径
- 落盘结论存在但该项是授权/准入裁决（合并授权、独审通过判定）→ on-disk 证据不替代正式回执，仍标 pending
- 归档为单槽 last 文件且 counterpart 可能随后又跑了新门禁 → 必须时间戳+候选绑定双核，否则不得采信
