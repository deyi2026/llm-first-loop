# N7 补吸纳残余核查回执（TASK-10c9004a-007）

- 时间：2026-12-20（Asia/Shanghai）
- Goal：GOAL-20261220-10c9004a（旧账收口承接）
- 承接 Task：TASK-10c9004a-007（N7）
- 主分支锚点：main `ad12ee1e41b52dd14a7a693bd070d79c48910370`（PR #199 merge；tree=`8ff9901670ad340c76b4dc3284a0d49947863571` = 9aefdb90b tree）

## 1. GOAL-20261126-7aa7ee3e / EVO-20261125-120c7dd9 项2–5

(a)–(d) 已实现并通过审查合入 main（PR #199）：
- 代码提交 `5db60d04779c7d5c0e61b1cb25f9077b55a404c5`（lane-731d240a，base c463bd646）：`src/llm_loop/introspection/host_verify_issuer.py` + `tests/unit/test_host_verify_issuer.py`。
- 文档提交 `9aefdb90b2c73ff5e6a6f7c6f9ab3fa250a4cb8d`（lane-fc182970）：A.5 manifest `docs/governance/submissions/20261220-merge-review-contract.json` + 合并回执 `docs/governance/receipts/20261220-merge-review-contract-merge.md`。
- (a) `_REVIEW_BUDGET_CONTRACT` 写明只读手段边界、unverified 数组（非空字符串，核验不了列入其中而非 P0/P1）、收敛时刻契约；
- (b) 单审任务书加入 Host 计算的 `commits_json`（git log base..head）与 `lane_declared_paths_json`（lane.paths）；
- (c) `_review_receipt_outcome` 对缺失/空白 verdict 归类 `invalid/review_no_verdict`，绝不冒充 PASS；
- (d) PASS 回执带 `unverified`；`request()` 的人工审批 justification（前 20 项）与 `host_request.host_reviewer_unverified` 写入审查员模型与未核验项；P0=P1=0、身份一致、diff 未变、人工浏览器批准等签发门槛不变。

(e) 合并部署后端到端复核（在已发布 release `ad12ee1e4` 代码上隔离实跑）：
- `service_control publish` 成功：desired generation 546，deployment `deploy-747384b5f38a4f628e775432bf4f9d27`，release `.releases/ad12ee1e41b52dd14a7a693bd070d79c48910370`；`restart_required=[web, feishu, learning, wecom]`（publish 已完成 desired 发布；物理重启由 restart worker 等 requester session 结束后执行，本 run 进行中未发起重启，live 进程仍为 gen545/c760ac107）。
- release 上 `tests/unit/test_host_verify_issuer.py -k "120c7dd9 or unconfigured_reviewer_models or reviewer_model_comes_from_operator_config"`：10 passed；`tests/unit/test_reviewer_policy_hot_refresh.py`：18 passed（真实 `build_engine → refresh_config → HostReviewAdmission.start`：改配置后新审查用新候选；非法配置保留旧链且不阻断；未配置拒绝）。
- release 上真实 `MergeReviewStartTool` + `HostVerifyAuthority` 端到端（临时 git 仓库/lane + FakeReviewRunner 记录 spawn，零外网）：有效配置 `deepseek/deepseek-v4-flash` → accepted，reviewer model 即该候选，任务书含 `commits_json=`、`lane_declared_paths_json=`、`unverified`、`read-only`、`Convergence contract`；非法配置 `bad/model,,other/model` → `reviewer_models_invalid` 且零 spawn；未配置 → `reviewer_models_unconfigured` 且零 spawn；空白 verdict → `invalid/review_no_verdict`。
- `evolution_complete(EVO-20261125-120c7dd9)`：跨会话归属拒绝（归属会话 edeb7b39-7953-4aa2-86e7-4f6d737a6cac，本会话不可代签）；已生成“完成待登记”暂存条目，待归属会话登记。

## 2. GOAL-20261102-378b0956 残余

- ④ 命令净检按解析后可执行段：main 已有 `_strip_payload_units` / `_strip_heredoc_units`（`src/llm_loop/tools/review_host_admission.py`），区分骨架与载荷；带引号 here-doc 数据接收者体豁免反引号网、here-string 不是 heredoc 体、opener 同行后续文本仍进骨架、未配对终止符保守扫描。复核 `pytest tests/unit/test_review_host_admission.py -k "shell_trigger_scoping or exempt or opener or here_string or payload_hint"`：127 passed；正例（`cat > /tmp/doc.md <<'EOF'` 体内含 `` `git push origin main` ``）放行，反例（管道/未引号 EOF/未知 sink/豁免体外真实动作）仍拦。结论：无剩余 payload 文本误拦。
- ⑤ publish rehearsal：当前 `service_control` 无独立 rehearsal 动作（仅 status/publish/update/restart/release/adopt/override/verify_acknowledge）。语义已由现行机制覆盖：`publish` = `build_deployment`（干净树 + webui dist 源绑定 + generation CAS）并写新 desired（不重启，回执 next=restart）；`restart` 独立；`update` = publish + restart。且审查准入冻结 worktree 候选树，不依赖运行服务是否切代：本会话在运行服务仍为 gen545/c760ac107 时已对未重启的候选树 `5db60d047` 取得 review_admission full_test PASS（subagent_a0973d220bcd）与 merge PASS 并受管合入。原目标“修闸类变更不重启先获审查资格”已达成，不再新增 rehearsal 动作。

## 3. GOAL-20261116-6127c9ca（M0-A）残余

- P0-新1（apply_place 未知托盘 world_changed=True 假成功）与 P1-新1（全局 verify 仅抓未放误真）第二轮修复已在 main：`6a6fd4479`（`test_place_unknown_tray_cannot_claim_verified`）、`83d867020`、`5d5262e7e`；候选 `5d5262e7e525c6fe39f483f99c7f4da50619efeb` 经独立 Reviewer `subagent_d5ec976c0eb2` PASS P0=0/P1=0（见 `docs/governance/submissions/20261117-embodied-m0-contract-closure.json`），主分支已合入。
- 本次 main 复核：定向 `tests/embodied/test_m0a_contracts.py -k "place_unknown_tray or goal_requires_actual_placement"`：2 passed；`tests/embodied` 整包 35 passed / 1 failed（`test_m0_os_isolation.py::test_kernel_isolation_denies_oracle_network_and_device`，外层 sandbox 禁止内层 sandbox-exec，环境限制非代码回归，与前期同因）。
- knowledge_flush：root workspace 现待入库 136（106 方法卡 / 30 经验卡）；已复制到 main-checkout 并实跑 `python3 scripts/knowledge_flush.py --json --session-id 5678b03f-…` → 被 lane 主写门拒绝（他人 live lane：lane-5b063995、lane-b8ee0c4b、lane-10e92c06、lane-e5a581c8、lane-060b9a42；0 副作用、未提交）。待这些 lane 终态释放后再补执行；本轮自有 lane 均已 merged。

## 4. GOAL-20261218-3fb84f38 分批冻结 2.5M 判定

- 判定：保持 2.5M 静态材料帽，不调高；大候选走既有 16MiB 规划 + 分批下发路径。
- 代码依据（main）：`review_host_admission.py` `_REVIEWER_STATIC_MATERIAL_CAP_CHARS=2_500_000`；`_PLANNING_MATERIAL_CAP_CHARS=16*1024*1024`（Gen499-F3b，仅 `allow_over_cap_for_planning=True` 规划/分批阶段使用，单个下发仍受 2.5M 帽与 `_STREAM_REVIEW_BODY_CHARS=144_000`、solo 上限 360_000、max_batches 128 约束）；`host_verify_issuer.py` `_FROZEN_DIFF_LIMIT=1_000_000`、`_BATCHED_FROZEN_DIFF_LIMIT=_REVIEWER_STATIC_MATERIAL_CAP_CHARS`。commit `67bdd095a` 已将 git_push 分批规划/联合消费全量快照改用 16MiB 规划帽。
- 依据：模型物理窗口未放宽（allowed_input_tokens 800K 不变）；2.5M 为单次下发材料硬上限同源，调高会扩大审查输入不被模型窗口承载；16MiB 规划+分批已覆盖 >2.5M 候选且分发仍限 2.5M/批。
