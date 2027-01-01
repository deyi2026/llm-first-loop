# 并发回执最小 schema（v1）

```json
{
  "schema": "lfl.concurrency.receipt.v1",
  "run_id": "required",
  "cell_id": "required-or-null",
  "config": {
    "workers": 1,
    "per_worker_concurrency": 1,
    "global_interval_ms": null,
    "queue_limit": null,
    "timeout_ms": null,
    "retry_max": 0,
    "budget": {"tokens": null, "orders": null, "actions": null, "wall_clock_s": null}
  },
  "observed": {
    "started_at": null,
    "ended_at": null,
    "in_flight_peak": 0,
    "throughput_per_min": null,
    "latency_ms_p50": null,
    "latency_ms_p95": null,
    "success_rate": null,
    "error_classes": {},
    "retry_count": 0,
    "duplicate_count": 0,
    "queue_depth_peak": 0
  },
  "terminal": {
    "dispatched": 0,
    "completed": 0,
    "failed": 0,
    "cancelled": 0,
    "in_flight": 0,
    "closed": true
  },
  "budget": {
    "reserved": null,
    "consumed": null,
    "remaining": null,
    "cache_hits": null
  },
  "artifacts": [{"path": "required", "sha256": "required"}],
  "warnings": [],
  "unverified": []
}
```

必填语义：
- `terminal.closed` 必须由 `dispatched == completed + failed + cancelled + in_flight` **且 `in_flight == 0`** 计算，不能手填；上面的全零示例因此为 `true`。
- `budget` 缺失记 `null`，不能记 0。
- `artifacts` 只列真实落盘产物；没有就空数组。注意：本 `receipt.v1` 允许 `artifacts: []`，但 `cell_control.build_terminal_receipt` 生成的 `terminal_receipt.v1` 要求至少一个真实产物。W7c plan-only 预检使用独立的 `w7c_offline_preflight_receipt.v1`，`artifacts` 为空且 `synthetic=true`，不是真实回执。
- `unverified` 列出未核项（如 provider 版本、缓存命中、跨会话回执）。
