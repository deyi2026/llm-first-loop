# 跨进程 verify-receipt 审批：见证恢复路径（XP0，2026-12-07）

- Goal / Lane：`GOAL-20261207-6546fb4f` / `lane-3f55a240`（Owner 2026-12-07 16:08 批准设计 v1 的必要开发）。
- 状态：**代码候选**。未合并、未安装、未试运行、未重启任何服务。Host 接线（第 6 节）仍被三条 verifying Lane 占用。
- 路径：本 Lane 仅触及已登记的六条路径（`src/llm_loop/tools/escalation.py`、三个测试文件、
  `scripts/premerge_host_snapshot_issuer.py`、本文档）。

## 1. 缺陷事实（生产 Gen492 = main `1e4a00dfc`，均为只读核对）

- 签名密钥每进程随机：`escalation.py` 的 `_STATE_SIGNING_KEY = secrets.token_bytes(32)`。CLI 进程创建的
  `verify_receipt` 申请在 Web 审批进程恒为「他进程签名」（`_sig_unverified`），`decide` 一律拒绝。
- 审查证明是进程内的：`HostVerifyAuthority._attest_any` 只认本进程内存里的 reviewer 句柄
  （`runner.review_terminal_current`：process-local，never a disk-replayed PASS）。**只消除签名屏障不能签发**：
  人工批准后会以 `review_not_host_owned_or_expired` 落终态。
- Web 不接管 CLI 会话的首个人类 ingress（`session_ingress_mismatch`，409）。
- 真实卡 `ESC-20261207-dd2e2a7e`：pending / `_sig_unverified`；owner `69f14b03…`；`lane-65fa5213` v7
  verifying，head `a7e4b9cb70604ccd1f5e50d17cb24738be08cf41`。

## 2. Owner 批准的设计 v1 原文

来源文件 4210 字节，sha256 `ea322cab9e493785ce5b84fd1989b19076007b4993b77ff7bd43734e6731cc7c`；
下方代码块逐字节内嵌该文件内容。

```text
XP0 跨进程 verify-receipt 审批 设计要点 v1（2026-12-07，Goal GOAL-20261207-6546fb4f / lane-3f55a240）

D1 问题定性：存在两道相互独立的屏障。B1 签名：CLI 进程签发的审批卡在 Web 进程为外进程签名，decide/consume/register_managed_wait 一律拒绝。B2 证明：HostVerifyAuthority.issue → _attest_any 只认本进程内存中的 reviewer 句柄（runner.review_terminal_current：process-local，never a disk-replayed PASS）。只消除 B1 不能签发，人工批准后将以 review_not_host_owned_or_expired 落终态 failed。

D2 不变式：旧卡不改签名、不放宽外进程卡验签、不复用旧卡；data/audit 下任何字节（含 review_obligations 的 pass 行）不得单独作为 PASS 证明；签名私钥不落盘、不进环境变量、不进日志；不共享密钥；不伪造 web 身份；不绕开 Web/CLI ingress 边界。

D3 信任桥：唯一跨进程信任来源是现有独立 Host 见证信任根（/Library/Application Support/LFL-HostIssuer：root 属主根目录与 trust/、见证用户属主 receipts/、root 属主 Ed25519 公钥）。新增一种见证信封类型 lfl-verify-receipt-resume-v1，语义同既有 lfl-review-execution-resume-v1：离线见证人核对原审查结论后签发，短时效（≤900 秒）、绑定目标审批进程 nonce、单次认领。不新增密钥，不改既有信封类型。

D4 绑定字段（信封载荷逐字段相等）：repo、type、lane_id、base、head、branch、worktree、child_id、review_sha256、reviewer_model、owner_session_id、goal_id、scope、source_request_id、source_record_sha256（外进程卡磁盘原字节的规范摘要，含其原 sig）、frozen_diff_sha256、process_nonce、checked_at、expires_at。任一不符即拒绝。

D5 Web 可信发起新卡：仅在 Web 审批进程内执行。外进程 verify_receipt 卡只作不可信输入；逐项对照可信来源——Lane 账本（status=verifying、owner_session_id、goal_id、base/head/branch/worktree）、git 事实、R6 义务账本——全部成立后由本进程签发一张新卡（新 ESC id，request_kind 仍为 verify_receipt，requested_by=web_host_witness，session_id=原 owner，附 host_witness 绑定：key_id/信封文件名/信封摘要/来源卡 id）。旧卡原样保留并继续被拒。幂等：每个（来源卡，信封）至多一张新卡。

D6 独立人工批准与签发：新卡沿用现有 Web 人工审批通道（web_session 浏览器会话、expected_sha256 展示-审批绑定），Bearer 与未登录 loopback 不得批准。签发保持单一路径 HostVerifyAuthority.issue；_attest_any 在本进程无 reviewer 句柄时，仅对携带有效见证绑定且字段逐项相符的卡，以见证再证明作为证明来源，并照旧执行 lane/base/head/分支/工作树/冻结 diff 的现有复核。凭证证据串使用可区分的见证前缀，审计行显式标注见证模式。

D7 R6 义务优先级：同精确候选（lane, base, head）存在 revise_or_fail / in_flight / unknown_after_restart / unavailable 义务时拒绝发起新卡与签发。

D8 防重放与篡改：信封绑定进程 nonce、≤900 秒时效、单次认领；来源卡任何字节变化即摘要不符；换进程、换卡、换候选均不可用；信封属主、路径、大小、类型、key_id 不合规一律拒绝且零副作用。

D9 范围与接线：本 Lane 只改 src/llm_loop/tools/escalation.py 与新测试文件（信封核验、绑定摘要、可信发起新卡、decide 复核）。两类必要接口不建重叠 Lane，与占用方协调：Web 入口（web/routes.py，占用 lane-82888688、lane-56384d53）；HostVerifyAuthority 见证再证明接线（host_verify_issuer.py，占用 lane-7c2cfa52）。见证签发端新增信封类型属 Host 安装变更，走正式独审、R9、安装审批，由 Owner 执行。

D10 顺序：实现 → 跨进程真实正反例回归（含 RULE-AI-35 应拦实测）→ 接口协调与安装审批 → 仅 Web 受管试运行（候选 SHA 干净检出；service_control update(restart_target=web)；回滚为以 gen492 的 code_root 再发布一代并重启 web）→ 实机验收 → 合并。
```

## 3. 实施现状与对设计 v1 的偏差（如实，待独审确认）

已提交 `605639ee`（T2/T3）：存储层见证桥——信封纯核验、绑定事实复核、`originate_witnessed_verify`
（每份信封至多一张新卡）、`revalidate_witness`、`_decide_witnessed`（无 Host 签发回调即拒绝）。42 条用例。

T5（本提交）新增：

1. **发起入口**：`EscalationStore.pending_resumes()` 开头的有界幂等补扫 `scan_witness_requests()`
   （生产唯一调用方 `web/queue_recovery.py::_settle_approval_resumes`，15 秒 tick）。只为「他进程签名、
   pending、verify_receipt」来源卡：信任根里尚无信封 → 发布未签名待见证请求；已有信封 → 复核后发起待审新卡。
   单次上限 8 张、同一来源 60 秒内不重评、任何失败只记原因码且零副作用、不向 tick 抛异常、
   信任根未安装时整轮 inert。**只发起不签发**：不写 `verify_receipts.jsonl`、不写审查义务账本。
2. **签发端候选模式**：`scripts/premerge_host_snapshot_issuer.py --mode issue-verify-receipt-resume`
   （stdin 读请求并核对 `--request-sha256`、`/dev/tty` 人工 `APPROVE`、独立重算 Lane 账本/来源卡/义务账本/
   实时 git/冻结 diff、原审查结论按 merge review 同一逐字判据解析并复算 `review_sha256`、签发前重读、
   ≤900 秒、同名不覆盖、失败 HOLD 零签名）。仅候选，未安装。
3. **契约测试**：真实路由（未改动的 `web/routes.py`）与 Host 回调（测试替身）。

| 设计条目 | 实施取值 | 原因 |
| --- | --- | --- |
| D5「request_kind 仍为 verify_receipt」 | 独立卡型 `verify_receipt_witness` | 两类卡必须 fail-closed 分流：见证卡缺 Host 回调时一律拒绝，不会被视为直接审查卡；通用 `create()` 不能伪造该卡型 |
| D5「host_witness 含 key_id」 | 不落 key_id | key_id 每次读取时对照信任根公钥现算；落盘属冗余且会随密钥轮换过期 |
| D4「checked_at / expires_at 逐字段相等」 | 校验时间窗并随卡记录 | 两者由见证人签发时决定，Web 侧无法预先得知；其余 14 个绑定字段逐字段相等 |
| D6「可区分的见证前缀」 | 契约测试钉为 `host-review:witness:<child>:<digest>:request:<ESC>:approver:<approver>` | 既有白名单前缀族内的子命名空间：`merge_queue.check_verify_covers_base` 对 Host 回执的 head 绑定与 `review_continuation` 前缀白名单**无需改动**（两文件均被其他 Lane 占用）。若改用顶级前缀，必须同步这两处白名单，否则该回执退化为 legacy 语义（不绑定 head） |
| D6「_attest_any 见证再证明分支」 | **未实现** | `host_verify_issuer.py` 被 V13 `lane-7c2cfa52` 占用（见第 6 节） |

## 4. 运行方式（候选合入 + Host 接线 + 安装审批之后才成立）

1. Web 宿主恢复 tick → `pending_resumes()` → 补扫发布
   `<LFL_DATA_DIR>/audit/verify_receipt_witness_requests/verify-receipt-resume-<来源摘要前16>-<进程nonce>.request.json`
   （未签名、0600；同用户可改写，但不参与任何判定——发起时一切事实重新推导）。
2. 运营者核对候选，把原 Reviewer 终态结论原文放进见证用户私有目录（0600），运行签发端；在 `/dev/tty`
   输入 `APPROVE <请求 sha256 前 12 位>`；信封发布到既有信任根 `receipts/`。
3. 下一 tick：Web 宿主逐项复核（信封签名/key_id/时效/进程 nonce、来源卡字节摘要、Lane 账本、实时 git、
   R6 义务）后发起一张**待审**新卡，进入正常待审队列。
4. 人工在 Web 面板以已登录会话批准 → 路由 → `store.decide` 同锁内再复核 → `HostVerifyAuthority.issue`
   签发 `verify_ref`。Bearer、未登录回环通道不得批准；拒绝不需要 Host 签发。
5. 原 owner 会话凭 `verify_ref` 走既有 `lane_queue_submit` 及后续合并流程（不在本文档范围）。

## 5. 拒绝矩阵（均为 RULE-AI-35「应拦输入」实测，拒绝零副作用）

| 类别 | 原因码 |
| --- | --- |
| 信封 | `witness_signature_invalid`、`witness_envelope_invalid`（含 key_id 不符/密钥轮换）、`witness_binding_mismatch`、`witness_binding_invalid`、`witness_process_mismatch`、`witness_expired_or_not_yet_valid`、`witness_envelope_changed`、`witness_store_unavailable`、`witness_file_untrusted`、`witness_trust_root_untrusted` |
| 来源卡 | `source_request_not_found`、`source_not_foreign_signed`、`source_request_not_pending_verify_receipt`、`source_scope_not_local_merge`、`source_binding_incomplete`、`source_command_binding_invalid`、`source_request_changed` |
| owner / Lane / git | `lane_owner_or_identity_mismatch`、`lane_identity_incomplete`、`lane_head_drift`、`lane_branch_drift`、`lane_base_stale`、`lane_worktree_dirty`、`lane_base_not_ancestor`、`lane_diff_empty` |
| 审查义务（R6） | `independent_review_obligation_unsettled`、`obligation_ledger_untrusted` / `_unavailable` / `_corrupt` |
| 批准通道 | `human_auth_required`（非 web_session）、`verify_receipt_requires_host_issuer`（无 Host 回调）、`witness_already_claimed`（单次认领） |
| 签发端（HOLD） | `request_digest_mismatch`、`witness_request_invalid`、`witness_lane_untrusted`、`witness_source_untrusted`、`witness_review_obligation_missing` / `_blocked`、`witness_candidate_drift` / `_foreign_repo`、`review_*`、`witness_review_digest_mismatch`、`operator_confirmation_mismatch` / `_unavailable`、`witness_state_changed`、`witness_ttl_invalid`、`issuer_uid_invalid` |

## 6. 待办：Host 接线（保持 HostVerifyAuthority 唯一签发权威）

| 文件 | 占用方（2026-12-07 18:45 核对，均 verifying） | 需要的改动 |
| --- | --- | --- |
| `src/llm_loop/introspection/host_verify_issuer.py` | V13 `lane-7c2cfa52`（v41，head `a711511ac`） | 见证再证明签发分支：无本进程 reviewer 句柄时，仅对携带有效见证绑定且字段逐项相符的卡，照旧执行 lane/base/head/分支/工作树/冻结 diff 复核后签发；证据前缀定夺 |
| `src/llm_loop/web/routes.py` | V12-B `lane-82888688`（v10）、C 批 `lane-56384d53`（v12） | `_decide_escalation_with_host_verify` 为见证卡传入 Host 回调；人类因子前置元组纳入见证卡型 |

- 协调请求 `98f8355469e4`（→ edb5895a）、`9d0c039586d0`（→ 1ab6939c）、`44b50fddedce`（→ d1fee8e0）截至本文
  撰写时无回执。不建立重叠 Lane、不改动冻结 Lane；待占用方终态或正式协调结果后，以非重叠路径登记再实现并经独审。
- 接线落地前的精确障碍（测试锁定）：见证卡以已登录会话批准得到 409 `verify_receipt_requires_host_issuer`，
  卡保持 pending、零凭证。

## 7. 安装与回滚（属 Host 安装变更，需正式独审 / R9 / 安装审批；本轮未执行）

- 签发端是已安装的不可变脚本 `/Library/Application Support/LFL-HostIssuer/bin/issuer.py` 的源码候选；
  安装流程见 `docs/governance/HOST-SNAPSHOT-ISSUER-BOOTSTRAP-20261117.md`（先合入受保护 main，再由 Owner
  以 root 安装并比对 SHA-256；`scripts/host_premerge_check_publisher.py` 会核对已安装脚本与 main 上的 blob）。
- 不新增密钥、不改 `trust/`、不改既有三种信封类型；回滚 = 恢复 `bin/` 下的 `.backup-*` 并停止签发新信封。
- 仅 Web 候选试运行：须先取得正式准入（独审 / R9）与回滚方案；按设计 D10 只动 web，回滚为以 Gen492 的
  `code_root` 再发布一代并重启 web。未达条件不重启。

## 8. 真实 P0 卡现状（如实）

- `a7e4b9cb` 在审查义务账本里有两条阻断义务：`subagent_883c9dedbd81`（in_flight）、`subagent_3261a1082293`
  （revise_or_fail）。见证路径对该候选同样拒绝（`independent_review_obligation_unsettled`）。须先按现行独立
  审查规则处理前一 BLOCK 的 5 项未核实；后续 PASS（`subagent_22428ddb602f`，义务行 pass，15:22:30）不覆盖旧义务。
- 旧卡的审批窗口（16:22:38）已过期。见证发起的新卡使用自己的审批窗口（取信封截止，≤900 秒），不依赖旧卡窗口。
- 被见证的 child 自己的义务行必须是 `pass`：仅 `in_flight` 的行按未结清拒绝（恢复方式：由 owner 会话经既有
  义务投影/恢复入口观测终态，使账本记为 pass）。

## 9. 测试证据（Host 签名租约沙箱内，2026-12-07；非独立审查结论）

- 见证桥三文件 94 条：`test_escalation_cross_process_witness.py` 42（T3 已结算，本次回归重跑）、
  `test_escalation_witness_wiring.py` 22（T5 新增）、`test_premerge_host_snapshot_issuer.py` 30（既有 26 + T5 新增 4）。
- 受 `pending_resumes()` 改动影响的使用方与架构守卫，与上述三文件合跑：435 passed、0 failed。
- 同批 `tests/unit/test_escalation.py` 有 2 条在本沙箱被显式 deselect
  （`test_registry_block_hint_then_single_use`、`test_registry_valid_token_executes_for_real`）：它们经注册表真实执行
  命令，在租约沙箱内与 T3 基线同样失败，需常规沙箱复核——**本次未复核**。其余 35 条通过。
- ruff：五个 Python 文件全部通过。
- 以上是实现者自测；独立审查（RULE-AI-28）与 R9 尚未进行。

## 10. 已知限制

- 进程 nonce 绑定：Web 重启后旧信封与旧待审见证卡一并失效，需重新见证。
- 信封文件名唯一且不覆盖：过期信封须由见证用户移除后才能重签；待审见证卡还在时补扫既不重发起也不重发
  请求，须等该卡被人工批准（失败关闭）或拒绝落终态后，补扫才重新发布待见证请求。
- 既有直接审查通道不做 R6 义务前置检查：对带有未结清 BLOCK 义务的候选重新 `merge_review_start` 会得到一份
  新的独立审查，这不等于旧义务已处理——须先按现行独立审查规则处理旧 BLOCK，不得以新 PASS 覆盖。
- CLI 侧 `escalation_wait` 读不到 Web 签名的见证卡（在 CLI 进程它同样是外进程签名）；owner 会话经既有
  `merge_review_start`（已存在凭证）/ 队列工具发现 `verify_ref`。`tools/builtin/escalation.py` 不在本 Lane 路径。
- 见证卡不触发审批接续唤醒（`approval_resume_active` 对该卡型返回 False）。
- 信任根目前仅 macOS 安装（`/Library/Application Support/LFL-HostIssuer`）；未安装主机上补扫 inert。
- 见证人的核对是这条路径的信任来源：签发端只校验运营者提供的结论原文可解析、摘要与来源卡一致，
  **不能证明该原文未被篡改**（data 目录同用户可写）。
