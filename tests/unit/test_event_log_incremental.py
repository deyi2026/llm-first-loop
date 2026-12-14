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
    assert offsets and all(v[0] > 0 for v in offsets.values())  # [offset, head_sha]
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

def test_torn_tail_line_deferred_until_complete(tmp_path: Path) -> None:
    """R9 patch 7ea39e185f02 P2-1（撕裂行）：读与写竞态的残行不消费不推进——
    写者补完换行后下轮重读该行（绝不永久丢失）。"""
    sid = "s-torn"
    store = _store(tmp_path)
    _seed(store, sid)
    s1 = scan_yield_facts(store, sid)
    assert s1["status"] == "known"
    # 追加撕裂尾行（无换行）——真实写者竞态形态：合法事件 JSON 被截断。
    seg = store._dir / _segment_name(store, sid)
    full_text = None
    with open(seg, encoding="utf-8") as f:
        for line in f:
            if '"reason"' in line:
                full_text = line
    assert full_text, "seed 断言：append 的 run.end 行必须可检索"
    torn = full_text[: max(1, len(full_text) // 2)]
    with open(seg, "a", encoding="utf-8") as f:
        f.write(torn)
    s2 = scan_yield_facts(store, sid)
    assert s2 == s1  # 残行不解析、事实不变化
    assert all(
        v[0] < (store._dir / k).stat().st_size for k, v in _scan_offsets(store, sid).items()
    )  # offset 未越过撕裂残行
    # 写者补完（写出剩余半行）→ 下轮重读该完整合法行（offset 推进越过撕裂点）。
    with open(seg, "a", encoding="utf-8") as f:
        f.write(full_text[len(torn):])
    s3 = scan_yield_facts(store, sid)
    assert s3["status"] == "known"  # 补完行合法 → 不回退 unknown
    assert all(
        v[0] >= (store._dir / k).stat().st_size for k, v in _scan_offsets(store, sid).items()
    )  # 补完后 offset 覆盖至行尾（撕裂行被重读，绝不永久丢失）


def test_rebuilt_segment_anchor_mismatch_falls_back(tmp_path: Path) -> None:
    """R9 patch 7ea39e185f02 P2-2（同名段重建锚）：段删后同名重建但内容身份不同
    → 锚不匹配 → None 全量回退（绝不把重建字节区间冒充旧事实增量）。"""
    sid = "s-anchor"
    store = _store(tmp_path)
    _seed(store, sid)
    scan_yield_facts(store, sid)  # 建基线（offsets+段头锚）
    # 同名段删除重建为不同内容（size 恰好 ≥ 原 offset）。
    seg = store._dir / _segment_name(store, sid)
    old_size = seg.stat().st_size
    seg.write_text("x" * (old_size + 50), encoding="utf-8")
    assert store.read_after(sid, _last_offsets := _scan_offsets(store, sid), predicate=None) is None


def _segment_name(store: EventStore, sid: str) -> str:
    import os as os_mod

    return os_mod.path.basename(store._path(sid))


def _scan_offsets(store: EventStore, sid: str) -> dict:
    import llm_loop.web.yield_continuation as yc

    key = f"{getattr(store, '_dir', '')}:{sid}"
    return dict(yc._YIELD_SCAN_STATE.get(key, {}).get("offsets", {}))


def test_concurrent_double_check_discards_stale_delta(tmp_path: Path, monkeypatch) -> None:
    """R9 patch 7ea39e185f02 P1（并发单飞）：IO 期间对方已推进 offsets → 本线程
    放弃 delta 合并并返回当前缓存事实（不重复行、不并发 mutate/sort 崩溃）。"""
    sid = "s-double-check"
    store = _store(tmp_path)
    _seed(store, sid)
    s1 = scan_yield_facts(store, sid)
    assert len(s1["handoffs"]) == 1
    import llm_loop.web.yield_continuation as yc

    key = f"{getattr(store, '_dir', '')}:{sid}"
    state = yc._YIELD_SCAN_STATE[key]
    baseline = dict(state["offsets"])
    store.append(sid, "run.yield_handoff", {
        "schema": "run.yield_handoff/v1", "session_id": sid,
        "origin_run_generation": "g2", "handoff_id": "h2", "goal_id": "G1",
        "next_at": 2.0, "model_policy": {"status": "known", "model_label": "m"},
    })
    captured = {}

    def fake_read_after(session_id, offsets, *, predicate=None):
        captured["baseline"] = dict(offsets)
        if offsets == baseline:
            # 模拟：IO 返回了 delta，但在返回前「对方」已推进 state.offsets——
            # 对方合并形态用**真实现委托**（R9 patch 1362c219c62b P1：不得经
            # store 实例属性调 read_after——那会解析回 fake 自身=无限递归，
            # 被 scan 的 except 吞掉后走全量回退，被测分支从未真执行）。
            evs, offs, sk = EventStore.read_after(
                store, sid, offsets, predicate=yc._relevant
            )
            for ev in evs:
                yc._append_scan_event(state["facts"], ev)
            state["offsets"] = offs
            return evs, offs, sk
        return EventStore.read_after(store, sid, offsets, predicate=yc._relevant)

    monkeypatch.setattr(store, "read_after", fake_read_after)
    s2 = scan_yield_facts(store, sid)
    assert captured["baseline"] == baseline
    assert len(s2["handoffs"]) == 2  # 事实完整（对方已合并），无重复行
    ids = [r["payload"]["handoff_id"] for r in s2["handoffs"]]
    assert ids == ["h1", "h2"]
