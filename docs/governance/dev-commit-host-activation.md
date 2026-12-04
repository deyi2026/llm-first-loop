# LFL 受限开发提交：独立 Host 签发与启用手册（候选）

> **状态：隔离代码候选，未安装、未激活、未部署。** 必须先通过精确 SHA 独立 Reviewer、原版完整 R9、安全负测和 Owner 的单独 Host 安装授权。

## 1. 可信边界

默认 `bash scripts/r9_commit.sh "<message>"` 始终走原版完整 R9。显式 `--dev` 只允许 `feat/*` / `fix/*` 开发 Lane **本地提交**，不能签发 Reviewer、R9、PR、push、main、Release 或部署资格。

`--dev` 必须同时满足：独立 Host UID462（Mac `_lfl_dual_witness`）；安装在仓库外的 root-owned 冻结签发器；**专用** Ed25519 私钥（不得复用 premerge、Task Lease、Oracle）；root-owned 精确树审批；root-owned 激活配置；Host-owned 一次性消费账本。环境变量、模型声明、仓库内自签 JSON 都没有授权效力。缺任一条件一律拒绝。

## 2. 安装规范（须另行 Owner 批准，当前未执行）

| 固定路径前缀：`/Library/Application Support/LFL-HostIssuer/` | 所有者 / 权限 | 说明 |
| --- | --- | --- |
| `bin/dev_commit_host_authority.py` | root / 0644 | 冻结代码，Python `-I -S`，仅 root-owned Crypto site |
| `private/` | UID462 / 0700 | 与 premerge 隔离 |
| `private/dev-commit-ed25519.pem` | UID462 / 0600 | 独立签发私钥，禁止进入仓库 |
| `private/dev-commit-ed25519.pub.pem` | UID462 / 0600 | 独立验签公钥 |
| `private/dev-commit-ledger.jsonl` | UID462 / 0600 | `issued/consumed`，flock+fsync，不得清空 |
| `receipts/dev-commit/` | UID462 / 不可组写 | 签名 Grant，文件 0600 |
| `approvals/dev-commit/` | root / 0755 | root-owned Owner 精确审批 JSON（文件 0644，供 Host UID462 只读） |
| `config/dev-commit-enabled.json` | root / 0644 | **默认不存在**，人工审查后才能创建 |

仅由受信任的 Host UID462 运行一次 `keygen`，不得覆盖已有私钥/账本。启用配置的精确内容：

```json
{"schema":"lfl.dev_commit.activation.v1","enabled":true,"host_uid":462,"repo":"deyi2026/llm-first-loop"}
```

安装、激活、sudo 权限委派均须单独审批；不得配置通用 NOPASSWD shell/Python，也不得开放任意模型签名 API。现有 `/usr/bin/sudo -n -u _lfl_dual_witness` 若未配置**精确受限**的调用委派，会安全拒绝；不要绕过。

## 3. 单次开发提交操作

1. 在隔离 Lane 暂存精确文件，无未暂存修改或未跟踪文件，`origin/main` 与 Lane base 一致。`scripts/`、CI、钩子、`docs/governance/`、Goal 完成门禁等敏感文件不得使用 `--dev`。
2. Owner 确定精确提交消息及其 UTF-8 SHA256，使用**已安装** Host CLI 的只读 `inspect` 模式独立重算 repo/worktree/branch/HEAD/staged Tree/base/Goal/REQ/Lane/version/paths/message hash。`inspect` 不签发、不激活。
3. 经独立 OS 管理员认证，Owner 在 root-owned `approvals/dev-commit/<随机ID>.json` 中写入审批：`schema=lfl.dev_commit.approval.v1`、`approval_id`（16～64 字符随机且不重复）、`context`（与 Host inspect 输出**完全相同**）、`expires_at`（签发时刻之后且不超过 600 秒）。仓库或模型进程不得写入该文件。
4. 已安装 Host CLI `issue --approval-id ... --worktree ... --goal ... --req ... --base ... --message-sha256 ...` 独立验证审批与实时 Git/Lane，使用专用 Ed25519 签名并持久登记 `issued`，生成最长 300 秒有效的 Grant。根审批不能重复使用。
5. 在精确 staged 白名单下运行：

   ```bash
   R9_STAGED_ALLOW="$(git diff --cached --name-only)" \
     bash scripts/r9_commit.sh --dev \
       --goal "GOAL-..." --req "REQ-..." --base "<精确40位main SHA>" \
       --design "docs/design/<已批准设计>.md" \
       --grant-id "<Host签发的随机ID>" \
       "feat(r9): <明确开发切片消息>"
   ```

   脚本复用全局锁、staged 白名单、PROBE/fixture、R9 机检和安全扫描；然后真实运行增量 Ruff/Pyright/Pytest 并复核 Tree；通过固定安装路径的 Host `consume` 复验签名、过期、精确 Tree/Goal/Lane/消息、开发回执与消费账本，原子登记 `consumed` 后才 Git commit，并复核提交 tree/parent。失败后 Grant 可能已被消费，**不得重放**。
6. 开发回执**不是** Reviewer/R9/CI/发布凭证。正式合并和部署仍按原有独立 Reviewer → 完整 R9 → PR/CI → 受保护 main → main CI → 统一受管部署执行。

## 4. 负例、回滚与状态

必须验证：无安装/激活、伪造环境变量/审批/签名、私钥或账本权限错误、重复消费、过期、树/HEAD/base/Goal/REQ/Lane/消息漂移、跨 Lane 冲突、脏树、保护路径、增量失败/未知、`DRY_RUN` 假 PASS、`release_qualified=true`。单元测试使用临时 Ed25519 密钥与一次性 Git 仓，**不等于真实 Host UID/权限委派 E2E**。

回滚只由 root 管理员禁用或撤销 `config/dev-commit-enabled.json`，新 `--dev` 自动拒绝；保留审批、私钥与消费账本用于审计，不删除重建账本，不碰其他会话工作树。默认完整 R9 路径不变。

**当前未完成**：真实 Host 安装/激活/单次签发 E2E、独立 Reviewer、完整 R9、PR/CI/main、四服务部署、原生 Goal 全 REQ 验收；全部通过前不得宣称收口。


## 6. 已通过完整 R9 的本地提交接续（2026-12-03 候选，未安装/激活）

当独立运行的 canonical `ci_gate.sh` 已通过，而提交包装器不能消费其观察回执时，保留原独审、全量日志和精确候选，不因入口变化重复测试。**观察证据不是 Host 权限。** 新模式只允许独立 Owner 在核实原审查/测试来源、执行目录、完整结果、候选树及基线后，对原候选的一次本地提交作明确授权；不能证明历史执行与不可变候选的完整绑定时，不得据此签发发布资格。后续合并审查、Host merge receipt、队列机检、发布和部署的独立边界保持不变。

- 复用同一个独立 Host 安装目录、专用 local-commit Ed25519 密钥、审批目录、签名回执和一次性消费账本；签名域 `lfl.r9_resume.grant.v1` 与 `--dev` 隔离。不得复用 premerge/Task Lease 私钥，不创建新的协调 Agent 或账本。
- 必须先对本增量独立审查并完成必要的安全/质量验证，Owner 单独批准安装确切签发器及受信任的包装器。原冻结候选不得为了取得新入口而加入修复文件。可以从原 worktree 调用另一个已审且可信的包装器绝对路径；不得用未审脚本自授权。安装后由 root 创建 `config/r9-resume-enabled.json`，内容 `{"schema":"lfl.r9_resume.activation.v1","enabled":true,"host_uid":462,"repo":"deyi2026/llm-first-loop"}`。它不启用 `--dev`，缺失即 HOLD。
- `inspect`、`issue`、`consume` 使用相同的 `--recovery-evidence-sha256 <64位摘要>`。摘要指向 Owner 独立核验的完整证据包；仅模型生成的 PASS 文本或任意摘要不能授权。Host 重算原 worktree、main/HEAD、staged tree、完整变化路径及 Lane 版本；要求 HEAD=当前 main、Lane 为 verifying、路径完全相等、无其它 live Lane 真实重叠、无未暂存/未跟踪文件。对变化的 Git 对象及保护树闭包重算内容哈希。普通 `--dev` 仍拒绝保护路径；接续模式只允许已经精确核验并显式批准的单次候选。
- root-owned 审批文件使用 `schema=lfl.r9_resume.approval.v1`，其余 `approval_id/context/expires_at` 同 §3，另加 `evidence={"sha256":"<证据包摘要>","owner_verified":true,"release_qualified":false}`。Owner 必须实际核验原始证据后才能填写该声明，不能由模型或仓库自动生成。签发和消费仍为原一次性 ledger 事务，过期、撤销/配置缺失、重放、树/基线/路径/消息/版本/证据漂移一律拒绝。不得重放未知消费结果。
- 受管提交命令（变量均由 Owner/Host 核验，非任意输入）：

  ```sh
  R9_STAGED_ALLOW="$(git diff --cached --name-only)" \
    bash /path/to/verified/r9_commit.sh --resume-r9 \
      --goal "$GOAL" --req "$REQ" --base "$BASE" \
      --evidence-sha256 "$EVIDENCE_SHA256" --grant-id "$GRANT" "$MESSAGE"
  ```

  包装器仍执行精确 PROBE 机检、fixture 校验、WebUI 环境预检、暂存安全扫描、原 hooks 和发布 ref 前 tree/parent/main 检查。只在独立 Host 消费成功后提交；不会调用 `ci_gate.sh` 或 `dev_gate.sh`，不会写伪造的 R9 成功回执。输出 `[R9_RESUME_LOCAL_ONLY]`，不代表合并或发布通过。原双绿证据原样保留。

**回滚与验收**：root 删除/禁用独立接续激活配置，保留签名与消费历史；普通完整 R9、`--dev` 及合并授权保持原义。定向测试使用真实临时 Git、Ed25519 与测试专用 Host 替身，不代表生产 UID462 已签发。生产安装、实际 Owner 审批、消费、原候选提交及合并证据覆盖仍须实测。未来官方 R9 应在开始时冻结并记录不可变候选，减少历史观察证据人工核验；本增量不把历史观察升级为自动可信全量凭证。
