# 知识治理四分类核查留档（TASK-e45cd68b-007）— 2026-12-11

任务授权：Owner 2026-12-11 15:36 TASK007 正式要求（方法/经验失效核查与停用）；本轮执行窗口 19:42-20:1x。
核查基线：main ed12b252920a51484e5996b20a7080ac595f2bd1；工具回执逐条留档于本文所引 evidence ref。

## 一、四分类清单（本任务窗口实际核查，非全库盲扫）

### 1. 现行有效（4 条，全部有本轮/上轮真实回执）
| 条目 | 类型/状态 | 本轮证据 |
|---|---|---|
| EXPERIENCE-20261211-整树-pytest-裸调-tail-收尾 | lesson, active/verified/0d | 端级测试失败回执直出 `404 != 401` 真实差异（无 tail 掩盖），教训可复现 |
| skill: official-test-gate-and-longrun-discipline | skill，上轮已核验 | 上轮 settlement 抵扣回执 |
| method: gate-rerun-exitcode-logfile-discipline-4718d9fcc0ad | method, record_use=adapted(helped) | 上轮使用回执 |
| method: worktree-green-needs-interpreter-provenance-and-unpiped-exitcode-64fb6f006b90 | candidate，本轮实际适用并纠正行为 | 19:47 带管道 pytest（退出码取 tail）被其纠正 → 20:00 无管道直跑 161 passed 退出码 0 |

### 2. 旧版条件有效
- V13 尚未正式启用：旧签发/批次策略按 acceptance 第 5 条**条件保留**，不盲删；V13 启用时按替代链处置。

### 3. 已替代矛盾不可复现（需停用项）
- **0 条新增**。检索面无对应的"错误方法卡"：今日"整树裸 pytest + tail 掩盖"是**做法教训**，已沉淀为 lesson（上述第 1 条），非持久方法卡，故无 invalidate 对象。处置动作 = 无；依据 = search_records(kind=method, query="错误方法 无效 淘汰 证伪") 无此类卡，且 kind=lesson 精确命中现行教训卡。

### 4. 待核
- 0 条。

## 二、处置与替代证据
- settlement：settlement_pending 返回 0 待办（4 项均已在本窗口前段抵扣），无遗留未结算知识接触。
- 生命周期动作：refine_experience/method_manage 均未执行 invalidate/retire（无对象，不制造动作）。
- 学习通道：今日知识产出未重复生成同类条目（Owner 明确要求"不重复生成同类知识"）；search_records(kind=method/lesson, query="20261211 接续 折叠 收口") 未命中今日新增重复卡。

## 三、检索回归结果（留档）
| 测试 | query | 期望 | 实际 | 判定 |
|---|---|---|---|---|
| R1 现行合法流程正确召回 | "整树 pytest 后台 挂起 掩盖" kind=lesson | 命中现行教训卡 | 命中 experience:EXPERIENCE-20261211-整树-pytest-裸调-tail-收尾（active/verified）。注：知识卡存于 LFL memory 程序存储（search_records 工具召回），不在仓库 .md 文件——对仓库 grep 不命中属存储层事实，不构成引用失实 | PASS |
| R2 旧错误方法不再注入 | "错误方法 无效 淘汰 证伪" kind=method | 无错误方法卡 | 无命中 | PASS |
| R3 跨 run/重启有效性 | 新 run 开局按需检索（19:42 窗口） | 上轮知识可用 | 上轮 task_state/知识在恢复面可读，方法纪律本轮实际生效（无管道补跑） | PASS |

## 四、高风险主题逐项核查（签发/授权/审查/R9/合并/基线/沙盒/接续/部署）
| 主题 | 本窗口实际核查与证据 |
|---|---|
| 授权 | settle 路由级鉴权 wiring 实证：`app.include_router(router, dependencies=[Depends(require_api_key)])` 在 **src/llm_loop/web/__init__.py:398**（以 main=4563deda8970 的 commit tree 为准，`git show 4563deda8970:src/llm_loop/web/__init__.py | grep -n include_router` 复核：L138/L398/L401/L439/L485；402 审查同视图一致）；端级测试 401（无凭证）/Bearer 通过两分支（tests/unit/test_continuation_settle_endpoint.py）。注：主仓库工作树 checkout 于其他分支（cae3989472）且含 49 处未提交改动，对工作树 grep 会得到过时视图（如 L440）——行号引用一律以 `git show <main>:file` 为准 |
| 审查/R9 | R9 REVISE（subagent_c5d61159140d，P0=0 P1=3）→ 三条 P1 逐条核实（2 条补端级测试收口、1 条代码核实）→ 换 SHA a3267645e43e → 重审（subagent_9b13c2f1894d）；验证"代码变更→旧 verdict 失效→重审"纪律实际执行 |
| 合并 | 上轮教训"主仓库树不干净时 merge 移隔离 worktree 执行"实际沿用：本窗口 lane 合并全部在隔离 worktree |
| 接续 | settle 端点 CAS 源=continuation_items() 投影 handoff（202 absorbed=投影保真端到端证明）；幂等键 handoff_id；非终态 HOLD 409 零写入 |
| 部署 | Gen507(ed12b252920a) 四服务收敛：learning/wecom restart succeeded 回执；feishu deferred（requester_run_end）；web 已收敛 |
| 基线 | 72h 观察基线版本变更已记 checkpoint（GOAL-20261210-e45cd68b #13） |
| 签发 | 本窗口未触及新事实，维持既有规则（未核实不宣称） |
| 沙盒 | execute_command 沙箱降级提示（ps EPERM）持续有效；进程查询用 lsof 实践 1 次（web 端口 8903） |

## 五、未宣称事项
- 未宣称"全库清完"：本留档覆盖本任务窗口实际核查面；全库逐条核查超出本窗口授权与证据面。
- V13 未启用，旧策略条件保留（见上）。
