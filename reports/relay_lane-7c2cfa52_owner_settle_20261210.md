# lane-7c2cfa52 结清接力指令（handoff 配套 · 2026-12-10 04:21）

背景与全部事实链见同日 reports/recovery_lane-7c2cfa52_20261210.md（若缺补见 handoff.md）与 task_state:5abb98a5（来源会话 4d443578）。本文件由来源会话落盘，供新会话（c01dbd22-1efb-4f75-ab5f-86a22bedca3e，预期引擎 Gen496）执行。

## 第 0 步：核引擎能力
- get_tool_schema(merge_review_start)：enum 须含 request_owner_settle（Gen496）。若仍只有 plan/start/validate → 本会话引擎仍旧代，勿空转：如实上报用户申请引擎进程升级到 Gen496 后再继续。

## 第 1 步：发起 pair5 义务结清审批卡（生成第二张卡给用户）
merge_review_start 参数（仅此四个）：
- action = "request_owner_settle"
- lane_id = "lane-7c2cfa52"
- counter_child_id = "subagent_ddc15fd15b0a"
- counter_evidence = 结清理由（≤2000 字符），要点：
  ①pair5 两条 P1 经只读核实为审查者搜索边界假阳性：scheduler.py:806 _set_wake_grant、schedule_delivery.py:183 _admission_preflight、scheduler.py:1087 authority_state、wake_authority.py:58/393/427 均有真实定义；fixture note 与 v13_trusted_projection.py:350-354 RecoveryIntent 构造文本逐字一致；该测试已由 R9 全量门（job-d5f9ff63330047808f97 exit0 CLEAN 18446 PASS）真实运行通过。
  ②counter_review 仅限登记 owner d1fee8e0 发起，其激活必失败已机械核验（authority_no_active_lease），反证通道不可达。
  ③候选未变更（head=26777294b5e96738c3bd8a55ee1490d620336567，diff 冻结 b963cefe…7bca），无在途同卡、未结清。
  ④请求 append-only 结清（原 REVISE 行保留为证据）；结清后该单元重派全新独立 Reviewer 真实审查，不是免审。
- 预期回执：[owner 失效结清审批卡已创建] request_id=…；请用户在 LFL Web 审批中心批准。

## 第 2 步：用户批准（硬约束：必须在 rebase 之前）
- settle_issue 校验 lane base/head 与冻结请求一致 → 卡批准前不得 rebase、不得 lane_update。
- 卡有 TTL（约 _APPROVAL_TTL_S）；过期只需重新申请，无需重做审查。

## 第 3 步：批准后 rebase + 重评
- V13 worktree（~/Project/llm-first-loop-mirror/.worktrees/v13-p012-shadow-contract-20261206）rebase feat/v13-p012-shadow-contract-20261206 到 main 57755941e（git merge-tree 已预核无冲突；唯一同文件 host_verify_issuer.py 双侧改动不重叠，语义交互留 rebase 后增量审）。
- lane_update(lane-7c2cfa52, base=57755941e4fca947ef79183819b0a62ef1e6f13a, head=新SHA)（注意 CAS expected_version）。
- merge_review_start(action=plan)：重评义务/证据复用资格；候选变化 → 不冒充旧凭证；pair5 旧 owner_settled 行绑旧候选，新候选上按 plan 回执重评（候选确实变更的部分须新审）。

## 第 4 步：推进审查与合并
- merge_review_start(action=start) → 全部单元真实 PASS（审查模型=Host 配置 LFL_REVIEWER_MODELS；不引导、不豁免）。
- verify_receipt_request(lane-7c2cfa52, child_id=plan句柄, scope=local_merge) → 人工签发 → S0（lane_queue_submit 自带）→ lane_queue_confirm(confirm/done) 受管合并 → 安装 V13。
- R9 证据（job-d5f9ff63330047808f97 exit0 CLEAN 18446 PASS）对旧候选有效；rebase 后若 Host 要求重跑 R9 按回执执行，不自行豁免。

## 纪律
所有拒绝码如实上报不空转；工具参数失败先核 schema；短回复不得自我扩权；一切以当前工具回执为执行事实。
