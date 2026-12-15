# 定向运行回执：test_continuation_settle_endpoint（双树兼容验证）

- 时间：2026-12-14 22:5x–23:0x（宿主本地时区）
- 目的：验证 settle 非终态 HOLD 拒绝断言（reason_code 符号级绑定）在旧实现（main 基）与新实现（UI v4 中文 detail 映射）下均通过。
- 可复核性：同树重跑同命令即可复现；第二棵树为临时 detached worktree（运行后已清理，未触碰任何冻结候选）。`PY` 指主检出区 `.venv/bin/python`。

## 树 1：本候选树（base=18bb7a200f，head 含修复）
- 命令：`$PY -m pytest tests/unit/test_continuation_settle_endpoint.py -q`
- 结果：`3 passed in 0.47s`（第一轮 1.07s）
- 实现：旧实现（detail="not_final_hold" 英文机器文案）——新断言 reason_code 精确匹配 + detail 非空 → 绿。

## 树 2：UI v4 候选树（05cf5f8f29f326ae95ab29ec2a5ab4195d44534f，routes.py 含中文 detail 映射）
- 构建：`git worktree add <tmp> 05cf5f8f29... --detach` + 覆盖本文件
- 命令：同上
- 结果：`3 passed in 0.99s`（复验轮 1.06s）
- 实现：新实现（detail="仅终态 HOLD 可结清：请刷新列表确认条目当前状态"，routes.py `_settle_hints` 映射）——新断言同样通过。

## 失败复现背景（修复动机）
- 全量门禁两次独立红（/tmp/ci_gate.Q7tHbl、/tmp/ci_gate.CCpMmQ）：`FAILED tests/unit/test_continuation_settle_endpoint.py::test_settle_rejects_non_final_hold_409_no_write`（19599 passed, 1 failed），旧断言 `"not_final_hold" in detail` 锁死英文机器文案，与 V13 阶段2 routes 层中文指引映射冲突。
- 修复：断言改为 `reason_code == RC_CONTINUATION_ABSORB_NOT_ELIGIBLE`（符号级绑定实现常量，src/llm_loop/web/human_turn_queue.py:119）+ detail 非空（人类可读性）。409 / error=continuation_settle_conflict / 零写入断言不变，无安全语义降级。

## 本树 routes.py 409 body 的 reason_code 顶层透传（直接证据）

src/llm_loop/web/routes.py（本候选未修改该文件，以下为 base/main 现行代码）2723-2744 行：

```python
        reason = str(receipt.get("reason_code") or "")          # 2723
        if reason in {"yield_continuation_persist_uncertain", "yield_continuation_not_committed"}:
            status_code = 503
            error = "continuation_settle_unavailable"
        elif reason == "yield_continuation_missing":
            return UTF8JSONResponse(
                status_code=404,
                content={"error": "continuation_not_found", "detail": "接续项不存在"},
            )
        else:                                                    # 2732
            status_code = 409
            error = "continuation_settle_conflict"
        return UTF8JSONResponse(
            status_code=status_code,
            content={
                "error": error,
                "reason_code": reason,                           # 2739 顶层键=reason_code，透传 receipt.reason_code
                "queue_id": payload.queue_id,
                "state": str(receipt.get("status") or target.get("status") or ""),
                "detail": str(receipt.get("detail") or "")[:300],
            },
        )
```

即：非终态 HOLD（reason_code=yield_continuation_absorb_not_eligible）落入 else 分支 → 409 + error=continuation_settle_conflict + 顶层 reason_code 原样透传——与测试断言逐字段对应。
