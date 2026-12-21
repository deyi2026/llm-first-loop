---
method_id: read-named-record-terminal-state-from-authoritative-ledger-not-projectio-36e82381af88
name: read-named-record-terminal-state-from-authoritative-ledger-not-projection-views
description: 收口/终局核验中，要确认某个具名持久记录（lane、队列项）的当前簿记终态时，第一跳直读它的权威账本文件、按 id 取当前行；不要在发现型查询面（合并队列快照、reap 扫描、事件检索、投影分段续读）上求解该未知量。判别信号全部在回执里：渲染条数远小于总数（10/18）、快照投影只保留部分条目（约 35/248）、工具自述 dry-run 不写账本、探针未知（repo_root 未配置）——它们证明该面不持有单条记录的当前状态，“未见到目标 id”既不是否定也不是肯定证据。上游证据（合并回执 head_sha==main_sha_after、checkpoint 断言）与账本当前行交叉一致，未知量即关闭。账本不可达时降级为有界查询并声明缺口，不下否定性结论。
aliases: lane 合并完之后状态到底去哪确认, 队列状态工具里找不到那条 lane, 扫描回执只显示一半条目, 账本 jsonl 直接读那一行, 别拿队列视图当合并证据
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:30185322-292a-47a4-8486-fb2bb8f4cefe:675:87bbc1116526f55280b5
evidence_refs: learning:learn:dbba3982a763
created_at: 2026-12-19T17:27:46.208511+08:00
updated_at: 2026-12-19T17:27:46.208511+08:00
---
## Trigger
收口/终局核验类任务中，未知量是某个已具名持久记录（lane、队列项、登记条目）的当前簿记终态，而手头可得或习惯性入口是发现型查询面（合并队列快照、reap 扫描、事件检索、快照投影 hydration）。

## Discriminator
查询面回执当场自证不持有该事实：渲染数远小于总数（18 条候选只列 10）、快照投影只保留部分条目（声明 248 项仅约 35 项入投影）、工具自述 dry-run 不写账本、探针未知（repo_root 未配置 / main_head_unknown=true）；同时目标 id 已精确具名、合并完成已有上游证据（回执 merge_mode=ff-only 且 head_sha==main_sha_after）。这些当时可见的事实把候选来源缩到唯一：权威账本文件中该 id 的当前行。

## Short path
- 把未知量写成“该具名 id 的账本当前行是什么状态”——这是簿记事实问题，不是发现问题
- 识别权威持有者：该类记录的落盘审计账本（audit/ledger 文件），队列快照/reap/检索只是发现面；路径不确定时先做一次定向定位（search_files 或存储方案文档），不猜路径重试
- 按 id 定点读取账本当前行，行内 status/head_sha/version 即终态答案
- 与上游证据交叉（合并回执 head_sha==main_sha_after、checkpoint 断言），一致即关闭该未知量
- 其余收口项（结算清单、唤醒、checkpoint）同样各做一次定点查询，全部关闭后收口

## Stop conditions
- 目标 id 在权威账本的当前行已给出终态字段（status/head_sha/version），且与上游回执字段一致——该未知量关闭，不再追加任何确认调用
- 查询面回执出现截断/自述信号（渲染数<总数、投影只保留部分、dry-run 不写账本、探针 rc!=0）——立即停止在该面换措辞、换入口或分段续读，切向账本
- 账本不可达且无定位手段——如实向用户声明终态缺口，不把投影面的“未见”当作结论

## Verification
- 账本当前行字段与上游证据交叉一致（合并回执 head_sha==main_sha_after、goal checkpoint 断言）
- 确认所依据的读取是全量定点行（无 10/18、约35/248 类截断元数据）而非投影渲染
- 本轮对该未知量的调用可复述为“一次账本读取（+至多一次路径定位）”，无检索面换措辞循环

## Counterexamples
- 任务是盘点/清扫类（如对全部在途 lane 做超时回收）：扫描工具正是正确面，账本逐行不能替代扫描
- 需要的是历史时间线（何时入队、几轮审查）：事件流/记录检索才是对的来源，账本只有当前行
- 投影视图完整渲染了目标条目且无截断/探针异常信号：直接采信，不必绕行账本
- 账本文件不可读且一次定位失败：降级到投影面做有界查询并声明缺口，不要反复猜路径或下否定结论
