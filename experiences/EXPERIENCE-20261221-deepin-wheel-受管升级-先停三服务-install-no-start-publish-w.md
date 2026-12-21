---
title: Deepin wheel 受管升级：先停三服务→install --no-start→publish-wheel CAS→restart→verify_managed_release
scenario: 将 main 新版本（wheel 发行身份）受管升级到 Deepin 主机（wheel 布局 ~/.local/share/lfl）。已知：安装器拒绝在 LFL 进程运行时 stage（an LFL process is still running）；同版本不同字节被拒绝，故 main 前进后需先递增版本（新版本号 PR 合入）。
root_cause: ""
solution: |
  1) 版本递增 PR：pyproject/uv.lock/SERVICE_VERSION(web/routes.py)/README×2/CHANGELOG + A.5 清单；CI 全绿后受保护合并。
  2) 从合并后的 main commit 构建：scripts/build_committed_distribution.py --ref <sha> --out-dir <新目录> --node-modules <webui/node_modules>（detached clean worktree、离线；本机沙箱下若用 .venv/bin/python 会在 .git/r9-commit.lock 上 EPERM——改用系统 python3 -I 直接调用可成功）。
  3) scp wheel/install_linux.sh/provenance.json 到 ~/.local/state/lfl-managed-<ver>-<sha8>-<date>/ 并用 sha256sum 核对。
  4) systemctl --user stop lfl.service lfl-feishu.service lfl-learning.service（不先停会被安装器拒绝）。
  5) bash install_linux.sh --candidate <wheel> --expected-sha256 <sha> --no-start → .LFL-active-version 切到新版、.LFL-previous-version 保留旧版。
  6) ~/.local/share/lfl/releases/LFL-<ver>/venv/bin/python -m llm_loop.runtime.service_control publish-wheel --lfl-home <root> --data-dir <root>/data --expected-generation <N> → CAS 到 N+1。
  7) 同上 python -m llm_loop.runtime.service_control restart --data-dir <root>/data --target all --requester managed-wheel-cutover → 轮询 data/runtime/service-control-actions/svc-*.json 到 status=succeeded 且 verify_verdict=confirmed_ok（物理批量=web/feishu/learning；wecom 不在 target all 面内）。
  8) python3 ~/.local/share/lfl/audit/verify_managed_release.py --expected-host <host> --expected-version <ver> --expected-generation <gen> --expected-sha <sha> --receipt ~/.local/share/lfl/audit/managed-convergence-<ver>-gen<gen>-<date>.json → result=PASS。
  实测：2026-12-21 0.6.64 gen26 → 0.6.65 gen27，verify_managed_release.py result=PASS，web/feishu/learning live 0.6.65 confirmed_ok（wheel sha 9a2d5af7…）。
evidence: "Deepin /home/<user>/.local/share/lfl/audit/managed-convergence-0.6.65-gen27-20261221.json: result=PASS expected_generation=27 expected_version=0.6.65 expected_wheel_sha256=9a2d5af7e2252f3f1450157dadd3fb37a577586d3faf681ce99d425f72e1dfd5; service_control action svc-dacf9676b33045ca89dc84c91740d00b status=succeeded verify_verdict=confirmed_ok; API desired gen27 0.6.65 barriers=[]; /health ok 0.6.65 knowledge healthy."
tags: [deepin, managed-upgrade, wheel, service_control, verify_managed_release]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-12-21T13:06:48.069356+08:00"
updated_at: "2026-12-21T13:06:48.069356+08:00"
supersedes: [EXPERIENCE-20261107-deepin-wheel-布局-lfl-三服务重启-权威入口结构性-fail-closed-rest]
---