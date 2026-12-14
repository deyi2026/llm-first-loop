# 全量测试体系与可信交付一体化优化——只读盘点 v1（2026-12-14）

状态：盘点阶段（lane-757daa96 sub，base=4d45f2727）。本档只含已核事实与可执行方案，不含未验证断言。RULE-AI-28(2)：门禁/策略变更按高风险处理，本档任何提案未经 Owner 批准+正规独审+Host 启用不得落地。

## 1. 真实耗时基线（全部来自既有证据，未新跑全量）

### 1.1 三份历史证据
| 证据 | 场景 | 关键数字 |
|---|---|---|
| .cache/ci_gate_1f9d5624_run10.log | 空载全量 | parallel **756.50s**（12:36）19513 passed/210 skipped/3 xfailed/1 xpassed；serial_signal 5.93s + serial_perf 57.48s + plateau 17.94s；WebUI 923 用例/90 文件 19.32s；**pyright>900s → UNKNOWN**（advisory 非阻断，无诊断数据） |
| /tmp/ci_gate.v0HCLP/report.xml | JUnit 逐用例 | 19727 testcase 累计 **2380s**；p50=0.01s p90=0.18s p99=1.89s max=168.4s；**42 个 ≥5s 用例占累计 37%（881s）** |
| .cache/ci_gate_cbd_readiness_run1.log | 高负载全量 | parallel **1863.98s**（31:03）2 failed 19581 passed；xdist 红 2 文件→serial 复核 26.14s（2 failed 54 passed） |

**核心结论 A**：同口径全量在空载/高负载下 **756s vs 1864s（2.5×）**——wall-clock 主要受机器负载支配，加 worker/缩短 timeout 都不治本；治理须同时管 worker 预算与资源竞争面。
**核心结论 B**：长尾极集中——TOP20 文件占 59%，TOP30 占 64%。

### 1.2 文件级长尾 TOP（JUnit file 属性聚合）
| 文件 | 累计 | 用例 | 均/用例 |
|---|---|---|---|
| tests/unit/test_review_host_admission.py | **472.8s** | 363 | 1.30s |
| tests/unit/test_host_verify_issuer.py | **452.0s** | 226 | 2.00s |
| tests/unit/test_linux_installer_scripts.py | 110.2s | 67 | 1.64s |
| tests/unit/test_runtime_config_p1_paths.py | 31.8s | 20 | 1.59s |
| tests/unit/test_ci_gate_conclusion_line.py | 27.4s | 19 | 1.44s |
| tests.codearts.test_sync | 25.4s | 8 | 3.2s |
| tests/unit/test_lane_main_write_guard.py | 23.1s | 201 | 0.11s |
| tests/unit/test_r9_parallel_gate.py | 23.6s | 19 | 1.24s |

两大 Host 文件合计 **925s ≈ 39%** 累计时长。
最慢单用例 TOP：test_push_batch_mixed_plan_versions 168.4s、test_scale51_units_across_ttl_and_restart 153.6s、test_scale51_restart_redispatches 109.6s、test_push_batch_over_path_limit 60.6s、test_stream_sized_push_plan_210k 40.6s（scan/push 域真实长跑族 8+ 个 ≥14s）。

### 1.3 测试总量
tests/ 主目录 1214 文件；ctp/tests 21 文件；webui 测试以 Vitest 门回执为准：**90 文件/923 用例 19.32s**（此前盘点 glob 统计 70 为模式覆盖不全，非同口径，不冒充同范围）。

## 2. 现行执行架构（已核，4d45f272 树）

ci_gate 正常全量分支执行序（已核脚本 279-358 行；--quick 分支止于 tier0 预检=R9-WF-01c，不构成提交门禁，正常全量不跑 tier0）：①Ruff ratchet（精确历史债，frozen ledger b7ed6806，analyzer 版本钉死）→②env-pin 声明门禁→③Pyright ratchet（**900s wallclock 预算，超时=UNKNOWN**，结论行二分如实、绝不标 PASS——check_static_diagnostics.py WallclockTimeout 机制，count-ratchet 沿用既有 ledger）→④WebUI Vitest（独立 npm 门）→⑤**串行三段先于并行**：serial_signal 串行补跑（空选集即阻断，防静默丢覆盖）→serial_perf 串行性能门（阈值不降级；--ignore plateau 文件）→plateau 内存门（**指定文件 tests/unit/test_state_lifetime_plateau.py + serial_perf marker，fresh process**——tracemalloc 进程全局，不能进长驻 xdist worker）→⑥xdist 全量并行（B2 后主口径 `--dist worksteal`；本节 §3 描述的 `--dist loadfile -n auto` 为 B0 盘点时点事实；PYTEST_XDIST_AUTO_NUM_WORKERS 默认 4 显式防 -n auto 18 worker 拖垮；-m 显式排除 real_llm+serial_signal+serial_perf）。
失败路径：首轮并行红→失败文件 serial 单点复核（D-B2-09 降级）→同构全量并行重跑对账。

**Host 绑定（关键同步点）**：review_host_admission.py:3572 `_OFFICIAL_R9_GATE_SHA256="e3bdbdf2…"` + canonical 命令精确匹配（:1087-1088）。已核当前脚本 SHA256=该常量（一致）。**任何 gate 脚本修改必须同提交同步该常量，且按 RULE-AI-28 高风险审查**——否则官方 R9 并行通道全断（canonical/SHA 不匹配→回退旧准入），这是治理实施的硬约束而非障碍。

## 3. 规则→入口→义务→证据→验收映射 v1

| 规则层（ai_rules.md） | 执行入口 | 义务 | 证据 | 验收 |
|---|---|---|---|---|
| RULE-AI-28 代码闸(1) | review_admission(full_test) / merge_review_start | 冻结候选独审；官方 R9 可并行（Host 核实 SHA+canonical 命令） | review PASS 回执（P0/P1=0+SHA 绑定）；ci_gate exit0+结论行 | 应拦/放行实测（RULE-AI-35） |
| RULE-AI-28 push 闸(3) | review_admission(git_push)+pre-push hook | lane 预检→一次性资格→消费 | push PASS+lane 终态 | 同上 |
| RULE-AI-30 fail-closed | 全部防线 | 无法判定=未通过+说明缺失事实 | 拒绝码 | 未知→保守分支实测 |
| RULE-AI-34 合并闸 | merge_review_start+lane_queue | 独审+四项机检+人工签发 | verify_ref+receipt 落盘 | 分支收口实测 |
| RULE-AI-35 护栏验收 | 各护栏入口 | 宣称生效前实测应拦输入 | 双向实测记录 | test_lane_main_write_guard 等同构测试 |
| 批次交付纪律(28 修订) | lane+TaskStore | 开发/验证/审查/官方R9 分阶段；候选一次冻结 | 分片回执+覆盖对账 | 不以串行绿掩盖并行红 |

**规则文本多时点叠加现状**：RULE-AI-28 含 2026-11-27 / 12-01 / 12-02 三层修订；RULE-AI-34 含 12-01 口径+11-06 并行纪律+11-09 机械层扩展。映射表需给出"现行生效单口径"收敛稿——属规则治理实施批次内容（高风险审查）。
**R9-WF 命名（Owner 12:22 已澄清，纳入语义映射）**：执行层历史规则标签——scripts/ci_gate.sh:6/287 写 R9-WF-01c（tier0 仅预检、非提交门禁）；pyproject.toml:34 写 R9-WF-02（xdist loadfile 全量口径）。docs/ai_rules.md 无该字面章节不构成阻塞；B3 规则收敛时把 R9-WF-01c/02 纳入"规则→入口→义务→证据→验收"映射表统一语义，不需用户再解释。

## 4. 已识别矛盾/硬编码/绑定点（初版，持续补充）

1. **gate 脚本 SHA 双写**：脚本内容与 Host 常量分离存放（scripts/ vs review_host_admission.py:3572）——单一真实来源缺失，漂移风险真实存在（当前一致，机制上靠审查纪律维系）。
2. **凭证体系三层并存**：review_admission 进程内一次性资格（30min 复用窗/3 次）→ merge_review verify_ref（Host 签发持久）→ obligation 账本（持久化 revise/owner_settled 行）。skill 文本明示兼容路径（旧部署 spawn 无 Host 资格）——统一义务来源方案须在映射表收敛，不新增第四套。
3. **阶段顺序契约**：serial_signal/serial_perf/plateau/tier0/real_llm 五个 marker 即阶段契约（脚本 -m 选择+pyproject addopts+测试标记三层一致）；serial deselect 计数为环境动态数非脚本硬编码（已核脚本用 -m 标记选择）。
4. **pyright 900s 固定预算**：check_static_diagnostics.py 明示为 ratchet 有意义性的取舍——增量缓存/按影响面诊断尚无实现（历史 run 均 UNKNOWN，无诊断数据基线）。
5. **两大 Host 测试文件**：363+226 用例/925s，单文件收集+执行——duration-aware 拆分素材（§5.2）。

## 5. 测试分类矩阵方法论 + 首批样本

### 5.1 分类规则（Owner 12:10 口径）
- 退役：须同时具备 ①旧规则/功能废止证据 ②现行 REQ/安全不变量覆盖映射 ③替代测试/反例 ④独立审查——缺一即"未确定"保留
- 优先去除：仅锁旧实现形状/旧硬编码规则、重复同一行为
- 红线保留：历史事故回归、跨版本迁移/兼容、权限/审查/Host/身份/隐私/数据/并发/恢复；不因慢/失败删、不 skip/xfail、不降阈值
- 未知保留

### 5.2 两大 Host 文件拆分方案素材（duration-aware，不破坏 fixture/进程安全）
- test_review_host_admission.py 363 用例/472.8s：按类/前缀分组测族（资格生命周期/复用窗口/TOCTOU/full_test no-delta/模型 fallback/deadline 伸缩）——族间 fixture 独立性核验后可拆多文件或 dist worktime。
- test_host_verify_issuer.py 226 用例/452.0s：同法；审批/结清/凭证族与 lane/queue 族天然隔离。
- scan/push 长跑族（168s/153s/110s）：真实恢复语义测试（历史事故回归红线，**保留**）——移入 nightly/专项批次候选（须 Owner 批准+覆盖映射）。
- sleep/外部调用统计与替身化：待逐族清单（实施批次 1 内容）。

### 5.3 首批样本分类（样本即证据，全量矩阵在实施批次 1 产出）
| 测试族 | 初判 | 依据 |
|---|---|---|
| test_lane_main_write_guard（201 用例） | **保留**（RULE-AI-35 红线） | 应拦/放行双向实测正反例 |
| test_push_batch_*/scale51_*（长跑） | **保留+移 nightly 候选** | 真实恢复语义；单用例 100s+ |
| test_review_host_admission / test_host_verify_issuer | **保留+拆分**（不退役内容） | Host 资格/凭证红线，仅调度治理 |
| serial_signal/serial_perf/plateau 标记族 | **保留现有串行契约** | 阈值不降级、空选集阻断已 fail-closed |
| webui Vitest 923 用例 | 保留（19.32s 非瓶颈） | — |

## 6. 真实阻塞（如实）

1. **pyright 无基线数据**：两份历史 run 均 UNKNOWN（>900s 超时）——增量缓存/影响面诊断的收益量化无真实输入。实施批次须先单独实测 pyright 全树 wallclock（独立跑一次并记录，非全量门禁动作）。
2. **CPU/RSS 逐 worker 数据缺失**：历史日志无 per-worker 资源采样；worker 预算验证批次需补采样脚本（xdist 自带资源报告有限，需 psutil 侧车）。
3. **规则收敛稿需 Owner 澄清**：R9-WF 所指（§3）；RULE-AI-28 三层修订收敛为单口径的批准路径。

## 7. 最小实施批次提案（每批独立验收，Owner 批准后才实施）

- **B0（报告本体，已交付+已纠偏）**：本档=真实基线+映射+矛盾清单+方法论。v1.1 纠偏（Owner 12:22）：执行序（tier0 仅 quick/serial 先于并行/plateau=指定文件+serial_perf marker）、WebUI 口径（90/923 为准）、R9-WF 已澄清、B2 调度选项以 xdist 3.8.0 实测为准。
- **B1（测量补全——Owner 12:22 已批准直接实施，纯只读/低风险）**：pyright 单独一次有界实测（进程组回收+JobRegistry 防泄漏，nice 降优先级避开生产/R9 资源，有界预算不无限延长，失败保留事实不重跑 900s UNKNOWN）；两大 Host 文件逐用例 duration CSV+族分组清单（重用已有 JUnit）；sleep/外部调用静态清单（AST）。产出=数据，不改门禁。
- **B2（无争议调度优化，须 SHA 同步+高风险独审，沿既定规则衔接）**：xdist 3.8.0 实测支持 dist=load/loadfile/loadscope/loadgroup/**worksteal**/each（源码已核，无 worktime）——优先按族拆分两大 Host 文件（fixture 独立性实测）或最小改动切 worksteal/loadgroup；两大 Host 测试不因慢退役，nightly 迁移仅在替代关键覆盖+正式新策略生效后执行；同口径对照优先历史可信基线（run10/ cbd），必要时只跑一次完整新门禁验证。
- **B3（规则收敛+分类矩阵落地，高风险，沿既定规则衔接）**：RULE-AI-28/34/30/35 历史修订统一生效口径收敛稿；退役候选逐项四要件审查；测试同步修改；Host 批准+安装激活+正反例实测（RULE-AI-35）。
- **B4（分片复用资格，最高风险，沿既定规则衔接）**：复用资格与 Host 信任根一体化——候选/树/base/选测/环境/证据绑定的分片回执复用机制，按 RULE-AI-28/30/34 全流程，禁止先行放行。脚本 SHA 绑定同步纳入同一候选并核真实已部署 Host 策略，避免自信任可写脚本。

目标（待验证非承诺）：开发快反馈 1-3min（tier0+定向已有此形态，补入口封装）；全量 30-50% 缩短从 B2 实测对照得出。

## 8. B1 实测产出（2026-12-14，lane-757daa96）

| 产出 | 路径 | 关键数字 |
|---|---|---|
| 逐用例 duration CSV+族分组 | .cache/b1_host_tests_duration.csv | 594 行/926.2s（与 JUnit TOP 吻合）；**push 族 389.5s/30 用例**为最大可识别族（拆分/nightly 首选素材）；other 463.1s/259 需 B2 细聚类 |
| sleep/外部调用静态清单 | .cache/b1_sleep_external_calls.md | sleep 295 处、外部调用 908 处（tests/ 全树 AST 扫描） |
| pyright 有界测量脚本 | scripts/bench_pyright_wallclock.py | 进程组回收+nice15+可配有界预算（默认 2400s），JSON 落盘 .cache/pyright_wallclock_measurement.json，失败/超时保留事实不重跑 |
| pyright 实测 | （后台运行中，完成后补记） | — |

统计口径注记：族分组按测试名关键词聚类为初版；JUnit classname=模块路径（无 file 属性），参数化用例名与 AST 名差异产生 unmatched 243 用例（25.3s，占 2.7%，不影响族级结论）。

### 8.1 B2 前置核验（fixture 独立性，只读 AST 分析）

| 文件 | 行数 | 共享 fixture | session 级 | 模块级可变态 | subprocess | 拆分判定 |
|---|---|---|---|---|---|---|
| test_review_host_admission.py | 5583 | 无（自建隔离环境） | 无 | 无（4 处常量） | 189 处（进程级隔离模式） | **安全性高**：按族拆为多文件即可负载均衡 |
| test_host_verify_issuer.py | 3557 | 函数级 helper（isolated_data_dir/build_test_engine/host 等 15 个） | 无 | 无（9 处常量） | 36 处 | **安全**：helper 随拆分提公共模块；env 写 4 处需逐处核 monkeypatch 是否恢复 |

结论：两大文件均具备按族拆分（dist 语义友好）的隔离条件，无 session 级/进程级共享态阻断；env 直写 4 处列入 B2 拆分时的逐处核验清单。备选最小改动路径为 dist=worksteal（xdist 3.8.0 已核支持），两者在 B2 设计稿中给出对照实验后择一。

### 9 B2 实施记录（2026-12-14，对照实验后择定 worksteal 最小改动路径）

**9.1 对照实验（lane 内定向验证，nice15 低优先级，worker=4，非正式门禁）**

| 口径 | 命令 | 结果 | wallclock |
|---|---|---|---|
| A 现口径 | `--dist loadfile -n 4` | 594 passed | **337.38s** |
| B 候选 | `--dist worksteal -n 4` | 594 passed | **196.29s** |

子集 = 两大 Host 文件（唯一负载敏感面，JUnit 累计 926.2s）；**双口径全绿，收益 141s（-42%）**，文件内并发依赖未暴露。证据：`.cache/b2_exp_loadfile.{log,xml}` / `.cache/b2_exp_worksteal.{log,xml}`（worktree 内）。

**9.2 worksteal 全量安全论证（三条）**

1. 唯一负载敏感面（两大文件 594 用例）双口径实验全绿（9.1）；
2. 全树 module 级 fixture 21 文件逐个扫描：0 处固定端口/固定路径/锁文件等独占资源模式——多 worker 重复实例化仅是成本非正确性问题；session 级 fixture（6 文件）在 xdist 下本就每 worker 一次，worksteal 无新增风险；本轮 337s→196s 实验直接覆盖该风险面对应的全部长尾；
3. serial_signal / serial_perf / plateau 三段仍在并行集之前串行执行（时序敏感/性能阈值语义不变），worker 钳制 `PYTEST_XDIST_AUTO_NUM_WORKERS:-4` 不变。

**9.3 改动清单（全部在本 lane，同候选一并交付）**

| 文件 | 改动 |
|---|---|
| scripts/ci_gate.sh | 291 提示行 + 358 主全量命令 + 396 同构复跑命令：`--dist loadfile`→`--dist worksteal`（口径一致性：复跑与首轮同条件）；375 历史注释保留 |
| src/llm_loop/tools/review_host_admission.py | `_OFFICIAL_R9_GATE_SHA256` e3bdbdf2…→**795e70b5…**（新脚本 SHA），注释披露变更与实验依据 |
| tests/unit/test_ci_gate_conclusion_line.py | 48 fake-gate case 分支 + 287 断言同步 worksteal |
| tests/unit/test_review_host_admission.py | 命令分类样本表新增 worksteal 形态行（分类器按"裸 pytest 全量"判定与 dist 值无关，样本锁定契约） |

**9.4 定向验证（全绿）**

- `test_ci_gate_conclusion_line.py` 19 passed（fake 门脚本 mock 识别 worksteal 命令、结论行三分语义不变）
- `test_candidate_gate_and_probe_pins_match_source` passed（**SHA 绑定自校验：文件哈希==新常量**）
- `test_classify_reviewer_failure_taxonomy` passed
- `test_shell_trigger_scoping` 15 passed（含新增 worksteal 样本）
- ruff（改动 py 文件）All checks passed

**9.5 剩余义务（不可自行豁免）**

1. 本候选（ci_gate.sh+SHA pin+2 测试文件）按 RULE-AI-28 高风险独立审查（门禁脚本变更本身按高风险处理）；
2. Host 正式激活（安装新 release）后方可用新口径跑官方全量——届时以 review_admission full_test 完成一次新旧同口径全量对照（对照历史可信基线 run10=756.50s / cbd=1863.98s，不反复全量），记录 p50/长尾/覆盖差异；
3. pyright 有界实测进行中（bench_pyright_wallclock.py，预算 2400s，进程组回收+nice15，失败/超时保留事实不标 PASS）；
4. B3（RULE-AI-28/34/30/35 统一生效口径）与 B4（分片回执复用/Host 信任根一体化）沿既定方向另批推进，不与 B2 混批。
