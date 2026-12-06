"""L01.3（V12-D7）: 接续凭据的签发事实与验真（durable 锚定，不信任调用方自述）.

D6 的凭据只做结构核验（schema/session/seq/issuer 非空），任何能把
``user_metadata["yield_continuation_claim"]`` 填成"看起来合法"的调用方都能伪造接续。
本模块把凭据的**权威**从"调用方自述"改为"会话事件流里的签发事实"：

- 签发事实 ``run.yield_claim_issued`` 只能经 ``issue_continuation_claim``
  （服务端队列/受管入口调用；模型与用户输入不可达）写入，绑定字段全部取自 durable
  handoff 事实，不采信调用方自述值；
- 撤销事实 ``run.yield_claim_revoked`` 持久化，跨重启有效；
- 验真要求：出示凭据的每个绑定字段与签发事实逐字段相等、签发者可信、未撤销、未过期、
  未被消费、operation 与本 run 的受管 operation 一致；任何不确定一律拒绝。
- 出示通道（user_metadata 等）只是**引用**，不构成信任：无签发事实即
  ``continuation_claim_not_issued``。

载荷不含凭据密钥、响应体与消息正文。
"""

from __future__ import annotations

import time
import uuid
from typing import Any

UNKNOWN = "unknown"

CLAIM_SCHEMA = "run.yield_continuation_claim/v2"
CLAIM_META_KEY = "yield_continuation_claim"
ISSUED_EVENT = "run.yield_claim_issued"
ISSUED_SCHEMA = "run.yield_claim_issued/v1"
REVOKED_EVENT = "run.yield_claim_revoked"
REVOKED_SCHEMA = "run.yield_claim_revoked/v1"
FACT_SOURCE = "engine:yield_claim_issuer"

# 可信签发者（服务端队列/受管入口身份）；其余一律拒绝。
TRUSTED_ISSUERS = frozenset({"human_turn_queue", "queue_recovery", "managed_entry"})
DEFAULT_TTL_S = 900
MAX_TTL_S = 3600
MAX_CLOCK_SKEW_S = 60

# 出示凭据必须与签发事实逐字段相等的绑定字段（缺一即拒）。
BOUND_FIELDS = (
    "session_id",
    "handoff_seq",
    "handoff_idempotency_key",
    "issuer",
    "operation_id",
    "ingress_channel",
    "origin_run_generation",
)

R_MISSING = "continuation_claim_missing"
R_SCHEMA = "continuation_claim_schema"
R_ID_MISSING = "continuation_claim_id_missing"
R_NOT_ISSUED = "continuation_claim_not_issued"
R_FIELD_MISMATCH = "continuation_claim_field_mismatch"
R_ISSUER_UNTRUSTED = "continuation_claim_issuer_untrusted"
R_REVOKED = "continuation_claim_revoked"
R_CONSUMED = "continuation_claim_consumed"
R_OPERATION = "continuation_claim_operation_mismatch"
R_EXPIRY_INVALID = "continuation_claim_expiry_invalid"
R_TTL = "continuation_claim_ttl_exceeded"
R_NOT_YET_VALID = "continuation_claim_not_yet_valid"
R_EXPIRED = "continuation_claim_expired"


def background_cancel_reason(engine: Any, session_id: str) -> str:
    """该会话取消原因（"" = 未取消）——engine 与续跑/让出跨层契约共用的纯读取事实.

    只读 ``engine.runner`` 的登记事实（registry 命中读 handle.cancel_reason，未命中读同步
    登记值）；不匹配错误文本、不写任何状态。V12-C43 依赖反转：本函数是唯一实现，
    engine 侧模块级入口与 handoff 侧回落路径都指到这里，避免两处漂移。
    """
    runner = getattr(engine, "runner", None)
    if runner is None or not runner.enabled:
        return ""
    fn = getattr(runner, "cancel_reason", None)
    return str(fn(session_id) or "") if callable(fn) else ""


class YieldContinuationRefusedError(RuntimeError):
    """接续不可核验：调用方必须 HOLD（不得把固定继续提示当普通用户消息执行）."""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(f"yield continuation refused: {reason} {detail}".strip())
        self.reason = str(reason)
        self.detail = str(detail)


def new_claim_id() -> str:
    return uuid.uuid4().hex


def _s(value: Any) -> str:
    return "" if value is None else str(value)


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def build_claim(
    *,
    session_id: str,
    handoff_seq: int,
    handoff_idempotency_key: str,
    issuer: str,
    operation_id: str,
    ingress_channel: str,
    origin_run_generation: str,
    ttl_s: int | None = None,
    now: float | None = None,
    claim_id: str | None = None,
) -> dict[str, Any]:
    """装配凭据（签发方唯一真源；调用方不得自造绑定字段）."""

    issued_at = float(now if now is not None else time.time())
    ttl = DEFAULT_TTL_S if ttl_s is None else int(ttl_s)
    ttl = max(1, min(MAX_TTL_S, ttl))
    return {
        "schema": CLAIM_SCHEMA,
        "claim_id": str(claim_id or new_claim_id()),
        "session_id": str(session_id),
        "handoff_seq": int(handoff_seq),
        "handoff_idempotency_key": str(handoff_idempotency_key),
        "issuer": str(issuer),
        "operation_id": str(operation_id),
        "ingress_channel": str(ingress_channel),
        "origin_run_generation": str(origin_run_generation),
        "issued_at": issued_at,
        "expires_at": issued_at + float(ttl),
    }


def verify_claim(
    *,
    claim: Any,
    issued: Any,
    revoked_ids: Any = (),
    consumed_ids: Any = (),
    session_id: str,
    handoff_seq: int,
    handoff_key: str,
    now: float | None = None,
    current_operation_id: str = "",
) -> tuple[str, str]:
    """验真；返回 ``(reason, detail)``，``reason`` 为空串=通过.

    无签发事实、无 claim_id、字段不一致、撤销、过期、已消费、operation 不符一律拒绝。
    """

    if not isinstance(claim, dict):
        return R_MISSING, ""
    if _s(claim.get("schema")) != CLAIM_SCHEMA:
        return R_SCHEMA, _s(claim.get("schema"))
    claim_id = _s(claim.get("claim_id"))
    if not claim_id:
        return R_ID_MISSING, ""
    if not isinstance(issued, dict):
        return R_NOT_ISSUED, claim_id
    if _s(issued.get("schema")) != ISSUED_SCHEMA or _s(issued.get("fact_source")) != FACT_SOURCE:
        return R_NOT_ISSUED, "issued_fact"
    if claim_id in {_s(x) for x in (revoked_ids or ())}:
        return R_REVOKED, claim_id
    if claim_id in {_s(x) for x in (consumed_ids or ())}:
        return R_CONSUMED, claim_id
    if _s(issued.get("issuer")) not in TRUSTED_ISSUERS:
        return R_ISSUER_UNTRUSTED, _s(issued.get("issuer"))
    # 出示凭据必须与签发事实逐字段相等（调用方不得改写任何绑定字段）。
    for field in BOUND_FIELDS:
        if _s(claim.get(field)) != _s(issued.get(field)):
            return R_FIELD_MISMATCH, field
    # 签发事实本身必须绑定本次 handoff（不是别的 session/seq/key 的凭据）。
    if _s(issued.get("session_id")) != _s(session_id):
        return R_FIELD_MISMATCH, "session_id"
    # 签发事实里的 handoff_seq 来自 durable payload（可能缺失/非数值）：显式 Any 承接后
    # 交给 int()，TypeError/ValueError 仍按原样落入下方 except（拒绝语义不变）。
    issued_handoff_seq: Any = issued.get("handoff_seq")
    try:
        if int(issued_handoff_seq) != int(handoff_seq):
            return R_FIELD_MISMATCH, "handoff_seq"
    except (TypeError, ValueError):
        return R_FIELD_MISMATCH, "handoff_seq"
    if not _s(handoff_key) or _s(issued.get("handoff_idempotency_key")) != _s(handoff_key):
        return R_FIELD_MISMATCH, "handoff_idempotency_key"
    # 本 run 的受管 operation（若有）必须与签发 operation 一致：凭据不得跨 operation 复用。
    current_op = _s(current_operation_id)
    if current_op and current_op != _s(issued.get("operation_id")):
        return R_OPERATION, current_op
    now_value = float(now if now is not None else time.time())
    issued_at = _number(issued.get("issued_at"))
    expires_at = _number(issued.get("expires_at"))
    if issued_at is None or expires_at is None:
        return R_EXPIRY_INVALID, ""
    if expires_at - issued_at > MAX_TTL_S + 1e-6:
        return R_TTL, ""
    if issued_at > now_value + MAX_CLOCK_SKEW_S:
        return R_NOT_YET_VALID, ""
    if now_value > expires_at:
        return R_EXPIRED, ""
    return "", ""
