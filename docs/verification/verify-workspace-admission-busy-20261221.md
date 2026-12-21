# verify: 并发 new_session 的 workspace 准入误报 session_busy（T5 根治）

- 日期：2026-12-21
- 来源：`data/verification/closure-phase4-20261221/T5-session-busy-root-cause.md`（会话 92e0a995 根因定位）+ `data/verification/n3-be8d2942-live-20261221/report.md` §2 实机观测
- 范围：`src/llm_loop/core/loop/runner.py`、`src/llm_loop/web/routes.py`、`src/llm_loop/web/queue_recovery.py` 及对应测试
- 性质：代码修复 + 定向回归；**未部署**（gen 未变），实机复测待窗口

## 1. 现状（修复前）

`BackgroundRunner.start` 对 epoch-bound 调用（`expected_workspace_epoch is not None`）用
`workspace_guard.acquire(timeout=_WORKSPACE_ADMISSION_WAIT_S)`，原值为 **1.0 s**。等锁超时返回
`(None, None)`；`_stream_background` 把 `q is None && !resume` 统一映射为 SSE `session_busy`
（「该会话正在生成中」），`get_handle(sid)` 为 `{}` → 实机回执 `{"error":"session_busy",...,"status":{}}`。

实机 8 路并发 `new_session`（2026-12-21 07:59–08:10）：
- n=4 第二轮 3/4、n=8 第二轮 2/8 返回上述 `session_busy`；
- 同批 8 个新会话 `created_at` 间隔 0.19–1.10 s（46.748→47.110→47.391→47.998→48.292→48.478→48.720→49.815），
  即每个 `workspace_snapshot` 临界区（会话创建 + shared_current 写入）约 0.2–0.6 s，8 路排队 > 1.0 s；
- 失败请求都新建了独立 uuid4 会话且从未启动 run（`t5_repro_workspace_admission.py` 1.01 s 复现 `(None,None)` + `status:{}`）。

结论：**不是同会话在生成**，是 workspace transition guard 的 snapshot 排队超过 1.0 s 预算后
被误报成 session_busy。

## 2. 改动

1. `runner.py`
   - `_WORKSPACE_ADMISSION_WAIT_S`: 1.0 → **10.0**（与 `SessionLifecycle.workspace_transition`
     的 `acquire(timeout=10.0)` 对齐；snapshot 排队是设计内串行，不应在 1 s 处截断）。
   - 新增 `WorkspaceAdmissionBusyError`：epoch-bound 准入等锁耗尽预算时 `raise`（不再返回
     `(None, None)` 混入 session_busy 语义）；unbound 调用（`expected_workspace_epoch is None`）
     仍 fail-fast `acquire(blocking=False)` → `(None, None)`，语义不变。
   - `start()` docstring 与 `__all__` 同步。
2. `routes.py` `_stream_background`
   - 捕获 `WorkspaceAdmissionBusyError` → SSE `{"error": "workspace_busy", "detail": ...}`（不再
     误报 `session_busy`）。
3. `queue_recovery.py`
   - 捕获 `WorkspaceAdmissionBusyError` → 回滚 claimed 条目留队（同 `WorkspaceChangedError` 语义：
     环境级占用，不计入目标失败退避 / A05 语义分离）。
4. 测试
   - `tests/unit/test_runner_workspace_admission.py`：
     - `test_epoch_bound_wait_is_bounded_and_fail_closed` 改为断言 `WorkspaceAdmissionBusyError`（仍 fail-closed、无 run 启动）；
     - 新增 `test_epoch_bound_burst_outlives_former_one_second_contention_budget`：guard 被持 1.2 s（> 旧 1.0 s 预算）时 8 路并发 epoch-bound 准入全部成功（旧实现全部 `(None, None)`）。
   - `tests/web/test_stream_endpoint.py`：新增 `test_chat_stream_workspace_admission_busy_is_not_session_busy`（SSE `workspace_busy`，不含「正在生成中」）。
   - `tests/web/test_queue_recovery.py`：新增 `test_workspace_admission_busy_rolls_back_without_fail_streak`（回滚留队、无失败退避）。

## 3. 验证回执（本 lane 工作树，HEAD=`fix/workspace-admission-busy-20261221`）

- `pytest -q tests/unit/test_runner_workspace_admission.py` → **6 passed**（1.33 s）
- `pytest -q tests/web/test_stream_endpoint.py tests/web/test_queue_recovery.py` → **73 passed**（2.98 s）
- `pytest -q tests/unit/test_runner_background.py tests/web/test_session_concurrency.py tests/web/test_chat_queue.py` → **76 passed**（13.79 s）
- `pytest -q tests/unit/test_factory.py tests/unit/test_plan_dispatch.py tests/web/test_super_agent_concurrency.py tests/web/test_api.py` → **126 passed**（6.95 s）
- `ruff check` 改动 6 文件 → **All checks passed!**

## 4. 边界（如实）

- 本 lane 只改代码与测试，**未部署**（desired/live generation 未动）；实机 8 路并发 new_session
  复测与 ① 空闲窗口采样需在发布后进行。
- 未改 `workspace_snapshot` 临界区本身的持锁时长（0.2–0.6 s/请求）——本次只把准入等待预算
  与「超时语义」修正；持锁优化属另一问题（未开工）。
- 未改前端对 `workspace_busy` 的专门提示（当前落入通用错误分支，显示 detail + 重试按钮）。
