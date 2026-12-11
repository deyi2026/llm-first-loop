# lane-7c2cfa52 合并硬门与恢复途径核查记录（2026-12-10 03:05）

## Owner 裁决（03:00 消息，优先级覆盖前轮）
不重启审查；立即核正式豁免/规则变更入口；无合规入口则反馈唯一硬门+最短正式途径；绝不伪造 PASS/自签；不得 raw git merge/update-ref；记录正式规则调整请求（取消重复性模型独审/全量 R9 强制，改可信已有证据+按风险定向验证，保留权限/树身份/冲突/安全机检与真实上线冒烟）。

## 机制核查结论（全部为真实回执/运行代代码证据）
1. 运行代=web Gen495（release 7b8e32c71622cc256221c438f3b97fee9b64b788 = 当前 main head）
2. 运行代义务状态机（.releases/7b8e32c7.../src/llm_loop/introspection/host_verify_issuer.py）：
   - _OBLIGATION_TERMINAL_STATES 含 revise_or_fail（终态，账本 review_obligations.jsonl 持久化）
   - _OBLIGATION_PRECEDENCE：revise_or_fail 优先级最高，挡住同 lane 一切 start（真实回执 independent_review_verdict_requires_rereview，02:54 与 01:39 两次）
   - 唯一结清态 counter_upheld 仅经 counter_review（EVO-20261209-ecc6225c）；counter_review 仅限登记 owner d1fee8e0 发起（真实回执 counter_review_lane_owner_mismatch）；owner 激活失败 authority_no_active_lease（Owner 已核实）
3. 复用分支 reusable_push_pass_for_merge（review_host_admission.py:5543）：要求 kind=git_push、整树 scope、已消费、同 base/head/worktree/内容指纹、TTL 内、policy digest 一致——review_admission history found=false，无此证据；R9 job-d5f9ff63330047808f97（ci_gate exit0 CLEAN 18446 PASS）不是审查 PASS，不可复用
4. verify_receipt_request：仅接受 60 分钟内 Host 内存冻结记录（_REVIEW_TTL_S），旧 pair5/plan 记录已过期
5. 规则层：RULE-AI-28/34 正文无"Owner 显式豁免直接合并"条款；RULE-AI-34(5) 复用条款条件如上不满足；review_risk.py classify_commit_risk 无豁免参数；HostVerifyAuthority/issue 无 waiver/override（grep 无命中）
6. Host policy review-risk-shadow-v1：tier=high(complex_history)、review_required=true、host_approval_required=true、full_r9=required——人工批准环节仅存在于机制末端 issue()，入口(start)无人工介入点

## 唯一实际硬门
pair5 义务 revise_or_fail（child=subagent_ddc15fd15b0a，glm-5.3-flash）为运行代终态义务；其唯一结清通道 counter_review 仅限已死亡 owner 会话 → merge_review_start 无法产生有效 PASS 冻结记录 → verify_receipt_request 无法发起 → verify_ref 无法签发 → S0 机检/lane_queue_confirm/受管合并全部被上游闸挡住。

## 最短正式途径（已提交演进建议，等待 Owner web 面板审批 exec_override；先例 EVO-20261101-9a6be8b1、EVO-20261202-677f6c44）
A. 义务结清入口：counter_review 增加 owner 失效分支（owner 激活失败 authority_no_active_lease 有记录时，允许独立会话持结构化反证发起，独立 reviewer 照常裁决，UPHELD 才 counter_upheld）；或新增 escalation kind=obligation_settle 人工面板动作：人工批准后 revise_or_fail 行追加 settled_by_human（append-only，原行保留）
B. 按 Owner 本轮规则调整：复用条件扩展——官方 R9（ci_gate exit0 全量）+ 保留审查回执 + 树指纹一致 + 人工批准可替代模型独审；保留权限/树身份/冲突/安全机检与真实上线冒烟；同步落 docs/ai_rules.md RULE-AI-28/34 修订注记（用户指示级）
批准后执行序：受管重启 Gen496 → 义务结清（A1 反证复审或 A2 人工结清）→ merge_review_start(start)（复用或正常，不新派全量模型审查）→ verify_receipt_request(scope=local_merge) 人工批准 → S0 四项机检 → lane_queue_submit → lane_queue_confirm（人工）→ 受管合并 main → service_control publish+restart Web 生效 → 真实冒烟

## 保留证据（不修改候选）
候选 head=26777294b5e96738c3bd8a55ee1490d620336567 tree=109f57e4aa6b4dbb24258beed03cce8b7829afd3 base main=7b8e32c71622cc256221c438f3b97fee9b64b788 diff b963cefe...7bca
旧 plan batched-review:05afe2da... 9 单元：PASS×7（batch0=5123c092 batch1=0afdf058 pair0=67a917ce pair1=1861698b pair2=dc7d0dfa pair3=2ba0b761 pair4=9fb23e29）；REVISE×1（pair5=subagent_ddc15fd15b0a p0=0 p1=2，反证：scheduler.py:806/1087、schedule_delivery.py:183、wake_authority.py:58/393/427、v13_trusted_projection.py:350-354）；PENDING×1（global）
R9 job-d5f9ff63330047808f97 exit0 CLEAN 18446 PASS（不重复执行）
本会话未启动任何新审查/全量 job（符合"不追加"）
