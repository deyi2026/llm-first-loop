---
method_id: merge-to-unified-deploy-readonly-preflight-coverage-gap-extraction-e47645887c6d
name: merge-to-unified-deploy-readonly-preflight-coverage-gap-extraction
description: 收到『合并已落定、只做只读预检+账本更新、不重启/不部署/不改码』的受管交接时，把交接清单的每个未知量各压成一跳定点读：指针链（本地main/远端main/共享root，rev-parse+ls-remote+对象头证后继与tree一致）、服务面（desired generation与各服务live head/pid/restart_required）、争抢面（活跃Run=0）、工件面（目标commit是否已有发行工件）。回执内嵌的覆盖声明（batch命令物理覆盖列表、uncovered为skipped_by_design记账行）与工件缺失必须提升为下一步编排约束；上游已核证据按来源转记不重查；唯一剩余的外部异步门（主线CI终态）显式挂起，不用其他阶段证据替代。
aliases: 统一部署前只读预检怎么做, 回执说重启了其实没重启, 合并落定后部署前核什么, 目标版本还没有发行工件, 交接禁令下的定点核查, 批量重启覆盖不到的服务
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:6aad9d83-5beb-41e2-873f-e148e7a1ef6b:4100:404c6270703887170158
evidence_refs: learning:learn:39285d3da16c
created_at: 2026-12-02T17:22:04.891028+08:00
updated_at: 2026-12-02T17:22:04.891028+08:00
---
## Trigger
交接明确规定只读预检+账本更新（不重启/不部署/不改码），需在上游动作（如远端合并）落定后、唯一统一部署前核实指针链、服务漂移、发行工件与并发争抢状态。

## Discriminator
当时回执已明示的三类事实：①批量restart命令的coverage说明——物理批次只覆盖列出的服务，uncovered服务是skipped_by_design整单记账行，物理收敛需单独restart；②工件清单显示目标commit尚无发行工件；③观察器非终态退出+禁令说明主线CI终态无本run回执。三者把『一次统一部署』从笼统计划缩成确定编排：先建工件、未被batch覆盖的服务单独收敛、CI终态是唯一等待门。

## Short path
- 指针链一跳核实：rev-parse本地main+ls-remote远端main+对象头（parents/tree），证『远端merge为本地main直接后继且tree未变』，同时确认共享root未动
- 服务面一跳status(all)：desired generation/deploy id、各服务pid/live head/restart_required，并逐字读回执内嵌的coverage说明
- 争抢面一跳coordination_status：确认in-flight children/jobs=0，无并行争抢重启/部署
- 工件面一跳ls：目标commit在发行目录中有无对应工件
- 账本两次定点写：checkpoint_goal+task_state，落盘实测值、禁令与受管顺序
- 汇报把coverage缺口与工件缺失列为『影响下一步编排的事实』而非建议，把CI终态列为唯一未决，然后停止

## Stop conditions
- 交接清单每个未知量都有本run回执且账本已写
- 唯一剩余未知量被外部异步过程门控（如CI终态）且禁令禁止重查/重启观察器→显式挂起，不再消耗调用
- 预检发现确定性失配（指针不连续、工件绑定不上）→只记账本并上报，不擅自修复

## Verification
- 汇报中每条事实可映射到本run的具体回执（『本run只读核验，非转述』）
- 零违禁调用：无重启/部署/被禁API重查，可用tool trace核对
- coverage缺口与工件缺失引自回执原文，不是推断或臆测

## Counterexamples
- 交接已授权立即部署→不要停在预检，按受管路径继续执行
- 回执coverage声明物理覆盖全部服务且无skipped_by_design行→不要发明『某服务需单独restart』
- 目标commit的发行工件已存在→『必须先建工件』这一编排约束不适用
- 主线CI终态回执已在手→不再列为未决等待项
- 回执无coverage/降级宣告时→不要臆造隐藏缺口，把预检扩成全量审计或反复换角度重查
