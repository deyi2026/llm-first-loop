"""Small, revision-keyed projections of selected events for Web display.

Sealed event segments are reused even when an active segment grows. Only
matching events are decoded/retained; canonical event files remain untouched.
"""
from __future__ import annotations

import os
import threading
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import replace

from llm_loop.event_log.model import (
    EVENT_EXTERNAL_EXECUTION_CANCEL_REQUESTED,
    EVENT_EXTERNAL_EXECUTION_LAUNCHED,
    EVENT_EXTERNAL_EXECUTION_TERMINAL,
    EVENT_SUBAGENT_GENERATION_RELEASED,
    EVENT_SUBAGENT_GENERATION_STARTED,
    EVENT_SUBAGENT_LINKED,
    EVENT_SUBAGENT_RESULT_AVAILABLE,
    EVENT_SUBAGENT_TERMINAL,
    Event,
    serialize_event,
)

_TYPES = frozenset({
    "request.usage", "provider.transport.opened",
    "provider.transport.settled", "provider.transport.orphaned",
})
_Stamp = tuple[int, int, int, int, int]
_Entry = tuple[_Stamp, int, tuple[Event, ...]]


def _stamp(st: os.stat_result) -> _Stamp:
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


class SegmentEventProjection:
    """Bounded segment cache; caller verifies the whole source layout."""

    _types: frozenset[str] = frozenset()
    _markers: tuple[str, ...] = ()

    def __init__(self, max_segments: int = 128, max_bytes: int = 2 * 1024 * 1024) -> None:
        self._cache: OrderedDict[tuple[str, str], _Entry] = OrderedDict()
        self._lock = threading.Lock()
        self._max_segments = max_segments
        self._max_bytes = max_bytes
        self._bytes = 0

    @classmethod
    def includes(cls, event_type: str) -> bool:
        return event_type in cls._types

    @classmethod
    def accepts(cls, event: Event) -> bool:
        return cls.includes(event.type)

    @classmethod
    def project(cls, event: Event) -> Event:
        return event

    @classmethod
    def retained_size(cls, event: Event, raw: str) -> int:
        return len(raw.encode("utf-8"))

    def invalidate(self, session_id: str) -> None:
        with self._lock:
            for key in list(self._cache):
                if key[0] == session_id:
                    self._bytes -= self._cache.pop(key)[1]

    def read(
        self, session_id: str, paths: list[str], parse: Callable[[str], Event | None],
    ) -> list[Event]:
        result: list[Event] = []
        for path in paths:
            result.extend(self._segment(session_id, path, parse))
        return sorted(result, key=lambda event: event.seq)

    def _segment(
        self, session_id: str, path: str, parse: Callable[[str], Event | None],
    ) -> tuple[Event, ...]:
        key = (session_id, path)
        before = _stamp(os.stat(path))
        with self._lock:
            entry = self._cache.get(key)
            if entry is not None and entry[0] == before:
                self._cache.move_to_end(key)
                return entry[2]
        events, retained = self._scan(path, before, parse)
        with self._lock:
            previous = self._cache.pop(key, None)
            if previous is not None:
                self._bytes -= previous[1]
            if retained <= self._max_bytes:
                self._cache[key] = (before, retained, events)
                self._bytes += retained
                while len(self._cache) > self._max_segments or self._bytes > self._max_bytes:
                    self._bytes -= self._cache.popitem(last=False)[1][1]
        return events

    @classmethod
    def _scan(
        cls, path: str, before: _Stamp, parse: Callable[[str], Event | None],
    ) -> tuple[tuple[Event, ...], int]:
        events: list[Event] = []
        retained = 0
        with open(path, encoding="utf-8") as source:
            if _stamp(os.fstat(source.fileno())) != before:
                raise OSError("projection source changed before read")
            for raw in source:
                # ASCII event types may be literal or Unicode-escaped in valid JSON.
                # False positives are parsed and discarded; no matching event is lost.
                if "\\u" not in raw and not any(marker in raw for marker in cls._markers):
                    continue
                event = parse(raw.strip())
                if event is not None and cls.accepts(event):
                    projected = cls.project(event)
                    events.append(projected)
                    retained += cls.retained_size(projected, raw)
            if _stamp(os.fstat(source.fileno())) != before:
                raise OSError("projection source changed during read")
        return tuple(events), retained


class UsageEventProjection(SegmentEventProjection):
    """Accounting-only Web display projection."""

    _types = _TYPES
    _markers = tuple(sorted(_TYPES))


class SettlementEventProjection(SegmentEventProjection):
    """Only parent subagent_result receipts and WAL commits, for display."""

    _types = frozenset({"message.appended", "tool.execution.receipt_committed"})
    _markers = ("subagent_result",)

    @classmethod
    def accepts(cls, event: Event) -> bool:
        return (cls.includes(event.type) and isinstance(event.payload, dict)
                and event.payload.get("tool_name") == "subagent_result")

    @classmethod
    def project(cls, event: Event) -> Event:
        # The display settlement fold consumes only binding identity and call order.
        payload = event.payload
        compact = {key: payload[key] for key in ("tool_name", "tool_call_id") if key in payload}
        if event.type == "message.appended":
            metadata = payload.get("metadata")
            binding = metadata.get("subagent_settlement") if isinstance(metadata, dict) else None
            if isinstance(binding, dict):
                compact["metadata"] = {"subagent_settlement": {
                    key: binding[key] for key in ("child_id", "parent_id", "generation", "result_id")
                    if key in binding
                }}
        return replace(event, payload=compact)

    @classmethod
    def retained_size(cls, event: Event, raw: str) -> int:
        return len(serialize_event(event).encode("utf-8"))


class ExternalExecutionEventProjection(SegmentEventProjection):
    """Only mechanical job lifecycle events, for owner-scoped Web display."""

    _types = frozenset({
        EVENT_EXTERNAL_EXECUTION_LAUNCHED,
        EVENT_EXTERNAL_EXECUTION_CANCEL_REQUESTED,
        EVENT_EXTERNAL_EXECUTION_TERMINAL,
    })
    _markers = tuple(sorted(_types))


class TopologyEventProjection(SegmentEventProjection):
    """Only generation-fenced topology facts, never execution authority."""

    _types = frozenset({
        EVENT_SUBAGENT_LINKED,
        EVENT_SUBAGENT_GENERATION_STARTED,
        EVENT_SUBAGENT_GENERATION_RELEASED,
        EVENT_SUBAGENT_TERMINAL,
        EVENT_SUBAGENT_RESULT_AVAILABLE,
    })
    _markers = tuple(sorted(_types))

    @classmethod
    def project(cls, event: Event) -> Event:
        if event.type != EVENT_SUBAGENT_RESULT_AVAILABLE:
            return event
        payload = event.payload
        compact = {key: payload[key] for key in
                   ("child_id", "parent_id", "generation", "result_id") if key in payload}
        # Preserve the canonical parser's validity check, not the result body.
        compact["result"] = {} if isinstance(payload.get("result"), dict) else None
        return replace(event, payload=compact)

    @classmethod
    def retained_size(cls, event: Event, raw: str) -> int:
        if event.type == EVENT_SUBAGENT_RESULT_AVAILABLE:
            return len(serialize_event(event).encode("utf-8"))
        return super().retained_size(event, raw)

    def __init__(self) -> None:
        # A fleet may contain thousands of historical children. Keep the
        # small fact segments, not their transcript bodies; bound both limits.
        super().__init__(max_segments=8192, max_bytes=16 * 1024 * 1024)


class ContinuityEventProjection(SegmentEventProjection):
    """Display-only continuity facts; never retain transcript or checkpoint bodies."""

    _types = frozenset({"run.end", "request.meta", "llm.partial_checkpoint", "message.appended"})
    _markers = ("run.end", "request.meta", "llm.partial_checkpoint",
                "answer_origin", "tool.execution.", "external.execution.")

    @classmethod
    def includes(cls, event_type: str) -> bool:
        return (event_type in cls._types
                or event_type.startswith(("tool.execution.", "external.execution.")))

    @classmethod
    def accepts(cls, event: Event) -> bool:
        if not cls.includes(event.type):
            return False
        if event.type != "message.appended":
            return True
        try:
            metadata = dict(event.payload.get("metadata") or {})
        except (TypeError, ValueError):
            return False
        return metadata.get("answer_origin") == "model"

    @classmethod
    def project(cls, event: Event) -> Event:
        payload = event.payload
        kind = event.type
        if kind == "llm.partial_checkpoint":
            compact = {key: payload[key] for key in
                       ("provider", "model", "text_chars", "reasoning_chars") if key in payload}
            # The shared selector tests only whether these tails contain bytes.
            for key in ("text_tail", "reasoning_tail"):
                compact[key] = bool(str(payload.get(key) or ""))
        elif kind == "message.appended":
            metadata = dict(payload.get("metadata") or {})
            compact = {
                "role": payload.get("role"),
                "metadata": {key: metadata.get(key) for key in
                             ("answer_origin", "llm_interrupted", "run_end_reason")},
                "tool_calls": bool(payload.get("tool_calls")),
            }
        elif kind.startswith("tool.execution."):
            compact = {key: payload[key] for key in
                       ("execution_id", "round", "tool_call_id", "tool_name", "recovered")
                       if key in payload}
        elif kind.startswith("external.execution."):
            compact = {key: payload[key] for key in ("job_id", "executor") if key in payload}
        else:
            compact = {}
        return replace(event, payload=compact)

    @classmethod
    def retained_size(cls, event: Event, raw: str) -> int:
        return len(serialize_event(event).encode("utf-8"))
