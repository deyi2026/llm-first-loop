# 跨进程 CLI 普通提权申请：Host 见证扩展桥（P0-1 第二步，2026-12-21）

- Goal / Lane：`GOAL-20261221-65a55ed0` / `lane-17e7f77a`（`fix/p0-escalation-witness-20261221`）。
- 状态：首版已合并并安装；0600 账本的跨账户读取补丁见第 7 节，尚未完成生产验收。
- 用户选择（2026-12-21）：P0-1 第二步信任锚采用 **Host 见证扩展**（不采用单审批进程/共享审批进程）。
- 适用范围：CLI 进程发起的 pending `command` 与 `host_grant` 提权申请。`verify_receipt` 仍走
  既有 `verify_receipt_witness` 桥（绑定 Lane/实时 git/义务账本）；`obligation_settle` 不在此路径。

## 1. 缺陷事实（P0-1 第二步）

`src/llm_loop/tools/escalation.py` 的 `_STATE_SIGNING_KEY = secrets.token_bytes(32)` 每进程随机：
CLI 进程签发的普通提权申请（`command` / `host_grant`）在 Web 审批进程被加载为只读
`_ForeignRecord`（`_sig_unverified=True`），`list(status="pending")` 与 `pending_count()` 明确
排除它们 → Web 面板无待审项、不弹窗，人工无法批准。P0-5 防线（密钥不落盘、外进程卡不可审批）
不能放宽。

## 2. 设计：新增 Host 扩展见证信封（独立签名域，同一信任根）

沿用既有独立 Host 见证信任根 `/Library/Application Support/LFL-HostIssuer`（root 属主 `trust/`、
见证用户属主 `receipts/`、Ed25519 公钥），**不新增密钥**；新增信封类型
`lfl-escalation-witness-v1`（`scope=pending_escalation`）：

- 绑定字段（签名载荷逐字段相等）：`type`、`repo`、`scope`、`target_process_nonce`、`checked_at`、
  `expires_at`，以及 `request_kind`、`tool_name`、`source_request_id`、`source_record_sha256`、
  `command_sha256`、`command_len`、`session_id`、`origin_goal_id`、`origin_goal_generation`、
  `origin_workspace`、`host_request_sha256`。
- 信封名：`escalation-witness-<source_record_sha256[:16]>-<target_process_nonce>.json`，收据/信任根
  校验（属主、非符号链接、硬链接数 1、大小上限、key_id、Ed25519、≤900 秒、进程 nonce）与既有
  见证信封同一套规则。
- **旧卡不改签名、不放宽外进程卡验签**：原 CLI 卡原样保留并被 `list/pending_count/decide/consume`
  继续拒绝；Web 进程仅凭有效信封逐项复核后**另发一张本进程签名的新卡**。

## 3. 流程

1. Web 宿主恢复 tick（`EscalationStore.pending_resumes()` → `scan_escalation_witness_requests()`）：
   对外进程 pending `command`/`host_grant` 来源卡，信任根尚无其信封时，原子写入未签名
   `data/audit/escalation_witness_requests/escalation-witness-*.request.json`（0600，仅运营者提示，
   不参与判定）。
2. 运营者核对来源卡后运行 Host 签发端：
   `issuer.py --mode issue-escalation-witness --request-sha256 <sha256> --audit-dir <data/audit>`
   （请求从 stdin 读入；`/dev/tty` 输入 `APPROVE <sha 前 12 位>`）。签发端从 Web 属主账本重新推导
   全部绑定（来源卡规范摘要、命令哈希/长度、host_grant 嵌套字段一致性），签发前再次重读；任何
   漂移 HOLD 且零签名。信封写入既有 `receipts/`。
3. 下一 tick：Web 进程核验信封签名/时效/进程 nonce/逐字段绑定与来源卡；通过后由本进程发起
   同 `request_kind` 的新卡（`requested_by=web_host_witness`，附 `host_witness` 绑定；继承来源卡的
   `managed_wait`）。新卡进入既有待审列表/`pending_count`/弹窗。
4. 人工在 Web 面板批准（command 沿用现有人类通道策略；host_grant 仍需已登录浏览器会话并走既有
   `HostCapabilityGrant` 签发）：批准同锁内**再次复核**信封与来源卡，再落决定/铸造令牌或 grant。
5. 批准后的自动接续：新卡继承 `managed_wait` 时由既有 `resume_enqueue_once` 入队唤醒 owner；
   在本审批进程内，`wait_for_decision(原 request_id)` 会解析到该见证卡（同命令/同会话/同来源摘要），
   因此 owner 用原 request_id 也能读到批准后的令牌/grant。

## 4. 拒绝矩阵（RULE-AI-35 应拦输入实测，拒绝零副作用）

- 信封：`witness_name_invalid`、`witness_store_unavailable`、`witness_envelope_invalid`、
  `witness_signature_invalid`、`witness_binding_invalid`、`witness_binding_mismatch`、
  `witness_expired_or_not_yet_valid`、`witness_process_mismatch`、`witness_envelope_changed`。
- 来源卡：`source_request_not_found`、`source_not_foreign_signed`、`source_request_kind_unsupported`、
  `source_request_not_pending`、`source_binding_incomplete`、`source_command_binding_invalid`、
  `source_host_request_invalid`、`source_request_changed`。
- 单次认领：`witness_already_claimed`（同一信封已有决定）、`witness_source_already_pending`
  （同一来源卡已有待审见证卡）。
- 批准前二次复核：`witness_revalidation_failed: <code>`（信封过期/换进程/来源卡变化/绑定变化），
  不批准、不铸令牌、记录保持 pending（由人工拒绝后可重新见证）。
- 签发端：`request_digest_mismatch`、`issuer_uid_invalid`、`witness_ttl_invalid`、
  `escalation_witness_request_invalid`、`escalation_source_untrusted`、`witness_state_changed`、
  `operator_confirmation_unavailable` / `operator_confirmation_mismatch`；同名信封不覆盖。

## 5. 接线与安装（首版）

- 代码侧：`src/llm_loop/tools/escalation.py`（新信封核验/发布/发起/复核/别名）、
  `scripts/premerge_host_snapshot_issuer.py`（`--mode issue-escalation-witness` 候选）。
- 生产签发端位于 `/Library/Application Support/LFL-HostIssuer/bin/issuer.py`，其更新属 Host 安装
  变更：须合入 main 后由 Owner 按既有安装流程比对 SHA-256 安装。**安装前**签发端没有该模式，
  扩展见证路径保持 inert（Web 只发布待见证请求，不会凭空出现新卡）。
- 回滚：恢复 `bin/` 下的 `.backup-*` 并停止签发新信封；已发起但未批准的见证卡保留 pending/failed
  状态，不产生执行授权。

## 6. 已知限制（如实）

- 信封与进程 nonce 绑定：Web 重启后旧信封与旧见证卡不能批准，须重新见证；同名信封不覆盖（须由
  见证用户移除过期信封后才能重签）。
- 同一来源卡待审见证卡存在期间不重复发卡；批准因信封过期失败时记录保持 pending，需人工拒绝后
  重新走见证流程。
- 原 CLI 进程仍无法验证 Web 进程签名的新卡（密钥不共享）；自动接续在 Web 宿主恢复的会话中完成。
- 本 Lane 未改 Web 前端：新卡沿用 `command`/`host_grant` 既有待审展示与弹窗（已验证
  `list(status=pending)`/`pending_count` 纳入、原外进程卡仍排除）。
- 未修改 `verify_receipt_witness` 既有路径；未做生产安装/重启/全量测试。

## 7. 跨账户单条读取（补丁候选，须单独验收）

GOAL-20261221-c3f80099 / lane-7315ac14。旧版已安装的签发器可识别普通见证模式，但独立账户
无法直接读取 Web 持有的 0600 账本。该账本可能包含其他任务的令牌，禁止改为组可读或复制整本。
补丁只增加普通见证的显式单条读取选项，不改变 verify_receipt 接口。须先走受管交付、由管理员
校验并安装包含本节功能的版本。不可用可变工作树代码以见证用户身份运行。

运营者先确认这是真实、仍有必要的待审申请。两个终端均使用同一份安装件、同一份未签名请求和
同一个生产审计目录的绝对路径。以下以 `PY`、`ISSUER` 指代受信任的 Python 与安装件，
`REQ`、`SHA`、`AUDIT` 分别为已核对的请求文件、该文件的 SHA-256 和审计目录。

1. 在 Mac 原登录账户的终端执行以下读取命令，保持窗口打开。

   ```sh
   "$PY" -I -S "$ISSUER" --mode read-escalation-row --request-sha256 "$SHA" --audit-dir "$AUDIT" < "$REQ"
   ```

2. 在另一终端由管理员按原流程切换至见证账户执行下列命令。`SOCKET` 取第一终端本次输出的路径。
   请求文件由原登录用户重定向，见证账户无需访问该目录。核对来源、命令和摘要后自行决定是否确认。

   ```sh
   sudo -u _lfl_dual_witness "$PY" -I -S "$ISSUER" --mode issue-escalation-witness --request-sha256 "$SHA" --audit-dir "$AUDIT" --source-socket "$SOCKET" < "$REQ"
   ```

3. 临时 Unix 域套接字只接受指定账户，双方使用内核身份核对。目录 0710、套接字 0620，
   两账户应同属运营者主组。每阶段最多等待连接 180 秒，分别在人工确认前和确认后
   重新读取权威账本，仅返回请求绑定的单条 pending 记录。两端复核内容摘要和业务绑定。
   路径、账户、阶段、目录、请求或内容不符时停止。退出清理临时端点，不缓存记录。
   读取进程无密钥，读取完成不代表已签发。未签发时先查回执，不自动重试。
4. Web 继续验签、复核当前来源、人工审批。验收需分别记录两账户实测、待审卡可见、人工决定
   和接续次数。测试模拟的权限拒绝和同账户套接字不替代两账户生产验收。
