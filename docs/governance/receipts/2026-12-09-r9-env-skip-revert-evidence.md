# R9 环境 skip 撤销留档（Owner 2026-12-09 22:58 指令）

## 结论
不以 skip 安全测试解决环境：撤销本会话自行添加的 3 项环境 skipif，原测试保持原样；
本档按正式入口保全被撤销修改的精确 diff 与已有测试证据。

## 被撤销内容（均出自 commit 3d8d69640，仅 import+skipif，原测试函数体零触碰）
- tests/env_channel.py：+28（_probe_world_writable_test_ancestor / world_writable_test_ancestor 谓词 + reset_caches 注册）
- tests/unit/test_host_task_lease_issuer.py：+7（import + 1 处 skipif）
- tests/unit/test_linux_polkit_probe.py：+14（import + 2 处 skipif）
精确 diff：`2026-12-09-r9-env-skip-diff-3d8d69640.diff`
（sha256 d47b3bdfde66903431b6bbabfdea5fa1b07a06ae53ee929a79a131b8357e185a，107 行）

## 属主与无其他写入核查（撤销前实测）
- 3 文件修改全部由本会话 4d443578 于 2026-12-09 编辑，随 commit 3d8d69640（parent 97647a177）入库
- 撤销前 lane worktree `git status --porcelain` = 0 行（无其他未提交写入）
- 该 commit 范围恰 5 files（2 真实修复 + 3 环境 skip），与声明一致

## 已有测试证据（旧树 3d8d69640，树撤销后仅作历史证据，不冒充新候选）
- job-01d2e2fd420f4630b47d：ci_gate exit=0（2026-12-09 22:28–22:55；18446 passed / 208 skipped / 3 xfail；skipif 于 /tmp 1777 probe 副本通道生效）
- review_admission subagent_e141b32113b5：qualification=PASS，scope=tree，
  candidate_sha256=e7e238a3e1c9b59d234f1c209fe9a5b3f83eb9996ce9d496da81899e60c8b93e（绑定 3d8d69640 树）

## 被否决原因（反证保留，不删除）
R9 probe 副本通道（D-B2-09）在 darwin 将测试树置于隔离 HOME（/tmp 1777 祖先链），
使「祖先链不可他写」类安全前提结构性失效。skipif 如实标注了环境差异，但 Owner 判定：
正确解法是让安全信任测试在真实非 world-writable 祖先下全量运行，而不是用 skip 适配环境。

## 正确替代（祖先链 2026-12-09 23:06 实测）
- ~ = drwxr-x---（750）；~/Project、llm-first-loop-mirror、.worktrees、
  .worktrees/v13-p012-shadow-contract-20261206 均 drwxr-xr-x（755）
- 整条祖先链无 group/other 写位 → 同仓隔离 worktree 置于 .worktrees/ 下时
  world_writable_test_ancestor() 判定 False，private trust anchor / rootless receipt
  断言可全量真实运行（canonical venv；PATH 含 /opt/homebrew/bin 与 sbin；不降断言）
- 禁止：在 /tmp 1777 祖先下的 repo 拷贝副本运行安全信任测试

## pair4 第二个误报
按 Owner 指令保留反证、不虚构通过；该误报未解决的事实随原计划（81755a80，本会话不可读，
由原 owner 持有）在交接时由原 owner 核定新候选实际义务。

## 交接（2026-12-09 23:1x）
lane-7c2cfa52 CAS 返工 verifying→active 后，原 owner d1fee8e0 以其有效 lease
（lease-672287fdd87d3ef779ff4ec026c94c9c，至 2026-12-10 01:19:19+08）受管提交：
仅两项真实 P1 修复（src/llm_loop/web/coordinator_ci.py、tests/web/test_v13_ci_reconciliation_wiring.py），
fix(r9) 前缀；不走 r9gate_v13fix.sh、不重放 index 权限请求、不绕过 Host。
