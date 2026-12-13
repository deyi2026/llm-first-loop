"""continuation_view 一次扫描 + 指纹缓存（Owner 2026-12-12 14:15 队列接口 8s 修复）.

反例矩阵：合并扫描与逐条路径结果等价；同指纹 TTL 内毫秒级复用（读次数不增）；
事件流追加 → 指纹变化 → 重建（不漏新事实）；指纹不可得 → fail-open 不缓存；
session_id=None 全量投影不缓存（保留逐条路径）。
"""

from __future__ import annotations

from pathlib import Path

from llm_loop.web.yield_continuation import continuation_view


class FakeEventStore:
    """最小事件面：enabled/exists/read_matching/last_read_skipped/_dir。"""

    def __init__(self, directory: Path | None):
        self._dir = directory
        self.enabled = True
        self.reads = 0
        self.last_read_skipped = 0

    def exists(self, session_id: str) -> bool:
        return True

    def read_matching(self, session_id: str, predicate):  # noqa: ANN001
        self.reads += 1
        return []

    def read(self, session_id: str):
        self.reads += 1
        return []


class FakeQueue:
    """continuation_items 直接给定；snapshot_items 供指纹摘要。"""

    def __init__(self, items: list[dict]):
        self._items = items

    def continuation_items(self) -> list[dict]:
        return list(self._items)

    def snapshot_items(self) -> list[dict]:
        return list(self._items)


def _item(handoff_seq: int, attached: bool = False) -> dict:
    facts = {
        "handoff_id": f"h{handoff_seq}",
        "handoff_seq": handoff_seq,
        "origin_run_generation": "gen-a",
        "goal_id": "G1",
        "model_policy": {"status": "known", "model_label": "m1"},
        "recorded_at": 1.0,
    }
    item = {
        "queue_id": f"q{handoff_seq}",
        "session_id": "s1",
        "status": "handoff_pending",
        "handoff": facts,
    }
    if attached:
        item["handoff_attached"] = True
    return item


def _touch_segment(directory: Path, name: str) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("{}\n", encoding="utf-8")


def test_cache_hit_reuses_without_rescan(tmp_path: Path) -> None:
    directory = tmp_path / "events"
    _touch_segment(directory, "s1/1.jsonl")
    store = FakeEventStore(directory)
    queue = FakeQueue([_item(1)])
    first = continuation_view(queue, session_id="s1", event_store=store, now=100.0)
    assert store.reads == 1
    second = continuation_view(queue, session_id="s1", event_store=store, now=100.5)
    assert store.reads == 1  # 同指纹：复用，不重扫
    assert first == second


def test_cache_hit_across_ttl_when_fingerprint_unchanged(tmp_path: Path) -> None:
    """Owner 21:07 验收反馈回归：指纹不变时跨 TTL 也命中（TTL 只管逐出，不管命中）。"""
    directory = tmp_path / "events"
    _touch_segment(directory, "s1/1.jsonl")
    store = FakeEventStore(directory)
    queue = FakeQueue([_item(1)])
    continuation_view(queue, session_id="s1", event_store=store, now=100.0)
    assert store.reads == 1
    # 1000s 后（远超旧 2s TTL）同一指纹请求：仍复用，不重扫（旧实现在此全量重建）。
    third = continuation_view(queue, session_id="s1", event_store=store, now=1100.0)
    assert store.reads == 1
    assert isinstance(third, list) and third  # 事实未变，投影直接复用


def test_hit_recomputes_wait_remaining_at_current_time(tmp_path: Path) -> None:
    """R9 patch cf8c73a674e2 P2-2：TTL-free 命中必须按当前时刻重算时间派生字段。"""
    directory = tmp_path / "events"
    _touch_segment(directory, "s1/1.jsonl")
    store = FakeEventStore(directory)
    item = _item(1)
    item["recheck_at"] = 150.0  # wake_at=150：now=100 → 余 50；now=140 → 余 10
    queue = FakeQueue([item])
    first = continuation_view(queue, session_id="s1", event_store=store, now=100.0)
    row = first[0]
    assert row["wait_remaining_s"] == 50.0
    second = continuation_view(queue, session_id="s1", event_store=store, now=140.0)
    assert store.reads == 1  # 命中，不重扫
    assert second[0]["wait_remaining_s"] == 10.0  # 按当前 ts 重算（不陈旧）
    # 缓存内的行不被命中路径污染（重算发生在深拷贝上）：
    assert continuation_view(queue, session_id="s1", event_store=store, now=100.0)[0][
        "wait_remaining_s"
    ] == 50.0


def test_empty_event_directory_is_not_cached(tmp_path: Path) -> None:
    """R9 patch cf8c73a674e2 P2-3：空段目录返回 None 不缓存（退化指纹 (0,0,0) 防线）。"""
    directory = tmp_path / "events"
    directory.mkdir(parents=True, exist_ok=True)  # 存在但无任何 .jsonl 段
    store = FakeEventStore(directory)
    queue = FakeQueue([_item(1)])
    continuation_view(queue, session_id="s1", event_store=store, now=100.0)
    assert store.reads == 1  # 指纹 None → 走原路径重建
    continuation_view(queue, session_id="s1", event_store=store, now=100.5)
    assert store.reads == 2  # 依旧不缓存（永不以退化指纹冒充有效）


def test_event_append_invalidates_cache(tmp_path: Path) -> None:
    directory = tmp_path / "events"
    _touch_segment(directory, "s1/1.jsonl")
    store = FakeEventStore(directory)
    queue = FakeQueue([_item(1)])
    continuation_view(queue, session_id="s1", event_store=store, now=100.0)
    assert store.reads == 1
    _touch_segment(directory, "s1/2.jsonl")  # 事件追加 → 指纹变化
    continuation_view(queue, session_id="s1", event_store=store, now=101.0)
    assert store.reads == 2  # 指纹失效 → 一次重建（不漏新事实）
    # 同指纹跨 TTL 不再触发重建（正确性锚是指纹）；队列摘要变化仍会重建。
    continuation_view(queue, session_id="s1", event_store=store, now=200.0)
    assert store.reads == 2


def test_queue_change_invalidates_cache(tmp_path: Path) -> None:
    directory = tmp_path / "events"
    _touch_segment(directory, "s1/1.jsonl")
    store = FakeEventStore(directory)
    queue = FakeQueue([_item(1)])
    continuation_view(queue, session_id="s1", event_store=store, now=100.0)
    queue2 = FakeQueue([_item(1), _item(2)])  # 接续项变化 → hq 指纹变化
    continuation_view(queue2, session_id="s1", event_store=store, now=100.5)
    assert store.reads == 2


def test_merged_scan_equivalent_to_legacy_path(tmp_path: Path) -> None:
    """合并扫描（session 给定）与逐条路径（session=None）对同一 item 的行等价。"""
    directory = tmp_path / "events"
    _touch_segment(directory, "s1/1.jsonl")
    store = FakeEventStore(directory)
    item = _item(1)
    queue = FakeQueue([item])
    merged = continuation_view(queue, session_id="s1", event_store=store, now=100.0)
    store2 = FakeEventStore(directory)
    legacy = continuation_view(queue, session_id=None, event_store=store2, now=100.0)
    assert len(merged) == len(legacy) == 1
    # 关键投影字段一致（unknown_fields 之外逐键比较）。
    m_row, l_row = merged[0], legacy[0]
    assert m_row["handoff_seq"] == l_row["handoff_seq"]
    assert m_row["state"] == l_row["state"]
    assert m_row["budget"] == l_row["budget"]
    assert m_row["recovery"] == l_row["recovery"]
    assert m_row["model_policy_status"] == l_row["model_policy_status"]


def test_fingerprint_failure_fails_open(tmp_path: Path) -> None:
    """event_store 无 _dir → 指纹不可得 → 不缓存（每次真实扫描，正确性优先）。"""
    store = FakeEventStore(None)
    queue = FakeQueue([_item(1)])
    continuation_view(queue, session_id="s1", event_store=store, now=100.0)
    assert store.reads == 1
    continuation_view(queue, session_id="s1", event_store=store, now=100.2)
    assert store.reads == 2  # 无缓存：每次重建（fail-open）


def test_full_projection_not_cached(tmp_path: Path) -> None:
    directory = tmp_path / "events"
    _touch_segment(directory, "s1/1.jsonl")
    store = FakeEventStore(directory)
    queue = FakeQueue([_item(1)])
    continuation_view(queue, session_id=None, event_store=store, now=100.0)
    assert store.reads == 1
    continuation_view(queue, session_id=None, event_store=store, now=100.2)
    assert store.reads == 2  # session_id=None 全量投影：保留逐条路径，不缓存


def test_scan_unknown_degrades_attached_to_unknown(tmp_path: Path) -> None:
    """事件流不可读（skipped lines）→ attached 如实降级 unknown（不虚构）。"""
    directory = tmp_path / "events"
    _touch_segment(directory, "s1/1.jsonl")
    store = FakeEventStore(directory)
    store.last_read_skipped = 3  # 模拟损坏行
    queue = FakeQueue([_item(1)])
    rows = continuation_view(queue, session_id="s1", event_store=store, now=100.0)
    assert rows and rows[0]["recovery"]["attached"] == "unknown"
