# Gen497 部署验收与 V13 Host 安装收口报告（2026-12-10 09:3x，会话 c01dbd22）

## 一、已验收（全部工具回执）
1. 四服务健康：web(wem pid=1241)/feishu(pid=97320)/wecom(pid=96700)/learning(pid=96878) 全部 succeeded Gen497，verify=confirmed_ok，git_head=7cb04cfe4fe4；service_control status full 复核一致，无 convergence lagging。
2. V13 端点正反例（Gen497 引擎真实产出）：GET /api/v1/task-center/goals/{id}/recovery-projection → HTTP 503 {"detail":"recovery_projection_disabled"}——正例=shadow 模式 fail-closed 正确报告；反例=无未授权激活（无 200 投影数据）。
3. UI：webui artifact 绑定 Gen497（webui_artifact_sha256=bf4f114e…，dist source 01eb0c65…）；面板加载正常（截图 vision a4b59151…，v0.6.63-dev.212 已连接无异常）；V13RecoveryProjectionPanel 组件测试与 webui 门在 R9 全量（18453 passed）中全过。
4. 任务接续：本会话跨 Gen496→497 连续执行（当前全部工具回执由 Gen497 产出），即真实任务接续 live 证据。
5. 根目录 3 项 lane guard 增量（M lane_main_write_guard.py/execute_command.py/test_lane_main_write_guard.py）未触碰 ✓。

## 二、V13 Host 安装——获准但沙盒不可达，需 Owner 终端执行
- 审批：host_access_request ESC-20261210-ea5a8051 已获批准（grant=7584ae612a1253951b92f0a7，单次）。
- 执行结果：grant 消费但命令失败——沙盒内 sudo 为 setuid，`/usr/bin/sudo: Operation not permitted`（host-grant 只放开目标文件写，不解除 setuid 执行限制）。零部分写入已核验（安装目录无变化，旧版 c7993e61 仍在）。
- Owner 需在真实管理员终端执行（bootstrap §2.2 本要求管理员手做）：
  1) `sudo cp -p /Library/LFL-TaskHostIssuer/bin/task_lease_issuer.py /Library/LFL-TaskHostIssuer/bin/task_lease_issuer.py.pre-v13-7cb04cfe`
  2) `sudo install -m 0555 -o root -g wheel ~/Project/llm-first-loop-mirror/.releases/7cb04cfe4fe43852236d6296afe89685c460e7a2/scripts/host_task_lease_issuer.py /Library/LFL-TaskHostIssuer/bin/task_lease_issuer.py`
  3) `shasum -a 256 /Library/LFL-TaskHostIssuer/bin/task_lease_issuer.py`（须 ==2091e0735030dee935f27ce7e8a72ceb40ed11df3b997efcf3839fea790d6768，不一致 HOLD）
  4) `sudo "/Library/Application Support/LFL-DualAgent/python/bin/python3.13" -I -S /Library/LFL-TaskHostIssuer/bin/task_lease_issuer.py --mode init-lane-gitconfig`（预期 ALREADY_INITIALIZED）
  执行后 Agent 用只读命令复核 SHA/权限/信任链不动。

## 三、V13 激活缺项（明确具体，非笼统"已生效"）
当前 V13 为 **shadow 部署**：代码+测试已合并部署，功能门全部关闭，未激活。
1. issuer 安装更新（见二）——解锁 V13 Host 签发面（renew-v13/recovery-v13 CLI）。
2. 6 个功能开关均为纯代码常量（无 env/factory/配置覆盖机制，已核）：V13_WAKE_ELIGIBILITY_ENABLED、V13_CI_RECONCILIATION_ENABLED、V13_PUSH_PREFLIGHT_ENABLED、V13_TASK_CENTER_RECOVERY_ENABLED、V13_NARROW_REREVIEW_ENABLED、V13_RISK_PLAN_ENABLED（全 False）。生产激活唯一合规通道=逐开关正式 PR 翻转默认值（建议按风险分批：先只读投影类，后行为类），走完整独审/R9。
3. 生产 Task Lease 签发（approval 文件 UID462 0600 + OS 管理员 issue）为 Owner 决策层动作。

## 四、Goals 结算——需受管迁移授权
- GOAL-20261209-593475cd（结清入口）与 GOAL-20261206-5f9fcaa8（V13 P0-1/2）checkpoint 被拒 reason_code=cross_session_approval_unverified（owner=4d443578/d1fee8e0 失效会话）。程序闸不接受参数式跨会话写；需 Owner 在面板走 Goal 迁移/授权后由任一会话结算。
- 审批专项 GOAL-20261207-6546fb4f 真实阻塞已解除：XP0-T5（TASK-6546fb4f-005）此前因 host_verify_issuer.py 被 V13 lane 占用而 blocked；V13 已合并 main，现可基于 7cb04cfe rebase 落地 Host 接线（owner=2c0393c3 会话推进）。
