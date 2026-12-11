---
title: 冻结候选的全量门禁失败面不止前置静态门：env 访问棘轮与红数对账在全量段才触发
scenario: "冻结候选走完整 ci_gate：[1/5] Ruff、[3/5] Pyright 都 PASS，却在 [5/5] 全量测试的 test_runtime_env_access_gate（单向 env 访问棘轮）与随后的红数对账失败。"
root_cause: 候选材料新增了直接 os.environ 访问而未登记 env 访问基线；该检查位于全量测试段，前置静态门不覆盖。
solution: 冻结候选后、发起独审+R9 之前，先在工作树快速预跑：tests/unit/test_runtime_env_access_gate.py（env 棘轮）、以及任何红数对账口径涉及的单测；候选新增 os.environ/os.getenv/子进程 env 时，同步评估是否需要登记基线或改用既有的 env 访问通道。失败时按门禁要求定性归因：登记 known_reds 需候选属主决策，验证方不得代为豁免。
evidence: "job-30d0f8511323482087da（exit 1，output recovery evidence://v1/05afa6099aae36e400c179cd32a29040afb9cad1334163bf2b7b9b6cdd823179）：[1/5] new=0 PASS、[3/5] new=0 PASS、全量 statistics tests=18183 failures=1 skipped=211，失败即 env 棘轮；红数对账 FAIL（登记命中 0/未登记新红 1）。staged patch c865b53d… 第 1054 行附近 `+ env = {**os.environ, \"GIT_OPTIONAL_LOCKS\": \"0\"}`。"
tags: [ci_gate, 冻结候选, env-access, 单向棘轮, 红数对账, RULE-AI-35]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-12-03T21:01:04.755907+08:00"
updated_at: "2026-12-03T21:01:04.755907+08:00"
---

两轮实测：collab-governance lane v9 候选在 [3/5] Pyright 棘轮失败（new=2），修复后 v11 候选 [3/5] PASS new=0，但 [5/5] 全量段（18,183 条）才暴露 test_runtime_env_access_gate::test_direct_environment_access_is_one_way_ratchet —— 候选新增的 tools_lane.py::_probe_tree_state 里 `env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0"}` 未登记 env 访问基线，红数对账（known_reds_current.json 登记命中 0）判定阻断。含义：独立审查 PASS 与前置静态门 PASS 都不预言全量段的棘轮与红数对账结果；冻结候选交独审/R9 前应先本地预跑这类快速棘轮测试（test_runtime_env_access_gate、红数对账口径），能把一轮 30 分钟的全量门禁失败提前到秒级。