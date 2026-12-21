# verify: premerge_host_snapshot_issuer operator_confirm TTY 修复

- 时间：2026-12-21（Asia/Shanghai）
- 范围：`scripts/premerge_host_snapshot_issuer.py` `operator_confirm` + `tests/unit/test_premerge_host_snapshot_issuer.py`

## 根因

旧实现：`with open("/dev/tty", "r+", encoding="utf-8") as tty:` 同时读写控制终端。
macOS 上 `/dev/tty` 不可 seek，CPython 3.13 构造缓冲 `r+` 流时抛
`io.UnsupportedOperation: File or stream is not seekable`（`OSError` 子类），
被 `except OSError` 包成 `operator_confirmation_unavailable` → 即使存在真实控制终端，
`issue-verify-receipt-resume` 的确认步骤也必 HOLD。

## 修复

拆为独立只读 reader 与只写 writer 两次打开 `/dev/tty`：
facts/提示写向 writer，`reply` 从 reader 读取。stdin 继续承载请求本体；
`APPROVE <sha12>` 精确匹配与 `operator_confirmation_unavailable` 归一化保持不变。

## 验证（已执行）

- `PYTHONPATH=src <main-venv>/bin/python -m pytest -q tests/unit/test_premerge_host_snapshot_issuer.py -x`：**32 passed**
- `pytest -q tests/unit/test_premerge_host_snapshot_issuer.py -k operator_confirm`：**1 passed**
- `ruff check scripts/premerge_host_snapshot_issuer.py tests/unit/test_premerge_host_snapshot_issuer.py`：**All checks passed**
- 真实 PTY 隔离复现（同解释器，stdin 重定向 `/dev/null` 模拟 `< request.json`）：
  旧版 `r+` 复现 `operator_confirmation_unavailable`；修复版打印提示并接受
  `APPROVE <sha12>`，exit 0。

## 未做 / 边界

- 未修改已安装的 `/Library/Application Support/LFL-HostIssuer/bin/issuer.py`
  （安装需 Owner root，另行动作；本提交只修仓库源）。
- 未远端发布、未部署。

## 合并证据

独立 merge Reviewer / verify_ref / 官方 R9 / 合并后 main SHA 见
`docs/governance/receipts/` 合并回执。
