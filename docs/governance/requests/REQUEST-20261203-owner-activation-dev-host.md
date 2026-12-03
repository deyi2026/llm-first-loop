# REQUEST-20261203-owner-activation-dev-host

- 申请人: LFL Web 长会话（CI-OBSERVER-HANDOFF-20261203-361b769b 接续 Run，Goal GOAL-20261203-504b615f）
- 日期: 2026-12-03
- 请求类型: Owner 人工授权（独立 dev Host authority 激活）
- 状态: 待 Owner 审批；未批准前不激活、不使用、不自行代写配置

## 请求内容

为独立 dev Host 安装件补齐 activation 配置并激活：安装件位于
/Library/Application Support/LFL-HostIssuer/bin/dev_commit_host_authority.py
（root 属主，2026-12-02 20:25 更新，与当前源码 SHA256
3c308a9a5b4bf145f5b7b4f6411b86baad90b9cb8378ac6959812b4a7d731736 一致）。

## 已核实事实

- 安装件在位且为 root 属主；config/ 目录为空，缺
  {"schema": "lfl.dev_commit.activation.v1", "enabled": true, ...} 激活配置
  （dev_commit_host_authority.py 第 677 行校验点）。
- 激活配置目录为 root 属主，本会话无权且不应代写；本会话不自行激活、
  不自动审批、不伪造激活配置。
- 未发现既有 Owner 激活请求（docs/governance/requests/ 此前仅
  REQUEST-20261015-rule28-limited-web-only-canary.md 一件）。

## 用途（最窄）

仅为受管 --dev 提交路径提供 Host 授权入场。日常交付继续走普通 lane 的
scripts/r9_commit.sh + 独立 Reviewer + 完整 R9 + Host 合并签发；
本激活不扩大、不替代任何既有门禁。

## 安全边界

- 批准后由 Owner/宿主以 root 身份写入 config（内容以安装件校验口径为准）；
- 激活不改变 verify_receipt_request 人工签发闸、合并闸与发布闸；
- 未激活期间所有 dev 提交请求继续按 fail-closed HOLD 记账。
