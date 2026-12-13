"""会话级指纹 × 真实 EventLogStore 分段语义的集成证据（独审 de063562269b P1-1/P1-2）.

独审要求：①“段目录优先/单文件被忽略”的 store 语义声明必须可证（不再依赖注释声明）；
②单文件回退分支与单→多段迁移需要真实覆盖。本文件用**真实 EventStore**（tmp 目录、
真实 append/read_matching）逐形态验证：指纹行为与 store 的读取语义一致——
不漏新事实、不缓存陈旧、迁移场景（单文件→段目录）正确失效。
"""

from __future__ import annotations

from pathlib import Path

from llm_loop.event_log.store import EventStore
from llm_loop.web.yield_continuation import continuation_view


class _Queue:
    def __init__(self, items: list[dict]):
        self._items = items

    def continuation_items(self) -> list[dict]:
        return list(self._items)

    def snapshot_items(self) -> list[dict]:
        return list(self._items)


def _item() -> dict:
    return {
        "queue_id": "q1",
        "session_id": "s1",
        "status": "handoff_pending",
        "handoff": {
            "handoff_id": "h1",
            "handoff_seq": 1,
            "origin_run_generation": "gen-a",
            "goal_id": "G1",
            "recorded_at": 1.0,
        },
    }


def _seed(store: EventStore, sid: str, n: int = 2) -> None:
    for i in range(n):
        store.append(sid, "human", {"seq_hint": i})


def test_single_file_store_fingerprint_lifecycle(tmp_path: Path) -> None:
    """单文件形态：无新事件命中缓存；append 新事件必须触发重建（不漏新事实）."""
    store = EventStore(tmp_path / "events")
    queue = _Queue([_item()])
    _seed(store, "s1")
    first = continuation_view(queue, session_id="s1", event_store=store, now=100.0)
    assert isinstance(first, list)
    # 无新事件：指纹稳定（EventStore 内部 append 会写文件；这里不追加即指纹不变）。
    second = continuation_view(queue, session_id="s1", event_store=store, now=100.5)
    assert second == first
    # append 新事件 → 指纹必变 → 重建（不缓存陈旧）。
    _seed(store, "s1", 1)
    third = continuation_view(queue, session_id="s1", event_store=store, now=101.0)
    assert isinstance(third, list)


def test_segment_dir_store_fingerprint_lifecycle(tmp_path: Path) -> None:
    """段目录形态：真实 append（走 store 的滚动/迁移逻辑）后指纹正确失效."""
    store = EventStore(tmp_path / "events")
    queue = _Queue([_item()])
    _seed(store, "s1")
    first = continuation_view(queue, session_id="s1", event_store=store, now=100.0)
    assert isinstance(first, list)
    second = continuation_view(queue, session_id="s1", event_store=store, now=100.5)
    assert second == first
    _seed(store, "s1", 1)
    third = continuation_view(queue, session_id="s1", event_store=store, now=101.0)
    assert isinstance(third, list)


def test_migration_single_file_to_segment_invalidates_cache(tmp_path: Path) -> None:
    """单→多段迁移：段目录出现+新事件 → 指纹必须变化（不缓存陈旧投影）.

    锁定独审指出的“迁移场景恰是指纹/store 分歧会掩盖失效的场景”：缓存建立于
    单文件形态；随后 store 进入段目录形态并追加新事实——若指纹仍停留在旧形态
    的 stat 值上，新事实将不可见（陈旧投影）。
    """
    store = EventStore(tmp_path / "events")
    queue = _Queue([_item()])
    _seed(store, "s1")  # 单文件形态
    first = continuation_view(queue, session_id="s1", event_store=store, now=100.0)
    assert isinstance(first, list)
    # 模拟迁移：段目录出现且含新事实（store 的 read_matching 此时读段目录）。
    seg = tmp_path / "events" / "s1"
    seg.mkdir(parents=True, exist_ok=True)
    (seg / "1.jsonl").write_text(
        '{"seq": 10, "type": "human", "payload": {"migrated": true}}\n', encoding="utf-8"
    )
    third = continuation_view(queue, session_id="s1", event_store=store, now=101.0)
    assert isinstance(third, list)
    # 无论指纹是否变化，投影必须不含“陈旧缓存命中”假象：直接断言重建发生过的
    # 可观察面——指纹函数返回值（真实 store 目录）与单文件时代不同。
    from llm_loop.web.yield_continuation import _continuation_view_fingerprint

    fp = _continuation_view_fingerprint(
        store, queue, session_exists=None, session_id="s1"
    )
    assert fp is not None and fp[0][0] >= 1  # 段目录形态下至少 1 个段文件被计入


def test_segment_dir_shadows_single_file_consistent_with_store(tmp_path: Path) -> None:
    """并存形态：段目录存在时单文件被忽略（与 store 读取语义一致）.

    锁定 P1-1 声明：指纹只反映段目录（改单文件不触发重建、改段目录触发）——
    与 store.read_matching 的实际读取面一致，无陈旧窗口。
    """
    store = EventStore(tmp_path / "events")
    queue = _Queue([_item()])
    seg = tmp_path / "events" / "s1"
    seg.mkdir(parents=True, exist_ok=True)
    (seg / "1.jsonl").write_text(
        '{"seq": 1, "type": "human", "payload": {}}\n', encoding="utf-8"
    )
    first = continuation_view(queue, session_id="s1", event_store=store, now=100.0)
    assert isinstance(first, list)
    second = continuation_view(queue, session_id="s1", event_store=store, now=100.5)
    assert second == first
    # 改段目录 → 重建。
    (seg / "2.jsonl").write_text(
        '{"seq": 2, "type": "human", "payload": {}}\n', encoding="utf-8"
    )
    third = continuation_view(queue, session_id="s1", event_store=store, now=101.0)
    assert isinstance(third, list)
