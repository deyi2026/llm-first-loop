"""EventLogStore.read_after 增量尾读（Owner 22:34 P0：Web 活跃态 CPU 治理）.

反例矩阵：追加幂等（增量=全量等价）；新段/轮转回退（size 缩短→None→全量）；损坏
增量行如实计数；predicate 过滤；跨进程/重启（新 store 实例空 offsets=全量建基线）；
scan_yield_facts 增量路径与全量等价且二次调用不重读（reads 计数）。
"""

from __future__ import annotations

from pathlib import Path

from llm_loop.event_log.store import EventStore
from llm_loop.web.yield_continuation import scan_yield_facts


def _store(tmp_path: Path) -> EventStore:
    return EventStore(tmp_path / "events")


def _seed(store: EventStore, sid: str) -> None:
    store.append(sid, "message.appended", {"role": "user"})
    store.append(sid, "run.yield_handoff", {
        "schema": "run.yield_handoff/v1", "session_id": sid,
        "origin_run_generation": "g1", "handoff_id": "h1", "goal_id": "G1",
        "next_at": 1.0, "model_policy": {"status": "known", "model_label": "m"},
    })
    store.append(sid, "run.end", {"reason": "yield_bounded_protection"})


def test_read_after_incremental_equivalent_to_full(tmp_path: Path) -> None:
    sid = "s-inc"
    store = _store(tmp_path)
    _seed(store, sid)
    full = store.read_matching(sid, None)
    events, offsets, skipped = store.read_after(sid, {}, predicate=None)
    assert skipped == 0
    assert [e.seq for e in events] == [e.seq for e in full]
    assert offsets and all(v > 0 for v in offsets.values())
    # 追加一条后：已知 offsets → 只解析增量（语义等价于全量）。
    store.append(sid, "run.yield_handoff", {
        "schema": "run.yield_handoff/v1", "session_id": sid,
        "origin_run_generation": "g2", "handoff_id": "h2", "goal_id": "G1",
        "next_at": 2.0, "model_policy": {"status": "known", "model_label": "m"},
    })
    events2, offsets2, skipped2 = store.read_after(sid, offsets, predicate=None)
    assert skipped2 == 0
    full2 = store.read_matching(sid, None)
    assert [e.seq for e in events2] == [e.seq for e in full2][len(full):]
    _ = offsets2


def test_read_after_segment_shrink_returns_none(tmp_path: Path) -> None:
    sid = "s-shrink"
    store = _store(tmp_path)
    _seed(store, sid)
    _, offsets, _ = store.read_after(sid, {}, predicate=None)
    # 模拟截断/轮转：段文件被缩短。
    seg = next(iter(offsets))
    path = store._dir / seg
    path.write_text(path.read_text(encoding="utf-8")[:40], encoding="utf-8")
    assert store.read_after(sid, offsets, predicate=None) is None  # fail-safe 全量回退


def test_read_after_counts_corrupt_delta(tmp_path: Path) -> None:
    sid = "s-corrupt"
    store = _store(tmp_path)
    _seed(store, sid)
    _, offsets, _ = store.read_after(sid, {}, predicate=None)
    seg = next(iter(offsets))
    with open(store._dir / seg, "a", encoding="utf-8") as f:
        f.write("{corrupt\n")
    _, _, skipped = store.read_after(sid, offsets, predicate=None)
    assert skipped == 1  # 增量损坏行如实计数（不伪造）


def test_fresh_store_instance_rebuilds_baseline(tmp_path: Path) -> None:
    """跨进程/重启（新实例空 offsets）：全量建基线后再增量——不丢事实。"""
    sid = "s-restart"
    store_a = _store(tmp_path)
    _seed(store_a, sid)
    s1 = scan_yield_facts(store_a, sid)
    assert s1["status"] == "known" and s1["handoffs"]
    store_b = EventStore(tmp_path / "events")  # 新实例=新状态（空 offsets）
    s2 = scan_yield_facts(store_b, sid)
    assert s2 == s1  # 全量重建等价
    store_b.append(sid, "run.end", {"reason": "done"})
    s3 = scan_yield_facts(store_b, sid)
    assert s3["run_ends"][-1]["payload"]["reason"] == "done"  # 增量吸收新事实


def test_scan_yield_facts_incremental_reads_bounded(tmp_path: Path, monkeypatch) -> None:
    """增量路径下二次调用不重读全量（reads 计数有界）——CPU 收益的直接断言。"""
    sid = "s-bounded"
    store = _store(tmp_path)
    _seed(store, sid)
    reads = {"n": 0}
    real_read_matching = store.read_matching

    def counting_read_matching(session_id, predicate=None):
        reads["n"] += 1
        return real_read_matching(session_id, predicate)

    monkeypatch.setattr(store, "read_matching", counting_read_matching)
    scan_yield_facts(store, sid)  # 首次：read_after 空 offsets（不走 read_matching）
    assert reads["n"] == 0
    store.append(sid, "run.end", {"reason": "done"})
    s2 = scan_yield_facts(store, sid)  # 二次：增量吸收（仍不走 read_matching）
    assert reads["n"] == 0
    assert s2["status"] == "known"
    assert s2["run_ends"][-1]["payload"]["reason"] == "done"

def test_delta_rows_persist_in_cached_facts(tmp_path: Path) -> None:
    """R9 patch 10b076e81ee8 P0 回归：delta 必须写回缓存 facts——offsets 推进后
    的下一次命中不得丢失已吸收的新事件（权威事实账本完整性）。"""
    sid = "s-delta-persist"
    store = _store(tmp_path)
    _seed(store, sid)
    s1 = scan_yield_facts(store, sid)
    assert len(s1["handoffs"]) == 1
    store.append(sid, "run.yield_handoff", {
        "schema": "run.yield_handoff/v1", "session_id": sid,
        "origin_run_generation": "g2", "handoff_id": "h2", "goal_id": "G1",
        "next_at": 2.0, "model_policy": {"status": "known", "model_label": "m"},
    })
    s2 = scan_yield_facts(store, sid)  # 增量吸收 h2
    assert len(s2["handoffs"]) == 2
    s3 = scan_yield_facts(store, sid)  # offsets 已推进的同指纹命中
    assert len(s3["handoffs"]) == 2, "P0：offsets 推进后命中不得丢失已吸收的 delta 行"
    assert [r["payload"]["handoff_id"] for r in s3["handoffs"]] == ["h1", "h2"]


def test_vanished_segments_with_offsets_fall_back(tmp_path: Path) -> None:
    """R9 patch 10b076e81ee8 P2-1 回归：offsets 非空而段全消失 → None（全量回退），
    绝不以空基线冒充「事实已清空」。"""
    sid = "s-vanish"
    store = _store(tmp_path)
    _seed(store, sid)
    _, offsets, _ = store.read_after(sid, {}, predicate=None)
    assert offsets
    import shutil
    shutil.rmtree(store._dir)
    assert store.read_after(sid, offsets, predicate=None) is None
