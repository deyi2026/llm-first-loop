"""Shared read-only autonomy decision type (leaf module; no runtime imports)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Decision:
    mandate_id: str
    state: str
    reason: str
    revision: int = 0

