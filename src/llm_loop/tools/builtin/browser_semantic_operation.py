"""Bounded Browser semantic-operation orchestration.

The model declares every semantic clause.  This tool only expands those clauses into
canonical observation, exact-unique grounding, typed predicate wait, and the already
qualified single-dispatch semantic executor.  It never chooses a target, fuzzily matches,
retries a mutation, substitutes an identity, or decides task completion.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

from llm_loop.browser.action import (
    _TYPE_MAX_TEXT_LENGTH,
    _TYPE_PREVIEW_LENGTH,
    delivery_browser_capabilities,
    press_key_policy_error,
    upload_paths_facts,
    upload_paths_policy_error,
    url_origin,
)
from llm_loop.browser.errors import (
    MultiPageAmbiguityError,
    PageTargetNotFoundError,
)
from llm_loop.browser.perception import (
    SEMANTIC_OBJECT_KINDS,
    BrowserPerceptionAdapter,
    normalize_semantic_name,
)
from llm_loop.core.message import ToolResult, ToolResultStatus
from llm_loop.tools.builtin.browser_semantic_execute import BrowserSemanticExecuteTool
from llm_loop.tools.builtin.browser_wait import BrowserWaitObjectTool
from llm_loop.tools.review_gate import ARTICLE_REVIEW_OBLIGATION

logger = logging.getLogger(__name__)

_MAX_CLAUSES = 8
# M2-B B8: frame_token joins the identity vocabulary as a QUALIFIER (None =
# main frame, "frame:<frameId>" = child frame). It never replaces a name key.
# M2-B B15: fallback + fallback_world_version form the world-version-scoped
# addressing pair for NAMELESS elements (icon-only buttons); the pair must
# arrive together and never mixes with name/name_normalized.
_IDENTITY_KEYS = {
    "kind",
    "role",
    "name",
    "name_normalized",
    "frame_token",
    "fallback",
    "fallback_world_version",
}
_MAX_CANDIDATE_PROJECTION = 20
# M1 (DESIGN-20261027 B1/B2): upload/type join the object-verb vocabulary as
# additive members; the five frozen verbs keep their exact pre-M1 semantics.
_OBJECT_VERBS = {"click", "fill", "select", "scroll", "type", "upload", "hover"}
# M2-A (DESIGN-20261027 B3/B5): press_key/dialog are page-scoped (resource
# grounding); pre-M2 verbs keep exact semantics.
_MUTATION_VERBS = _OBJECT_VERBS | {"navigate", "press_key", "dialog"}
_PAGE_SCOPED_VERBS = frozenset({"navigate", "press_key", "dialog"})

_OPERATION_RECEIPT_PREFIX = "browser-operation-receipt://v0.1/"
_OPERATION_RECEIPT_ID_RE = re.compile(r"^[0-9a-f]{32}$")


def _session_hash(session_id: str) -> str:
    return hashlib.sha256(session_id.encode("utf-8")).hexdigest()


class BrowserSemanticOperationReceiptStore:
    """Immutable, session-fenced full receipts behind compact model projections."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).expanduser()
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, session_id: str, receipt_id: str) -> Path:
        return self.root / _session_hash(session_id) / f"{receipt_id}.json"

    def persist(self, session_id: str, receipt: dict[str, Any]) -> str:
        if not session_id:
            raise ValueError("session_id is required")
        canonical = json.dumps(
            receipt, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        content_sha = hashlib.sha256(canonical).hexdigest()
        receipt_id = hashlib.sha256(
            (_session_hash(session_id) + ":" + content_sha).encode("utf-8")
        ).hexdigest()[:32]
        ref = f"{_OPERATION_RECEIPT_PREFIX}{receipt_id}"
        doc = {
            "schema": "smc.browser_semantic_operation_full_receipt.v0.1",
            "owner_session_sha256": _session_hash(session_id),
            "receipt_ref": ref,
            "content_sha256": content_sha,
            "content": receipt,
        }
        path = self._path(session_id, receipt_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(doc, ensure_ascii=False, sort_keys=True, indent=2)
        if path.exists():
            existing = json.loads(path.read_text(encoding="utf-8"))
            if existing != doc:
                raise RuntimeError("semantic operation receipt hash collision")
            return ref
        tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}-{secrets.token_hex(4)}")
        try:
            tmp.write_text(payload, encoding="utf-8")
            os.replace(tmp, path)
        finally:
            if tmp.exists():
                tmp.unlink()
        return ref

    def hydrate(self, session_id: str, receipt_ref: str) -> dict[str, Any]:
        ref = str(receipt_ref or "").strip()
        if not ref.startswith(_OPERATION_RECEIPT_PREFIX):
            return {"grounding_ref": ref, "availability": "unavailable", "reason": "invalid_ref"}
        receipt_id = ref[len(_OPERATION_RECEIPT_PREFIX) :]
        if _OPERATION_RECEIPT_ID_RE.fullmatch(receipt_id) is None:
            return {"grounding_ref": ref, "availability": "unavailable", "reason": "invalid_ref"}
        path = self._path(session_id, receipt_id)
        if not path.is_file():
            return {"grounding_ref": ref, "availability": "unavailable", "reason": "unavailable"}
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {"grounding_ref": ref, "availability": "unavailable", "reason": "corrupt"}
        if doc.get("owner_session_sha256") != _session_hash(session_id):
            return {"grounding_ref": ref, "availability": "unauthorized", "reason": "session_scope"}
        content = doc.get("content")
        if not isinstance(content, dict):
            return {"grounding_ref": ref, "availability": "unavailable", "reason": "corrupt"}
        canonical = json.dumps(
            content, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        if hashlib.sha256(canonical).hexdigest() != doc.get("content_sha256"):
            return {"grounding_ref": ref, "availability": "unavailable", "reason": "integrity_mismatch"}
        return {
            "grounding_ref": ref,
            "availability": "available",
            "content_sha256": doc["content_sha256"],
            "content": content,
        }


_MODEL_FRIENDLY_WAIT_STATES = (
    "exists",
    "enabled",
    "checked",
    "selected",
    "expanded",
    "focused",
    "editable",
)
_MODEL_FRIENDLY_DEFAULT_WAIT_MS = 60_000
_MODEL_FRIENDLY_WAIT_INTERVAL_MS = 250
_MODEL_FRIENDLY_WAIT_TEXT_FIELDS = ("name", "value_text")
_MODEL_FRIENDLY_WAIT_TEXT_MATCH = {
    "equals": "eq",
    "contains": "contains",
    "starts_with": "prefix",
    "ends_with": "suffix",
}


# Module-level because Python class-body comprehensions do not close over class locals.
# The class exposes the same schema value below for introspection/tests.
# EVO-20261010-1e06d6b4: three exact addressing forms, choose exactly one -
# raw {kind,name}, canonical {kind,name_normalized}, or a bare {grounding_ref}
# carried over from a prior snapshot/candidate receipt.  Every form stays
# byte-exact with no fuzzy matching and no silent fallback.
_SHORT_TARGET_SCHEMA = {
    "oneOf": [
        {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": list(SEMANTIC_OBJECT_KINDS)},
                "name": {"type": "string", "minLength": 1},
                "role": {"type": "string", "minLength": 1},
                # M2-B B8: optional frame qualifier (null = main frame).
                "frame_token": {
                    "anyOf": [{"type": "string", "minLength": 1}, {"type": "null"}]
                },
            },
            "required": ["kind", "name"],
            "additionalProperties": False,
        },
        {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": list(SEMANTIC_OBJECT_KINDS)},
                "name_normalized": {"type": "string", "minLength": 1},
                "role": {"type": "string", "minLength": 1},
                "frame_token": {
                    "anyOf": [{"type": "string", "minLength": 1}, {"type": "null"}]
                },
            },
            "required": ["kind", "name_normalized"],
            "additionalProperties": False,
        },
        {
            "type": "object",
            "properties": {
                "grounding_ref": {"type": "string", "minLength": 1},
            },
            "required": ["grounding_ref"],
            "additionalProperties": False,
        },
        {
            # M2-B B15 (DESIGN-20261027 §7.3.3): world-version-scoped fallback
            # addressing for NAMELESS elements (icon-only buttons). The key
            # comes verbatim from a snapshot receipt's fallback_key; the pair
            # is only valid inside fallback_world_version.
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": list(SEMANTIC_OBJECT_KINDS)},
                "fallback": {"type": "string", "minLength": 1},
                "fallback_world_version": {"type": "string", "minLength": 1},
                "role": {"type": "string", "minLength": 1},
                "frame_token": {
                    "anyOf": [{"type": "string", "minLength": 1}, {"type": "null"}]
                },
            },
            "required": ["kind", "fallback", "fallback_world_version"],
            "additionalProperties": False,
        },
    ],
    "description": (
        "Exact target addressing (EVO-20261010-1e06d6b4). Pick one form: "
        "{kind,name} matches the raw observed name byte-exact; "
        "{kind,name_normalized} matches the deterministic zero-width-stripped / "
        "whitespace-collapsed form exposed by browser_perceive snapshot objects; "
        "{grounding_ref} reuses an object ref from a prior snapshot or miss "
        "candidate list (world-version retention applies). Mixing forms or "
        "empty values are rejected deterministically. "
        "M2-B B8: 可选 frame_token 限定帧（null=主帧，字符串=子帧 "
        '"frame:<frameId>"，取自 snapshot 对象的 frame_token 字段）；'
        "跨帧重名而未指定 frame_token 时确定性歧义拒绝。"
        "M2-B B15：无名元素用 {kind,fallback,fallback_world_version}——"
        "fallback 取 snapshot 回执的 fallback_key（title→可见文本→placeholder→alt→"
        "{kind}#序号），仅在 fallback_world_version 内有效；跨版本失效会显式"
        "标注 stale 并要求重新取快照，绝不静默命中。"
    ),
}


class BrowserCaptureBackend(Protocol):
    def capture(self) -> dict[str, Any]: ...


class BrowserSemanticOperationContractError(ValueError):
    """Closed-contract failure before an undeclared side effect can occur."""


def _strip_first_call_schema(spec: Any) -> Any:
    """Strip prose while preserving the executable schema facts used by FC2-C."""
    if isinstance(spec, list):
        return [_strip_first_call_schema(item) for item in spec]
    if not isinstance(spec, dict):
        return spec
    keep_scalar = {
        "type",
        "const",
        "minimum",
        "maximum",
        "minLength",
        "maxLength",
        "minItems",
        "maxItems",
        "additionalProperties",
    }
    out = {key: value for key, value in spec.items() if key in keep_scalar}
    enum = spec.get("enum")
    if isinstance(enum, list):
        out["enum"] = list(enum)
    required = spec.get("required")
    if isinstance(required, list):
        out["required"] = list(required)
    properties = spec.get("properties")
    if isinstance(properties, dict):
        out["properties"] = {
            str(name): _strip_first_call_schema(child)
            for name, child in properties.items()
            if isinstance(child, dict)
        }
    items = spec.get("items")
    if isinstance(items, dict):
        out["items"] = _strip_first_call_schema(items)
    for key in ("oneOf", "anyOf"):
        variants = spec.get(key)
        if isinstance(variants, list):
            out[key] = [_strip_first_call_schema(item) for item in variants]
    return out


def _const_to_singleton_enum(spec: Any) -> Any:
    """Use the already-qualified lazy enum vocabulary instead of adding const to provider wire."""
    if isinstance(spec, list):
        return [_const_to_singleton_enum(item) for item in spec]
    if not isinstance(spec, dict):
        return spec
    out = {key: _const_to_singleton_enum(value) for key, value in spec.items() if key != "const"}
    if "const" in spec:
        out.setdefault("type", "string")
        out["enum"] = [spec["const"]]
    return out


def _build_first_call_parameters(parameters: dict[str, Any]) -> dict[str, Any]:
    """Derive a compact three-branch call grammar from the six-branch full contract."""
    schema = _strip_first_call_schema(parameters)
    clauses = schema["properties"]["clauses"]
    branches = clauses["items"]["oneOf"]
    object_mutations = [
        branch
        for branch in branches
        if branch["properties"].get("kind", {}).get("const") == "mutate"
        and branch["properties"].get("verb", {}).get("const") != "navigate"
    ]
    navigate = next(
        branch
        for branch in branches
        if branch["properties"].get("verb", {}).get("const") == "navigate"
    )
    wait = next(
        branch
        for branch in branches
        if branch["properties"].get("kind", {}).get("const") == "wait"
    )
    if len(object_mutations) != 4:
        raise RuntimeError("bounded semantic operation object-mutation schema drift")
    mutate_required = list(object_mutations[0].get("required") or [])
    if not mutate_required or any(
        list(branch.get("required") or []) != mutate_required
        for branch in [*object_mutations, navigate]
    ):
        raise RuntimeError("bounded semantic operation mutate field-set drift")
    wait_required = list(wait.get("required") or [])
    wait_properties = wait.get("properties") or {}
    if not wait_required or "verb" in wait_properties or "args" in wait_properties:
        raise RuntimeError("bounded semantic operation wait field-set drift")
    clauses["description"] = (
        "Exact clause fields: "
        f"mutate={{{','.join(mutate_required)}}}; "
        f"wait={{{','.join(wait_required)}}}; "
        "wait has no verb/args."
    )

    object_mutation = _const_to_singleton_enum(object_mutations[0])
    object_mutation["properties"]["verb"] = {
        "type": "string",
        "enum": [branch["properties"]["verb"]["const"] for branch in object_mutations],
    }
    object_mutation["properties"]["args"] = {
        "anyOf": [
            _const_to_singleton_enum(branch["properties"]["args"])
            for branch in object_mutations
        ]
    }
    clauses["items"]["oneOf"] = [
        object_mutation,
        _const_to_singleton_enum(navigate),
        _const_to_singleton_enum(wait),
    ]
    return schema


def _navigate_step_clause(step: dict[str, Any]) -> dict[str, Any]:
    if set(step) != {"do", "url"}:
        raise BrowserSemanticOperationContractError("navigate_step_fields_mismatch")
    url = str(step.get("url") or "").strip()
    if not url:
        raise BrowserSemanticOperationContractError("navigate_url_missing")
    return {
        "kind": "mutate",
        "verb": "navigate",
        "target": {"kind": "page"},
        "args": {"url": url},
    }


def _upload_step_clause(
    cls: type[BrowserSemanticOperationTool], step: dict[str, Any]
) -> dict[str, Any]:
    """M1 B1: the path policy runs at compile time so any violation rejects
    before snapshot/grounding/dispatch - the adapter re-validates the same
    policy as the authoritative pre-dispatch gate (defense in depth).
    """
    if set(step) != {"do", "target", "paths"}:
        raise BrowserSemanticOperationContractError("upload_step_fields_mismatch")
    paths = step.get("paths")
    if not isinstance(paths, list) or not all(
        isinstance(item, str) and item.strip() for item in paths
    ):
        raise BrowserSemanticOperationContractError("upload_args_invalid")
    policy_error = upload_paths_policy_error(paths)
    if policy_error is not None:
        raise BrowserSemanticOperationContractError(policy_error)
    return {
        "kind": "mutate",
        "verb": "upload",
        "target": cls._short_target_to_clause_target(step.get("target")),
        "args": {"paths": [str(item) for item in paths]},
    }


def _type_step_clause(
    cls: type[BrowserSemanticOperationTool], step: dict[str, Any]
) -> dict[str, Any]:
    """M1 B2: empty text is accepted (explicit no-op); only the >2000 bound
    rejects. The adapter re-validates (defense in depth for direct
    semantic_execute callers).
    """
    if set(step) != {"do", "target", "text"}:
        raise BrowserSemanticOperationContractError("type_step_fields_mismatch")
    text = step.get("text")
    if not isinstance(text, str):
        raise BrowserSemanticOperationContractError("type_args_invalid")
    if len(text) > _TYPE_MAX_TEXT_LENGTH:
        raise BrowserSemanticOperationContractError("type_text_too_long")
    return {
        "kind": "mutate",
        "verb": "type",
        "target": cls._short_target_to_clause_target(step.get("target")),
        "args": {"text": text},
    }


def _press_key_step_clause(
    cls: type[BrowserSemanticOperationTool], step: dict[str, Any]
) -> dict[str, Any]:
    """M2-A B3: the chord blacklist runs at compile time so any violation
    rejects before snapshot/grounding/dispatch - the adapter re-validates and
    the cdp actuator boundary re-checks (three-layer defense in depth, same
    single policy function). Page-scoped: target is the bound page.
    """
    if set(step) != {"do", "keys"}:
        raise BrowserSemanticOperationContractError("press_key_step_fields_mismatch")
    keys = step.get("keys")
    if not isinstance(keys, str):
        raise BrowserSemanticOperationContractError("key_args_invalid")
    policy_error = press_key_policy_error(keys)
    if policy_error is not None:
        raise BrowserSemanticOperationContractError(policy_error)
    return {
        "kind": "mutate",
        "verb": "press_key",
        "target": {"kind": "page"},
        "args": {"keys": keys},
    }


def _hover_step_clause(
    cls: type[BrowserSemanticOperationTool], step: dict[str, Any]
) -> dict[str, Any]:
    """M2-A B4: hover is a zero-arg object verb - the exact-target grounding
    and version guard do all the validation; the positive-area gate runs in
    the actuator on the measured rect (element_not_visible, zero pointer
    events on rejection)."""
    if set(step) != {"do", "target"}:
        raise BrowserSemanticOperationContractError("hover_step_fields_mismatch")
    return {
        "kind": "mutate",
        "verb": "hover",
        "target": cls._short_target_to_clause_target(step.get("target")),
        "args": {},
    }


def _dialog_step_clause(step: dict[str, Any]) -> dict[str, Any]:
    """M2-A B5: closed action vocabulary at compile time; the open/closed
    gate lives in the actuator's drained dialog state (dialog_not_open with
    guidance surfaces there). Page-scoped: target is the bound page."""
    if set(step) != {"do", "action"}:
        raise BrowserSemanticOperationContractError("dialog_step_fields_mismatch")
    action = str(step.get("action") or "").strip()
    if action not in {"accept", "dismiss"}:
        raise BrowserSemanticOperationContractError("dialog_action_invalid")
    return {
        "kind": "mutate",
        "verb": "dialog",
        "target": {"kind": "page"},
        "args": {"action": action},
    }


def _wait_text_step_clause(step: dict[str, Any]) -> dict[str, Any]:
    """MF wait_text compile (extracted from _compile_short_steps verbatim:
    same field set, error codes, and timeout bounding - M2-A hygiene only)."""
    required = {"do", "target", "field", "match", "text"}
    if not required.issubset(step) or not set(step).issubset(required | {"within_ms"}):
        raise BrowserSemanticOperationContractError("wait_text_step_fields_mismatch")
    field = str(step.get("field") or "").strip()
    if field not in _MODEL_FRIENDLY_WAIT_TEXT_FIELDS:
        raise BrowserSemanticOperationContractError("wait_text_field_not_supported")
    match = str(step.get("match") or "").strip()
    operator = _MODEL_FRIENDLY_WAIT_TEXT_MATCH.get(match)
    if operator is None:
        raise BrowserSemanticOperationContractError("wait_text_match_not_supported")
    timeout = step.get("within_ms", _MODEL_FRIENDLY_DEFAULT_WAIT_MS)
    if (
        isinstance(timeout, bool)
        or not isinstance(timeout, int)
        or not (1 <= timeout <= 60_000)
    ):
        raise BrowserSemanticOperationContractError("wait_timeout_invalid")
    return {
        "kind": "wait",
        "target": BrowserSemanticOperationTool._short_target_to_clause_target(step.get("target")),
        "property": field,
        "operator": operator,
        "value": str(step.get("text") or ""),
        "timeout_ms": timeout,
        "interval_ms": min(_MODEL_FRIENDLY_WAIT_INTERVAL_MS, timeout),
    }


def _mutate_clause_receipt(
    index: int,
    kind: str,
    verb: str,
    identity: dict[str, str] | None,
    exact_count: int,
    args: dict[str, Any],
    action_receipt: dict[str, Any],
) -> dict[str, Any]:
    """M1 B1/B2: verb-specific mechanical echo on the model-facing clause
    receipt. upload files are only echoed as ok/name/size/mime when the
    dispatch actually acknowledged; type echoes length + preview only (never
    the full text).
    """
    clause_receipt: dict[str, Any] = {
        "index": index,
        "kind": kind,
        "verb": verb,
        "identity": identity,
        "exact_match_count": exact_count,
        "status": "dispatched" if action_receipt.get("status") == "ok" else "blocked",
        "action_receipt": action_receipt,
    }
    if (
        isinstance(identity, dict)
        and "fallback" in identity
        and str(action_receipt.get("status") or "") != "ok"
    ):
        # M2-B B15: a fallback address that resolved but failed the version
        # guard is EXPLICITLY stale - annotate and route the model back to a
        # fresh snapshot instead of letting a shifted retry guess.
        clause_receipt["fallback_addressing"] = {
            "status": "stale",
            "key": identity.get("fallback"),
            "stable_within": identity.get("fallback_world_version"),
            "guidance": BrowserSemanticOperationTool._FALLBACK_STALE_GUIDANCE,
        }
    if verb == "upload" and action_receipt.get("status") == "ok":
        clause_receipt["upload_files"] = upload_paths_facts(
            [str(item) for item in dict(args).get("paths") or []]
        )
    elif verb == "type":
        typed_text = str(dict(args).get("text") or "")
        clause_receipt["type_echo"] = {
            "length": len(typed_text),
            "preview": typed_text[:_TYPE_PREVIEW_LENGTH],
        }
    return clause_receipt


def _lift_m1_compact_echoes(compact: dict[str, Any], last: dict[str, Any], status: str) -> None:
    """M1 B1/B2: lift the new-verb mechanical echoes into the compact receipt.

    Keys exist only for upload/type clauses, so every pre-M1 compact receipt
    stays byte-identical. When halted, surface the adapter's exact rejection
    code (e.g. path_not_allowed) for the new verbs; existing verbs keep their
    pre-M1 halt surface.

    2026-10-30（2026-10-29 live 回执复核 P2 收口）：被拒动作按整类提升——任何
    action_receipt.status=="rejected" 的 retry.reason 都进 compact，不再按动词白名单
    提升个别动词。策略拒绝（navigate_url_scheme_rejected / navigate_host_blocked:* 等）
    是一类行为而不是动词清单，往集合里逐个加动词必然漏一个。
    """
    if isinstance(last.get("upload_files"), list):
        compact["upload_files"] = last["upload_files"]
    if isinstance(last.get("type_echo"), dict):
        compact["type_echo"] = last["type_echo"]
    blocked_receipt = last.get("action_receipt")
    if (
        status == "halted"
        and isinstance(blocked_receipt, dict)
        and (
            blocked_receipt.get("status") == "rejected"
            or str(last.get("verb") or "") in {"upload", "type", "press_key", "hover", "dialog"}
        )
    ):
        retry_reason = (blocked_receipt.get("retry") or {}).get("reason")
        if isinstance(retry_reason, str) and retry_reason:
            compact["reject_reason"] = retry_reason
            # R-02（M1 修订批次，外部审查 §4）：press_key 部分投递失败时，清理
            # 状态（released/unknown/partial）必须与 reject_reason 同层可达——
            # 模型要凭它决定是否 reconnect_then_snapshot，而非盲猜。
            if last.get("verb") == "press_key":
                input_cleanup = blocked_receipt.get("input_cleanup")
                if isinstance(input_cleanup, dict) and input_cleanup:
                    compact["input_cleanup"] = dict(input_cleanup)
            # M2-A B5 (§5.1 guidance): dialog_not_open is only actionable
            # with a next step; attach it so the model does not retry blind.
            if retry_reason == "dialog_not_open":
                compact["guidance"] = (
                    "当前绑定页没有打开中的 JS 对话框；先执行会触发对话框的页面动作"
                    "（如 click/press_key，其回执边界事件会出现 dialog_opened），"
                    "再重试 do=dialog。"
                )


class BrowserSemanticOperationTool:
    name = "browser_operate"
    description = (
        "Browser 操作能力：一次调用只表达一个已经决定的 mutation。"
        "do=navigate|click|set_text|append_text|select|scroll|type|upload|press_key|hover|dialog；对象 target 三选一寻址"
        "(EVO-20261010-1e06d6b4)：{kind,name[,role]} 原始 name 逐字节 exact；"
        "{kind,name_normalized[,role]} 命中 browser_perceive snapshot 暴露的确定性归一形式"
        "(零宽剥离+空白折叠)；{grounding_ref} 复用先前 snapshot/未命中候选清单中的对象 ref"
        "(受 world-version retention 约束)。混用形式确定性拒绝；仍不做 fuzzy/"
        "best-match/auto-target/latest/rebind/retry；identity 未命中时回执有界候选清单。"
        "M1 B2：do=type 走 Input.insertText 真实输入管线（先聚焦；不再 this.value 赋值+合成事件），"
        "text ≤2000 字符，空文本=明确 no-op（不报错、不改内容），回执只回长度+前 20 字符摘要；"
        "插入点=程序化 focus 后光标位置（目标已有内容时在开头）；"
        "M2 B-01：set_text/append_text 同走真实输入管线（先聚焦，replace 全选/append 光标置末，"
        "再 Input.insertText），插后回读校验——受控组件回滚或 maxlength 截断会以回执"
        "readback.set_text_readback_mismatch 如实上报（expected/actual），不再假成功；"
        "LFL_BROWSER_INPUT_PIPELINE=off 可退回 legacy 赋值通道（回执 input_pipeline=legacy_degraded），"
        "默认 insert_text。"
        "M1 B1：do=upload 向 input[type=file] 注入 1..8 个本地常规文件，单文件 ≤100MB；"
        "路径经 realpath 后必须落在允许根内（默认工作区根，LFL_BROWSER_UPLOAD_ALLOW_ROOTS 可配——"
        "host-owned 宿主配置、非模型可写；配置为文件系统根会被拒绝并回退默认），"
        "/etc/passwd、~/.ssh/**、目录/设备/socket、超限、symlink 逃逸全部确定性拒绝"
        "（path_not_allowed/path_not_found/too_large/not_regular_file），且拒绝发生在任何 CDP 请求之前。"
        "M2-A B3：do=press_key 页面级按键/组合键（keys，如 \"Enter\"、\"Meta+A\"），"
        "走 Input.dispatchKeyEvent 成对 keyDown/keyUp；黑名单 Meta+W/Q/T/N/S/P/H/M/`、"
        "Meta+Tab、Meta+Space、Ctrl+Meta+Q、Escape+Meta 类确定性拒绝 key_not_allowed"
        "（编译期拒绝，零 CDP 请求，标签页不受影响）；键落在当前焦点元素。"
        "M2-A B4：do=hover 移动指针到 exact 元素中心触发悬停（仅一次 "
        "Input.dispatchMouseEvent mouseMoved，绝不 click）；坐标为 CSS px；"
        "零面积元素确定性拒绝 element_not_visible 且零指针事件。"
        "M2-A B5：do=dialog(action=accept|dismiss) 处理阻塞中的 JS 对话框"
        "（Page.handleJavaScriptDialog）；对话框状态复用既有边界事件"
        "（Page.javascriptDialogOpening ⇒ dialog_opened）。"
        "B5 修复（2026-10-28）：click 弹出的对话框使 click 回执携带 dialog_opened 边界事件"
        "且不再超时断连；dialog 动词在无已观测到的对话框状态时会先探一次"
        "（drain 后允许一次 handle），确无对话框（Chrome 回 No dialog is showing）时"
        "才确定性失败 dialog_not_open 并附 guidance——页面自主弹出的对话框因此可被处理；"
        "accept 后页面脚本继续。"
        "wait 属于 browser_perceive，不在 actuation provider contract。"
        "程序仅机械编译到既有 exact grounding/version guard/single-dispatch/ActionReceipt，"
        "不判断 task completion。"
        + ARTICLE_REVIEW_OBLIGATION
    )
    _IDENTITY_SCHEMA = {
        "type": "object",
        "properties": {
            "kind": {"type": "string", "enum": list(SEMANTIC_OBJECT_KINDS)},
            "role": {"type": "string", "minLength": 1},
            "name": {"type": "string", "minLength": 1},
            "name_normalized": {"type": "string", "minLength": 1},
            # M2-B B8: optional frame qualifier (null = main frame).
            "frame_token": {
                "anyOf": [{"type": "string", "minLength": 1}, {"type": "null"}]
            },
            # M2-B B15: world-version-scoped fallback addressing pair.
            "fallback": {"type": "string", "minLength": 1},
            "fallback_world_version": {"type": "string", "minLength": 1},
        },
        "required": ["kind"],
        "anyOf": [
            {"required": ["name"]},
            {"required": ["name_normalized"]},
            {"required": ["fallback", "fallback_world_version"]},
        ],
        "additionalProperties": False,
    }
    _OBJECT_TARGET_SCHEMA = {
        # EVO-20261010-1e06d6b4: identity addressing or grounding_ref
        # addressing, never both.  Branches use enum (not const) to keep the
        # lazy provider surface const-free.
        "oneOf": [
            {
                "type": "object",
                "properties": {
                    "kind": {"enum": ["object"]},
                    "identity": _IDENTITY_SCHEMA,
                },
                "required": ["kind", "identity"],
                "additionalProperties": False,
            },
            {
                "type": "object",
                "properties": {
                    "kind": {"enum": ["object"]},
                    "grounding_ref": {"type": "string", "minLength": 1},
                },
                "required": ["kind", "grounding_ref"],
                "additionalProperties": False,
            },
        ],
    }
    _PAGE_TARGET_SCHEMA = {
        "type": "object",
        "properties": {"kind": {"const": "page"}},
        "required": ["kind"],
        "additionalProperties": False,
    }
    _CLAUSE_PARAMETERS = {
        "type": "object",
        "properties": {
            "clauses": {
                "type": "array",
                "minItems": 1,
                "maxItems": _MAX_CLAUSES,
                "items": {
                    "oneOf": [
                        {
                            "type": "object",
                            "properties": {
                                "kind": {"const": "mutate"},
                                "verb": {"const": "click"},
                                "target": _OBJECT_TARGET_SCHEMA,
                                "args": {
                                    "type": "object",
                                    "properties": {},
                                    "additionalProperties": False,
                                },
                            },
                            "required": ["kind", "verb", "target", "args"],
                            "additionalProperties": False,
                        },
                        {
                            "type": "object",
                            "properties": {
                                "kind": {"const": "mutate"},
                                "verb": {"const": "fill"},
                                "target": _OBJECT_TARGET_SCHEMA,
                                "args": {
                                    "type": "object",
                                    "properties": {
                                        "text": {"type": "string"},
                                        "mode": {"type": "string", "enum": ["replace", "append"]},
                                    },
                                    "required": ["text", "mode"],
                                    "additionalProperties": False,
                                },
                            },
                            "required": ["kind", "verb", "target", "args"],
                            "additionalProperties": False,
                        },
                        {
                            "type": "object",
                            "properties": {
                                "kind": {"const": "mutate"},
                                "verb": {"const": "select"},
                                "target": _OBJECT_TARGET_SCHEMA,
                                "args": {
                                    "type": "object",
                                    "properties": {"value": {"type": "string"}},
                                    "required": ["value"],
                                    "additionalProperties": False,
                                },
                            },
                            "required": ["kind", "verb", "target", "args"],
                            "additionalProperties": False,
                        },
                        {
                            "type": "object",
                            "properties": {
                                "kind": {"const": "mutate"},
                                "verb": {"const": "scroll"},
                                "target": _OBJECT_TARGET_SCHEMA,
                                "args": {
                                    "type": "object",
                                    "properties": {"delta_pages": {"type": "number"}},
                                    "required": ["delta_pages"],
                                    "additionalProperties": False,
                                },
                            },
                            "required": ["kind", "verb", "target", "args"],
                            "additionalProperties": False,
                        },
                        {
                            "type": "object",
                            "properties": {
                                "kind": {"const": "mutate"},
                                "verb": {"const": "navigate"},
                                "target": _PAGE_TARGET_SCHEMA,
                                "args": {
                                    "type": "object",
                                    "properties": {"url": {"type": "string", "minLength": 1}},
                                    "required": ["url"],
                                    "additionalProperties": False,
                                },
                            },
                            "required": ["kind", "verb", "target", "args"],
                            "additionalProperties": False,
                        },
                        {
                            "type": "object",
                            "properties": {
                                "kind": {"const": "wait"},
                                "target": _OBJECT_TARGET_SCHEMA,
                                "property": {"type": "string", "enum": ["exists", "enabled", "checked", "selected", "expanded", "focused", "editable", "name", "value_text"]},
                                "operator": {"type": "string", "enum": ["eq", "contains", "prefix", "suffix", "ge", "le"]},
                                "value": {"anyOf": [{"type": "string"}, {"type": "boolean"}, {"type": "integer"}]},
                                "timeout_ms": {"type": "integer", "minimum": 1, "maximum": 60000},
                                "interval_ms": {"type": "integer", "minimum": 1, "maximum": 5000},
                            },
                            "required": ["kind", "target", "property", "operator", "value", "timeout_ms", "interval_ms"],
                            "additionalProperties": False,
                        },
                    ]
                },
                "description": "模型声明的有序semantic clauses；程序不新增或重排。",
            }
        },
        "required": ["clauses"],
        "additionalProperties": False,
    }

    _CLAUSE_LAZY_PARAMETERS = _build_first_call_parameters(_CLAUSE_PARAMETERS)

    # MF v0.2 model-facing wire.  This is deliberately a mechanical shorthand over
    # the already-qualified clause executor below; it does not add target selection,
    # retry, rebind, latest, or task-completion authority.
    # EVO-20261010-1e06d6b4: single source of truth lives at module level
    # (see the definition above); the class attribute is kept for
    # introspection/tests and always equals the module-level schema.
    _SHORT_TARGET_SCHEMA = _SHORT_TARGET_SCHEMA
    _SHORT_STEP_VARIANTS = [
        {
            "type": "object",
            "properties": {
                "do": {"type": "string", "enum": ["navigate"]},
                "target_id": {"type": "string", "minLength": 1},
                "url": {"type": "string", "minLength": 1},
            },
            "required": ["do", "url"],
            "additionalProperties": False,
        },
        {
            "type": "object",
            "properties": {
                "do": {"type": "string", "enum": ["click"]},
                "target_id": {"type": "string", "minLength": 1},
                "target": _SHORT_TARGET_SCHEMA,
            },
            "required": ["do", "target"],
            "additionalProperties": False,
        },
        {
            "type": "object",
            "properties": {
                "do": {"type": "string", "enum": ["set_text", "append_text"]},
                "target_id": {"type": "string", "minLength": 1},
                "target": _SHORT_TARGET_SCHEMA,
                "text": {"type": "string"},
            },
            "required": ["do", "target", "text"],
            "additionalProperties": False,
        },
        {
            "type": "object",
            "properties": {
                "do": {"type": "string", "enum": ["select"]},
                "target_id": {"type": "string", "minLength": 1},
                "target": _SHORT_TARGET_SCHEMA,
                "value": {"type": "string"},
            },
            "required": ["do", "target", "value"],
            "additionalProperties": False,
        },
        {
            "type": "object",
            "properties": {
                "do": {"type": "string", "enum": ["scroll"]},
                "target_id": {"type": "string", "minLength": 1},
                "target": _SHORT_TARGET_SCHEMA,
                "delta_pages": {
                    "type": "number",
                    "description": (
                        "M2 B-05：滚动页数（可为负）。优先作用于目标的最近可滚容器"
                        "（scrollTop += delta*容器客户区高），无容器祖先才回退全局页面；"
                        "回执 scroll.{scope,before,after,max} 报告实际作用域与边界事实"
                    ),
                },
            },
            "required": ["do", "target", "delta_pages"],
            "additionalProperties": False,
        },
        {
            # M1 B1 (DESIGN-20261027 §5.1): file injection into an exact
            # input[type=file]; path policy (realpath/allow_roots/size/count)
            # is enforced before any capture or CDP request.
            "type": "object",
            "properties": {
                "do": {"type": "string", "enum": ["upload"]},
                "target_id": {"type": "string", "minLength": 1},
                "target": _SHORT_TARGET_SCHEMA,
                "paths": {
                    "type": "array",
                    "items": {"type": "string", "minLength": 1},
                    "minItems": 1,
                    "maxItems": 8,
                },
            },
            "required": ["do", "target", "paths"],
            "additionalProperties": False,
        },
        {
            # M1 B2 (DESIGN-20261027 §5.1): character-level typing through the
            # real input pipeline (Input.insertText); not a this.value write.
            # 上限不在 schema 里声明：schema 一旦写 maxLength=2000，"超长"就在
            # 协议层被挡，运行时的 type_text_too_long 永远不可达、也无从实测
            # （2026-10-28 实测：客户端 schema 先拦，运行错误码验不到）。
            # 因此单一真值源留在运行时 _TYPE_MAX_TEXT_LENGTH，schema 只描述策略。
            "type": "object",
            "properties": {
                "do": {"type": "string", "enum": ["type"]},
                "target_id": {"type": "string", "minLength": 1},
                "target": _SHORT_TARGET_SCHEMA,
                "text": {
                    "type": "string",
                    "description": (
                        "要键入的文本。上限 2000 字符由运行时强制，超出返回 "
                        "type_text_too_long（不在此处设 maxLength，避免协议层"
                        "抢先拦截而让运行错误码不可达）。"
                    ),
                },
            },
            "required": ["do", "target", "text"],
            "additionalProperties": False,
        },
        {
            # M2-A B3 (DESIGN-20261027 §5.1): page-level key chord via paired
            # Input.dispatchKeyEvent keyDown/keyUp; blacklist rejects at
            # compile time (zero CDP), keys land on the focused element.
            "type": "object",
            "properties": {
                "do": {"type": "string", "enum": ["press_key"]},
                "target_id": {"type": "string", "minLength": 1},
                "keys": {"type": "string", "minLength": 1, "maxLength": 32},
            },
            "required": ["do", "keys"],
            "additionalProperties": False,
        },
        {
            # M2-A B4 (DESIGN-20261027 §5.1): pointer-only hover on an exact
            # element center (one mouseMoved, never a click); zero-area
            # targets reject element_not_visible before any pointer event.
            "type": "object",
            "properties": {
                "do": {"type": "string", "enum": ["hover"]},
                "target_id": {"type": "string", "minLength": 1},
                "target": _SHORT_TARGET_SCHEMA,
            },
            "required": ["do", "target"],
            "additionalProperties": False,
        },
        {
            # M2-A B5 (DESIGN-20261027 §5.1): accept/dismiss a blocking JS
            # dialog; gated by drained dialog state - no open dialog rejects
            # dialog_not_open BEFORE any CDP call (never a blind send).
            "type": "object",
            "properties": {
                "do": {"type": "string", "enum": ["dialog"]},
                "target_id": {"type": "string", "minLength": 1},
                "action": {"type": "string", "enum": ["accept", "dismiss"]},
            },
            "required": ["do", "action"],
            "additionalProperties": False,
        },
        {
            "type": "object",
            "properties": {
                "do": {"type": "string", "enum": ["wait"]},
                "target_id": {"type": "string", "minLength": 1},
                "target": _SHORT_TARGET_SCHEMA,
                "until": {"type": "string", "enum": list(_MODEL_FRIENDLY_WAIT_STATES)},
                "within_ms": {"type": "integer", "minimum": 1, "maximum": 60000},
            },
            "required": ["do", "target", "until"],
            "additionalProperties": False,
        },
        {
            "type": "object",
            "properties": {
                "do": {"type": "string", "enum": ["wait_text"]},
                "target_id": {"type": "string", "minLength": 1},
                "target": _SHORT_TARGET_SCHEMA,
                "field": {"type": "string", "enum": list(_MODEL_FRIENDLY_WAIT_TEXT_FIELDS)},
                "match": {
                    "type": "string",
                    "enum": list(_MODEL_FRIENDLY_WAIT_TEXT_MATCH),
                },
                "text": {"type": "string"},
                "within_ms": {"type": "integer", "minimum": 1, "maximum": 60000},
            },
            "required": ["do", "target", "field", "match", "text"],
            "additionalProperties": False,
        },
    ]
    _HISTORICAL_STEPS_PARAMETERS = {
        "type": "object",
        "properties": {
            "steps": {
                "type": "array",
                "minItems": 1,
                "maxItems": _MAX_CLAUSES,
                "items": {"oneOf": _SHORT_STEP_VARIANTS},
            }
        },
        "required": ["steps"],
        "additionalProperties": False,
    }

    # MF-5.3 provider normal form: one already-decided mutation per call.  The historical
    # steps compiler remains below as an internal/compatibility path for frozen evidence,
    # but wait and batching are no longer part of the provider-facing cognitive contract.
    # M1: upload/type variants extend the mutation prefix (5 -> 7); wait variants stay last.
    # M2-A B3: press_key extends the mutation prefix (7 -> 8); wait stays last.
    # M2-A B4: hover extends it further (8 -> 9); wait stays last.
    # M2-A B5: dialog extends it further (9 -> 10); wait stays last.
    _DIRECT_STEP_VARIANTS = _SHORT_STEP_VARIANTS[:10]
    parameters = {
        "type": "object",
        "properties": {
            "do": {
                "type": "string",
                "enum": ["navigate", "click", "set_text", "append_text", "select", "scroll", "type", "upload", "press_key", "hover", "dialog"],
            },
            "url": {"type": "string", "minLength": 1},
            "target": _SHORT_TARGET_SCHEMA,
            "text": {"type": "string"},
            "keys": {
                "type": "string",
                "minLength": 1,
                "maxLength": 32,
                "description": (
                    "仅 do=press_key（M2-A B3）：单键或组合键（\"Enter\"、\"Meta+A\"）；"
                    "黑名单 Meta+W/Q/T/N/S/P/H/M/`、Meta+Tab、Meta+Space、Ctrl+Meta+Q、"
                    "Escape+Meta 类确定性拒绝 key_not_allowed 且零 CDP 请求；"
                    "键通过 Input.dispatchKeyEvent 成对 keyDown/keyUp 派发到当前焦点元素"
                ),
            },
            "action": {
                "type": "string",
                "enum": ["accept", "dismiss"],
                "description": (
                    "仅 do=dialog（M2-A B5）：accept/dismiss 阻塞中的 JS 对话框"
                    "（Page.handleJavaScriptDialog）；无打开中的对话框时确定性失败"
                    " dialog_not_open 并附 guidance，绝不盲发；accept 后页面脚本继续"
                ),
            },
            "paths": {
                "type": "array",
                "items": {"type": "string", "minLength": 1},
                "minItems": 1,
                "maxItems": 8,
                "description": (
                    "仅 do=upload（M1 B1）：1..8 个本地文件路径；realpath 后必须落在允许根内"
                    "（默认工作区根，LFL_BROWSER_UPLOAD_ALLOW_ROOTS 可配——host-owned 宿主配置、"
                    "非模型可写；配置为文件系统根会被拒绝并回退默认），单文件 ≤100MB"
                    "（LFL_BROWSER_UPLOAD_MAX_FILE_BYTES 可配）；违规确定性拒绝且零 CDP 请求"
                ),
            },
            "value": {"type": "string"},
            "delta_pages": {"type": "number"},
            "target_id": {
                "type": "string",
                "minLength": 1,
                "description": (
                    "EVO-20261007-11ae668f：显式指定要绑定的 CDP page target_id"
                    "（来自 browser_perceive 页面清单回执的 page_id）。携带 target_id 的调用"
                    "是一个独立动作：本调用只执行换绑（两 host 原子换到该页，同浏览器实例内，"
                    "跨实例拒绝）并返回回执；mutation 需在下一次不带 target_id 的调用发起。"
                    "target_id 不在当前清单 ⇒ 确定性失败并返回当前页面清单。"
                ),
            },
        },
        "oneOf": _DIRECT_STEP_VARIANTS,
        "additionalProperties": False,
    }
    lazy_parameters = parameters

    def __init__(
        self,
        *,
        perception: BrowserPerceptionAdapter,
        capture_backend: BrowserCaptureBackend,
        semantic_execute: BrowserSemanticExecuteTool,
        receipt_store: BrowserSemanticOperationReceiptStore,
        session_id_getter: Callable[[], str],
        page_controller: Any | None = None,
    ) -> None:
        self._perception = perception
        self._capture_backend = capture_backend
        self._semantic_execute = semantic_execute
        self._receipt_store = receipt_store
        self._session_id_getter = session_id_getter
        # EVO-20261007-11ae668f：显式换页协调器（可选注入；缺省 ⇒ target_id 参数不可用）。
        self._page_controller = page_controller
        # R5：dialog 状态探针（mutation actuator 的 dialog_state；可选注入，
        # 缺省 ⇒ _ground_page 快路径关闭，行为与之前逐字节一致）。
        self._dialog_state_getter: Callable[[], dict[str, Any]] | None = None
        self._wait_object = BrowserWaitObjectTool(
            adapter=perception,
            backend=capture_backend,
            session_id_getter=session_id_getter,
        )

    def attach_dialog_state_probe(self, getter: Callable[[], dict[str, Any]]) -> None:
        """R5：装配期后挂（factory 注入 mutation actuator 的 dialog_state 观察面；
        operate 仍不因此获得任何新 mutation 能力，探针只读）。"""
        self._dialog_state_getter = getter

    def _dialog_open_facts(self) -> dict[str, Any] | None:
        """R5：grounding 前的只读 dialog 探测；fail-open（探针自身异常一律
        fall through 到原 snapshot 路径）。"""
        if self._dialog_state_getter is None:
            return None
        try:
            state = self._dialog_state_getter()
        except Exception:  # noqa: BLE001 - probe failure must not break grounding
            return None
        if isinstance(state, dict) and state.get("open") is True:
            return state
        return None

    @staticmethod
    def _normalize_identity(target: Any) -> dict[str, str]:
        if not isinstance(target, dict) or target.get("kind") != "object":
            raise BrowserSemanticOperationContractError("object_target_contract_mismatch")
        if "grounding_ref" in target:
            # EVO-20261010-1e06d6b4 (B): a grounding_ref replaces {kind,name,role}
            # addressing entirely.  Carrying both forms in one target is a
            # deterministic contract error - the runtime never picks one.
            if set(target) != {"kind", "grounding_ref"}:
                raise BrowserSemanticOperationContractError("object_target_fields_mismatch")
            ref = str(target.get("grounding_ref") or "").strip()
            if not ref:
                raise BrowserSemanticOperationContractError("identity_grounding_ref_missing")
            return {"grounding_ref": ref}
        if set(target) != {"kind", "identity"}:
            raise BrowserSemanticOperationContractError("object_target_fields_mismatch")
        if not isinstance(target.get("identity"), dict):
            raise BrowserSemanticOperationContractError("object_target_contract_mismatch")
        identity = dict(target["identity"])
        if not set(identity).issubset(_IDENTITY_KEYS):
            raise BrowserSemanticOperationContractError("identity_fields_mismatch")
        if "kind" not in identity:
            raise BrowserSemanticOperationContractError("identity_kind_missing")
        # EVO-20261010-1e06d6b4 (A): exactly one name addressing key - the raw
        # observed name or its deterministic normalized form.  Supplying both
        # is the new deterministic conflict error; missing both keeps the
        # legacy fields-mismatch error.  No preference order, no silent
        # fallback between the two forms.
        if "name" in identity and "name_normalized" in identity:
            raise BrowserSemanticOperationContractError("identity_name_addressing_conflict")
        # M2-B B15: the fallback pair is its own addressing form - both keys
        # arrive together or not at all, and never mixed with a name key.
        fallback_present = "fallback" in identity
        world_present = "fallback_world_version" in identity
        if fallback_present != world_present:
            raise BrowserSemanticOperationContractError(
                "identity_fallback_pair_incomplete"
            )
        if fallback_present and ("name" in identity or "name_normalized" in identity):
            raise BrowserSemanticOperationContractError("identity_fallback_name_conflict")
        if not fallback_present and "name" not in identity and "name_normalized" not in identity:
            raise BrowserSemanticOperationContractError("identity_fields_mismatch")
        for fallback_key in ("fallback", "fallback_world_version"):
            if fallback_key in identity and not str(identity[fallback_key] or "").strip():
                raise BrowserSemanticOperationContractError(
                    f"identity_{fallback_key}_missing"
                )
        normalized: dict[str, Any] = {}
        for key, value in identity.items():
            if key == "frame_token":
                # M2-B B8: JSON null addresses the MAIN frame; a non-empty
                # string addresses one child frame's exact token.
                if value is None:
                    normalized[key] = None
                    continue
                token = str(value or "").strip()
                if not token:
                    raise BrowserSemanticOperationContractError(
                        "identity_frame_token_invalid"
                    )
                normalized[key] = token
                continue
            if key == "name_normalized":
                text = normalize_semantic_name(str(value or ""))
            else:
                text = str(value or "").strip()
            if not text:
                raise BrowserSemanticOperationContractError(f"identity_{key}_missing")
            normalized[key] = text
        return normalized

    @staticmethod
    def _matches_identity(obj: dict[str, Any], identity: dict[str, Any]) -> bool:
        raw_attrs = obj.get("attributes")
        attrs: dict[str, Any] = raw_attrs if isinstance(raw_attrs, dict) else {}
        for key, expected in identity.items():
            if key == "frame_token":
                # M2-B B8: frame qualifier matches the object's own
                # frame_token (None = main frame), mirroring perception's
                # _identity_matches semantics byte-for-byte.
                observed_frame = obj.get("frame_token")
                if expected is None:
                    if observed_frame is not None:
                        return False
                elif observed_frame != expected:
                    return False
                continue
            observed = obj.get("kind") if key == "kind" else attrs.get(key)
            if not isinstance(observed, str) or observed != expected:
                return False
        return True

    def _snapshot(self, session_id: str) -> dict[str, Any]:
        raw = self._capture_backend.capture()
        return self._perception.snapshot(session_id, raw, projection_limit=100)

    def _identity_search_safe(
        self, session_id: str, identity: dict[str, str]
    ) -> dict[str, Any] | None:
        """Full-list identity search, failure-tolerant (EVO-20261020-91de7f8c).

        Observability is fail-open: an adapter without the method, or a store
        read failure, degrades to the previous window-only behaviour instead
        of failing the dispatch.
        """
        try:
            search = getattr(self._perception, "identity_search", None)
            if not callable(search):
                return None
            result = search(session_id, identity)
        except Exception:
            return None
        # Duck-typed adapters (tests inject SimpleNamespace) make the callable's
        # return statically ``object``; narrow to dict so fail-open stays total.
        return result if isinstance(result, dict) else None

    def _ground_object(
        self, session_id: str, target: Any
    ) -> tuple[str | None, int, dict[str, Any], dict[str, Any], dict[str, Any]]:
        identity = self._normalize_identity(target)
        if "grounding_ref" in identity:
            # EVO-20261010-1e06d6b4 (B): hydrate reuses the perceive-side
            # world-version/retention/session-scope validation.  No fresh
            # snapshot, no re-grounding, no automatic retry - anything but a
            # single available object is a deterministic failure whose
            # availability reason is echoed back to the model.
            hydrated = self._perception.hydrate(session_id, identity["grounding_ref"])
            availability = str(hydrated.get("availability") or "unavailable")
            detail: dict[str, Any] = {"availability": availability}
            reason = hydrated.get("reason")
            if isinstance(reason, str) and reason:
                detail["reason"] = reason
            expires_at = hydrated.get("expires_at_epoch")
            if isinstance(expires_at, (int, float)):
                detail["expires_at_epoch"] = expires_at
            if availability != "available":
                return None, 0, identity, {}, detail
            content = hydrated.get("content")
            semantic_object = (
                content.get("semantic_object") if isinstance(content, dict) else None
            )
            if not isinstance(semantic_object, dict):
                detail["reason"] = "object_projection_missing"
                return None, 0, identity, {}, detail
            ref = str(semantic_object.get("grounding_ref") or "").strip()
            if not ref:
                raise BrowserSemanticOperationContractError("exact_match_grounding_ref_missing")
            return ref, 1, identity, {}, detail
        if "fallback" in identity:
            # M2-B B15: fallback keys resolve ONLY inside the declared
            # world_version's own bundle - never against a fresh snapshot
            # (a shifted ordinal must never silently match).
            return self._ground_fallback(session_id, identity)
        snapshot_result = self._snapshot(session_id)
        objects = [obj for obj in snapshot_result.get("objects", []) if isinstance(obj, dict)]
        matches = [obj for obj in objects if self._matches_identity(obj, identity)]
        # EVO-20261020-91de7f8c: the window above is bounded by model projection
        # order (first N projected objects); identity addressing must reach the
        # full canonical list, otherwise elements like a footer publish button
        # on a ~1550-object editor page can never be grounded by {kind,name}.
        # On a non-unique window match, search the same snapshot's full object
        # list and surface it in the receipt for candidate projection.
        if len(matches) != 1:
            search = self._identity_search_safe(session_id, identity)
            if search:
                snapshot_result["identity_search"] = search
            if len(matches) == 0 and isinstance(search, dict) and search.get("total") == 1:
                found = search.get("objects") or []
                if len(found) == 1 and isinstance(found[0], dict):
                    ref = str(found[0].get("grounding_ref") or "").strip()
                    if ref:
                        return ref, 1, identity, snapshot_result, {
                            "matched_via": "identity_search_full_list"
                        }
            return None, len(matches), identity, snapshot_result, {}
        ref = str(matches[0].get("grounding_ref") or "").strip()
        if not ref:
            raise BrowserSemanticOperationContractError("exact_match_grounding_ref_missing")
        return ref, 1, identity, snapshot_result, {}

    _FALLBACK_STALE_GUIDANCE = (
        "fallback 键跨 world_version 失效（stable_within 已过）；"
        "请重新 browser_perceive(action=snapshot) 取新快照，"
        "并使用新回执中的 fallback_key + 新 world_version 重新寻址。"
    )

    def _ground_fallback(
        self, session_id: str, identity: dict[str, Any]
    ) -> tuple[str | None, int, dict[str, Any], dict[str, Any], dict[str, Any]]:
        """M2-B B15 (DESIGN-20261027 §7.3.3): resolve a fallback key strictly
        inside the DECLARED world_version's immutable bundle.

        Matching against the declared bundle makes cross-version drift
        impossible to satisfy silently: an expired/unknown version, a key
        that no longer matches, or a post-resolution world change all fail
        deterministically with an explicit stale annotation + guidance
        (never a silent hit on a shifted ordinal).
        """
        world_version = str(identity.get("fallback_world_version") or "")
        probe = {
            key: value
            for key, value in identity.items()
            if key in {"kind", "role", "fallback", "frame_token"}
        }
        note: dict[str, Any] = {
            "key": identity.get("fallback"),
            "stable_within": world_version,
            "guidance": self._FALLBACK_STALE_GUIDANCE,
        }
        try:
            bundle = self._perception.store.load_snapshot_bundle(
                session_id, world_version
            )
            objects = [
                obj
                for obj in list(bundle.get("objects") or [])
                if isinstance(obj, dict)
            ]
        except (ValueError, PermissionError) as exc:
            note["status"] = "stale"
            note["reason"] = f"{type(exc).__name__}: {exc}"
            return None, 0, identity, {}, {
                "fallback": note,
                "halt_reason": "fallback_world_version_stale",
            }
        matches = [obj for obj in objects if self._matches_fallback(obj, probe)]
        if len(matches) != 1:
            note["status"] = "ambiguous" if matches else "stale"
            return None, len(matches), identity, {}, {
                "fallback": note,
                "halt_reason": (
                    "fallback_ambiguous"
                    if matches
                    else "fallback_key_not_in_world_version"
                ),
            }
        ref = str(matches[0].get("grounding_ref") or "").strip()
        if not ref:
            raise BrowserSemanticOperationContractError("exact_match_grounding_ref_missing")
        note["status"] = "matched"
        return ref, 1, identity, {}, {"fallback": note}

    @classmethod
    def _matches_fallback(cls, obj: dict[str, Any], probe: dict[str, Any]) -> bool:
        """Fallback probe = kind/role/frame_token + attributes.fallback_key."""
        attrs = obj.get("attributes")
        attrs = attrs if isinstance(attrs, dict) else {}
        if attrs.get("fallback_key") != probe.get("fallback"):
            return False
        if str(obj.get("kind") or "") != str(probe.get("kind") or ""):
            return False
        if "role" in probe and attrs.get("role") != probe["role"]:
            return False
        if "frame_token" in probe:
            expected_frame = probe["frame_token"]
            observed_frame = obj.get("frame_token")
            if expected_frame is None:
                if observed_frame is not None:
                    return False
            elif observed_frame != expected_frame:
                return False
        return True

    def _ground_page(self, session_id: str, target: Any) -> tuple[str, dict[str, Any]]:
        if target != {"kind": "page"}:
            raise BrowserSemanticOperationContractError("page_target_contract_mismatch")
        # R5 快路径：同步 JS dialog 冻结 renderer，fresh capture 只能烧满
        # recv 超时（实测 ~20s）。探针确认 dialog 打开 ⇒ 直接用地板 ref
        # （只读、无新观察），不再尝试 capture；无既有世界则确定性契约
        # 失败——"无观察不 mutation"保持原语义（不伪造世界）。
        if self._dialog_open_facts() is not None:
            fallback = getattr(self._perception, "latest_page_resource_ref", None)
            latest_ref = fallback(session_id) if callable(fallback) else None
            if latest_ref:
                return str(latest_ref), {}
            raise BrowserSemanticOperationContractError(
                "dialog_open_no_prior_world: dialog 已打开但本会话无既有世界，"
                "无法在不观察的情况下定位页面"
            )
        try:
            snapshot_result = self._snapshot(session_id)
        except MultiPageAmbiguityError:
            # binding decision - never auto-resolved from a stale world
            raise
        except RuntimeError as exc:
            if "capture_channel_degraded" not in str(exc):
                raise
            # B5 fix (R2 end-to-end, TASK-009 2026-10-28 §6): a synchronous
            # JS dialog freezes the renderer - a fresh capture can only burn
            # its full recv timeout, which used to make browser_operate
            # do=dialog structurally impossible exactly when it is needed
            # (the page cannot render; that is a fact, not a failure). Fall
            # back to the session's latest persisted world (read-only); the
            # adapter still runs its own precondition (light-mode probe) and
            # the actuator stays pinned to the exact bound target. With no
            # prior world the original failure propagates unchanged
            # ("no observation, no mutation" stays intact).
            fallback = getattr(self._perception, "latest_page_resource_ref", None)
            latest_ref = fallback(session_id) if callable(fallback) else None
            if not latest_ref:
                raise
            return str(latest_ref), {}
        ref = str(snapshot_result.get("resource_ref") or "").strip()
        if not ref:
            raise BrowserSemanticOperationContractError("page_resource_ref_missing")
        return ref, snapshot_result

    @staticmethod
    def _base_receipt() -> dict[str, Any]:
        return {
            "schema": "smc.bounded_semantic_operation_receipt.v0.1",
            "domain": "browser",
            "execution_status": "running",
            "task_completion": "not_evaluated",
            "clauses": [],
            "halt_reason": None,
            "retry": {"attempt_count": 1, "automatic_retry_performed": False},
        }

    @staticmethod
    def _validate_clauses(raw: Any) -> list[dict[str, Any]]:
        if not isinstance(raw, list) or not (1 <= len(raw) <= _MAX_CLAUSES):
            raise BrowserSemanticOperationContractError("clauses_count_out_of_bounds")
        if not all(isinstance(item, dict) for item in raw):
            raise BrowserSemanticOperationContractError("clause_must_be_object")
        return [dict(item) for item in raw]

    # Phase3 M3（G4 审查 P0-1 修复）：clauses 是 dict 列表（_validate_clauses 契约），
    # 本方法必须用 .get 而非 getattr 访问——初版 getattr 对 dict 恒缺省，登记变死代码。
    # target 取 args.url（navigate）或 target 标识（click 等），D6：不含页面正文。
    _MUTATION_SE_VERBS = frozenset({"navigate", "click", "set_text", "append_text", "select", "type", "upload", "press_key", "hover", "dialog"})

    @classmethod
    def _register_mutation_side_effects(cls, clauses: list[dict], session_id: str) -> int:
        """把本请求中的 mutation 子句登记进副作用面；返回登记数（观测面 fail-open 由调用方兜底）."""
        from llm_loop.core.loop.side_effects import SideEffectRegistry

        n = 0
        for cl in clauses:
            verb = str(cl.get("verb", "") or "")
            if verb not in cls._MUTATION_SE_VERBS:
                continue
            args = cl.get("args") or {}
            raw_tgt = args.get("url") or cl.get("target") or cl.get("name") or ""
            if isinstance(raw_tgt, dict):
                # target 是结构化寻址对象：取可读标识（name/url/kind），D6：不序列化整个对象
                raw_tgt = raw_tgt.get("name") or raw_tgt.get("url") or raw_tgt.get("kind") or ""
            tgt = raw_tgt
            SideEffectRegistry.instance().register(
                session_id,
                "browser_operate",
                f"{verb}:{str(tgt)[:80]}",
                "browser_mutation",
                revocable=False,
                detail="不可自动撤销；停止后须人工核验页面态",
            )
            n += 1
        return n

    @classmethod
    def _short_target_to_clause_target(cls, raw: Any) -> dict[str, Any]:
        if not isinstance(raw, dict):
            raise BrowserSemanticOperationContractError("short_target_must_be_object")
        if "grounding_ref" in raw:
            # EVO-20261010-1e06d6b4 (B): ref-only addressing; mixing with
            # kind/name/role is rejected deterministically.
            if set(raw) != {"grounding_ref"}:
                raise BrowserSemanticOperationContractError("short_target_fields_mismatch")
            ref = str(raw.get("grounding_ref") or "").strip()
            if not ref:
                raise BrowserSemanticOperationContractError("short_target_grounding_ref_missing")
            return {"kind": "object", "grounding_ref": ref}
        if not set(raw).issubset(_IDENTITY_KEYS):
            raise BrowserSemanticOperationContractError("short_target_fields_mismatch")
        if "kind" not in raw:
            raise BrowserSemanticOperationContractError("short_target_kind_missing")
        # EVO-20261010-1e06d6b4 (A): exactly one name addressing key.  Missing
        # both keeps the legacy fields-mismatch error; supplying both is the
        # new deterministic conflict error.
        if "name" in raw and "name_normalized" in raw:
            raise BrowserSemanticOperationContractError("short_target_name_addressing_conflict")
        # M2-B B15: the fallback pair is a third addressing form (never mixed
        # with a name key; both members required together).
        fallback_present = "fallback" in raw
        world_present = "fallback_world_version" in raw
        if fallback_present != world_present:
            raise BrowserSemanticOperationContractError("short_target_fallback_pair_incomplete")
        if fallback_present and ("name" in raw or "name_normalized" in raw):
            raise BrowserSemanticOperationContractError("short_target_fallback_name_conflict")
        if not fallback_present and "name" not in raw and "name_normalized" not in raw:
            raise BrowserSemanticOperationContractError("short_target_fields_mismatch")
        identity: dict[str, Any] = {}
        for key in ("kind", "name", "name_normalized", "role", "fallback", "fallback_world_version"):
            if key not in raw:
                continue
            value = str(raw.get(key) or "").strip()
            if not value:
                raise BrowserSemanticOperationContractError(f"short_target_{key}_missing")
            identity[key] = value
        if "frame_token" in raw:
            # M2-B B8: null = main frame; non-empty string = child frame token.
            frame_token = raw.get("frame_token")
            if frame_token is None:
                identity["frame_token"] = None
            else:
                token = str(frame_token or "").strip()
                if not token:
                    raise BrowserSemanticOperationContractError(
                        "short_target_frame_token_invalid"
                    )
                identity["frame_token"] = token
        return {"kind": "object", "identity": identity}

    @classmethod
    def _compile_short_steps(cls, raw: Any) -> list[dict[str, Any]]:
        if not isinstance(raw, list) or not (1 <= len(raw) <= _MAX_CLAUSES):
            raise BrowserSemanticOperationContractError("steps_count_out_of_bounds")
        clauses: list[dict[str, Any]] = []
        for step in raw:
            if not isinstance(step, dict):
                raise BrowserSemanticOperationContractError("step_must_be_object")
            if "do" in step:
                verb = str(step.get("do") or "").strip()
                if verb == "navigate":
                    clauses.append(_navigate_step_clause(step))
                    continue
                if verb == "click":
                    if set(step) != {"do", "target"}:
                        raise BrowserSemanticOperationContractError("click_step_fields_mismatch")
                    clauses.append({
                        "kind": "mutate",
                        "verb": "click",
                        "target": cls._short_target_to_clause_target(step.get("target")),
                        "args": {},
                    })
                    continue
                if verb in {"set_text", "append_text"}:
                    if set(step) != {"do", "target", "text"}:
                        raise BrowserSemanticOperationContractError("text_step_fields_mismatch")
                    clauses.append({
                        "kind": "mutate",
                        "verb": "fill",
                        "target": cls._short_target_to_clause_target(step.get("target")),
                        "args": {
                            "text": str(step.get("text") or ""),
                            "mode": "replace" if verb == "set_text" else "append",
                        },
                    })
                    continue
                if verb == "select":
                    if set(step) != {"do", "target", "value"}:
                        raise BrowserSemanticOperationContractError("select_step_fields_mismatch")
                    clauses.append({
                        "kind": "mutate",
                        "verb": "select",
                        "target": cls._short_target_to_clause_target(step.get("target")),
                        "args": {"value": str(step.get("value") or "")},
                    })
                    continue
                if verb == "scroll":
                    if set(step) != {"do", "target", "delta_pages"}:
                        raise BrowserSemanticOperationContractError("scroll_step_fields_mismatch")
                    delta = step.get("delta_pages")
                    if isinstance(delta, bool) or not isinstance(delta, (int, float)):
                        raise BrowserSemanticOperationContractError("scroll_delta_pages_invalid")
                    clauses.append({
                        "kind": "mutate",
                        "verb": "scroll",
                        "target": cls._short_target_to_clause_target(step.get("target")),
                        "args": {"delta_pages": delta},
                    })
                    continue
                if verb == "upload":
                    # M1 B1: policy runs at compile time; see _upload_step_clause.
                    clauses.append(_upload_step_clause(cls, step))
                    continue
                if verb == "type":
                    # M1 B2: see _type_step_clause (empty text = explicit no-op).
                    clauses.append(_type_step_clause(cls, step))
                    continue
                if verb == "press_key":
                    # M2-A B3: see _press_key_step_clause (blacklist at compile time).
                    clauses.append(_press_key_step_clause(cls, step))
                    continue
                if verb == "hover":
                    # M2-A B4: see _hover_step_clause (zero-arg object verb).
                    clauses.append(_hover_step_clause(cls, step))
                    continue
                if verb == "dialog":
                    # M2-A B5: see _dialog_step_clause (closed action set).
                    clauses.append(_dialog_step_clause(step))
                    continue
                if verb == "wait_text":
                    # MF wait_text (helper extracted verbatim in M2-A).
                    clauses.append(_wait_text_step_clause(step))
                    continue
                if verb == "wait":
                    # Canonical model-facing path: ordinary state condition.  This is a
                    # closed deterministic alias into the already-qualified Predicate
                    # primitive, not natural-language interpretation or target inference.
                    if "until" in step:
                        required = {"do", "target", "until"}
                        if not required.issubset(step) or not set(step).issubset(
                            required | {"within_ms"}
                        ):
                            raise BrowserSemanticOperationContractError("wait_step_fields_mismatch")
                        prop = str(step.get("until") or "").strip()
                        if prop not in _MODEL_FRIENDLY_WAIT_STATES:
                            raise BrowserSemanticOperationContractError("wait_until_not_supported")
                        timeout = step.get("within_ms", _MODEL_FRIENDLY_DEFAULT_WAIT_MS)
                        if (
                            isinstance(timeout, bool)
                            or not isinstance(timeout, int)
                            or not (1 <= timeout <= 60_000)
                        ):
                            raise BrowserSemanticOperationContractError("wait_timeout_invalid")
                        clauses.append({
                            "kind": "wait",
                            "target": cls._short_target_to_clause_target(step.get("target")),
                            "property": prop,
                            "operator": "eq",
                            "value": True,
                            "timeout_ms": timeout,
                            "interval_ms": min(_MODEL_FRIENDLY_WAIT_INTERVAL_MS, timeout),
                        })
                        continue

                    # Compatibility-only path for MF-5.1 / historical deterministic
                    # callers.  It is intentionally not provider-visible.
                    required = {"do", "target", "property", "value", "within_ms"}
                    if not required.issubset(step) or not set(step).issubset(required | {"operator"}):
                        raise BrowserSemanticOperationContractError("wait_step_fields_mismatch")
                    prop = str(step.get("property") or "").strip()
                    operator = str(step.get("operator") or "eq").strip()
                    if prop not in {
                        "exists", "enabled", "checked", "selected", "expanded",
                        "focused", "editable", "name", "value_text",
                    }:
                        raise BrowserSemanticOperationContractError("wait_property_not_supported")
                    if operator not in {"eq", "contains", "prefix", "suffix", "ge", "le"}:
                        raise BrowserSemanticOperationContractError("wait_operator_not_supported")
                    timeout = step.get("within_ms")
                    if isinstance(timeout, bool) or not isinstance(timeout, int) or not (1 <= timeout <= 60000):
                        raise BrowserSemanticOperationContractError("wait_timeout_invalid")
                    clauses.append({
                        "kind": "wait",
                        "target": cls._short_target_to_clause_target(step.get("target")),
                        "property": prop,
                        "operator": operator,
                        "value": step.get("value"),
                        "timeout_ms": timeout,
                        "interval_ms": min(_MODEL_FRIENDLY_WAIT_INTERVAL_MS, timeout),
                    })
                    continue
                raise BrowserSemanticOperationContractError("short_operation_not_supported")

            if "wait" in step:
                if set(step) != {"wait", "within_ms"}:
                    raise BrowserSemanticOperationContractError("wait_step_fields_mismatch")
                wait = step.get("wait")
                if not isinstance(wait, dict) or "target" not in wait:
                    raise BrowserSemanticOperationContractError("wait_contract_mismatch")
                allowed_properties = {
                    "exists", "enabled", "checked", "selected", "expanded",
                    "focused", "editable", "name", "value_text"
                }
                allowed_operators = {"eq", "contains", "prefix", "suffix", "ge", "le"}
                # Provider-facing MF wire is target+property+value(+operator).  Accept the
                # earlier one-property shorthand only as a deterministic local compatibility
                # path for the MF-1 RED fixture; it is not exposed in ``parameters``.
                if {"property", "value"}.issubset(wait):
                    if not set(wait).issubset({"target", "property", "value", "operator"}):
                        raise BrowserSemanticOperationContractError("wait_fields_mismatch")
                    prop = str(wait.get("property") or "").strip()
                    value = wait.get("value")
                    operator = str(wait.get("operator") or "eq").strip()
                else:
                    predicates = [key for key in wait if key != "target"]
                    if len(predicates) != 1:
                        raise BrowserSemanticOperationContractError("wait_requires_one_predicate")
                    prop = predicates[0]
                    value = wait[prop]
                    operator = "eq"
                if prop not in allowed_properties:
                    raise BrowserSemanticOperationContractError("wait_property_not_supported")
                if operator not in allowed_operators:
                    raise BrowserSemanticOperationContractError("wait_operator_not_supported")
                timeout = step.get("within_ms")
                if isinstance(timeout, bool) or not isinstance(timeout, int) or not (1 <= timeout <= 60000):
                    raise BrowserSemanticOperationContractError("wait_timeout_invalid")
                clauses.append({
                    "kind": "wait",
                    "target": cls._short_target_to_clause_target(wait.get("target")),
                    "property": prop,
                    "operator": operator,
                    "value": value,
                    "timeout_ms": timeout,
                    "interval_ms": min(250, timeout),
                })
                continue
            raise BrowserSemanticOperationContractError("step_discriminator_missing")
        return clauses

    @classmethod
    def _candidate_projection(cls, snapshot_result: Any) -> dict[str, Any]:
        """Bounded miss-receipt candidate list (EVO-20261010-1e06d6b4).

        When exact identity matching fails, echo up to
        ``_MAX_CANDIDATE_PROJECTION`` observed objects with both addressing
        forms (raw ``name`` and derived ``name_normalized``) plus their
        ``grounding_ref`` so the model can pick form A or form B explicitly
        on the next call.  Pure observation: no re-ranking, no scoring, no
        retry.
        """
        objects = (
            snapshot_result.get("objects")
            if isinstance(snapshot_result, dict)
            else None
        ) or []
        if not isinstance(objects, list):
            objects = []
        items: list[dict[str, Any]] = []
        for obj in objects[:_MAX_CANDIDATE_PROJECTION]:
            if not isinstance(obj, dict):
                continue
            attributes = obj.get("attributes")
            if not isinstance(attributes, dict):
                attributes = {}
            entry: dict[str, Any] = {
                "grounding_ref": obj.get("grounding_ref"),
                "kind": obj.get("kind"),
                # M2-B B8: frame ownership of each candidate so a cross-frame
                # miss receipt lets the model qualify the next address.
                "frame_token": obj.get("frame_token"),
            }
            for key in ("name", "name_normalized", "fallback_key", "fallback_stable_within"):
                value = attributes.get(key)
                if isinstance(value, str):
                    entry[key] = value
            items.append(entry)
        # EVO-20261020-91de7f8c: when the window missed but a full-list
        # identity search produced matches, those matches are the actionable
        # candidates — put them first so the model can retry with the exact
        # grounding_ref even when the object lies beyond the projection window.
        if isinstance(snapshot_result, dict):
            search = snapshot_result.get("identity_search")
            if isinstance(search, dict):
                seen = {item.get("grounding_ref") for item in items}
                extra: list[dict[str, Any]] = []
                for raw in search.get("objects") or []:
                    if not isinstance(raw, dict):
                        continue
                    ref = raw.get("grounding_ref")
                    if ref in seen:
                        continue
                    seen.add(ref)
                    extra.append(
                        {
                            "grounding_ref": ref,
                            "kind": raw.get("kind"),
                            # 2026-10-29 B8 残项收口：identity_search 结果（perception 侧
                            # 已带 frame_token）前置进候选窗口时必须与 in-window 条目
                            # 同形，否则子帧候选拿到 grounding_ref 也无法用于跨帧消歧。
                            "frame_token": raw.get("frame_token"),
                            **{
                                key: raw[key]
                                for key in ("name", "name_normalized")
                                if isinstance(raw.get(key), str)
                            },
                        }
                    )
                items[:0] = extra[:_MAX_CANDIDATE_PROJECTION]
                items = items[:_MAX_CANDIDATE_PROJECTION]
        return {
            "count": len(objects),
            "returned": len(items),
            "max_projection": _MAX_CANDIDATE_PROJECTION,
            "items": items,
        }

    def _blocked_grounding(
        self,
        *,
        index: int,
        kind: str,
        verb: str,
        identity: dict[str, Any] | None,
        exact_count: int,
        ground_detail: dict[str, Any],
        snapshot_result: dict[str, Any],
    ) -> tuple[dict[str, Any], str]:
        """Blocked-clause receipt + halt reason for a failed grounding.

        EVO-20261010-1e06d6b4: deterministic miss receipts carry either the
        snapshot candidate list (identity addressing) or the hydrate
        availability detail (ref addressing) so the model can re-ground
        explicitly instead of guessing.  M2-B B15 adds the fallback stale
        annotation path; M2-B extraction (verbatim semantics, one builder
        shared by the mutate and wait clause loops).
        """
        blocked: dict[str, Any] = {
            "index": index,
            "kind": kind,
            "identity": identity,
            "exact_match_count": exact_count,
            "status": "blocked",
        }
        if verb:
            blocked["verb"] = verb
        probe_identity = identity if isinstance(identity, dict) else {}
        if "grounding_ref" in probe_identity:
            blocked["grounding_availability"] = ground_detail
            return blocked, (
                "grounding_ref_"
                f"{ground_detail.get('availability', 'unavailable')}"
            )
        if "fallback" in probe_identity:
            blocked["fallback_addressing"] = ground_detail.get("fallback")
            return blocked, str(
                ground_detail.get("halt_reason")
                or f"exact_identity_match_count:{exact_count}"
            )
        blocked["candidates"] = self._candidate_projection(snapshot_result)
        return blocked, f"exact_identity_match_count:{exact_count}"

    def _compact_projection(
        self, session_id: str, full_receipt: dict[str, Any], receipt_ref: str
    ) -> dict[str, Any]:
        execution_status = str(full_receipt.get("execution_status") or "halted")
        clauses = [x for x in list(full_receipt.get("clauses") or []) if isinstance(x, dict)]
        status = "completed" if execution_status == "clauses_exhausted" else "halted"
        compact: dict[str, Any] = {
            "schema": "smc.browser_semantic_operation_compact_receipt.v0.1",
            "status": status,
            "steps_executed": len(clauses),
            "task_completion": "not_evaluated",
            "receipt_ref": receipt_ref,
            "automatic_retry": False,
        }
        halt_reason = full_receipt.get("halt_reason")
        if status == "halted":
            reason = str(halt_reason or "halted")
            if reason == "exact_identity_match_count:0":
                reason = "target_not_found"
            elif reason.startswith("exact_identity_match_count:"):
                reason = "ambiguous_target"
            compact["halt_reason"] = reason
        last = clauses[-1] if clauses else {}
        if "exact_match_count" in last:
            compact["match_count"] = last.get("exact_match_count")
        # EVO-20261010-1e06d6b4: surface the blocked clause's miss evidence in
        # the compact receipt too - the candidate list (identity addressing) or
        # hydrate availability (ref addressing) is what the model needs to
        # re-ground explicitly on the next call.
        if isinstance(last.get("candidates"), dict):
            compact["candidates"] = last["candidates"]
        if isinstance(last.get("grounding_availability"), dict):
            compact["grounding_availability"] = last["grounding_availability"]
        # M2-B B15: surface the fallback stale annotation + guidance on the
        # compact receipt too (blocked and dispatch-failure paths alike).
        if isinstance(last.get("fallback_addressing"), dict):
            compact["fallback_addressing"] = last["fallback_addressing"]
        action_receipt = last.get("action_receipt")
        if isinstance(action_receipt, dict):
            after_version = action_receipt.get("after_version")
            if after_version:
                compact["world_version"] = after_version
            observed = action_receipt.get("observed_effects")
            if isinstance(observed, dict) and observed.get("diff_ref"):
                diff_ref = str(observed["diff_ref"])
                compact["diff_ref"] = diff_ref
                inline_summary = observed.get("diff_summary")
                if isinstance(inline_summary, dict) and inline_summary.get("comparable") is True:
                    # FR-5b: the terminal receipt already carries the
                    # field-name granularity summary derived from the same
                    # diff document, so counting no longer requires a hydrate
                    # round trip — and the model sees the id/field-name list
                    # inline. Pre-FR-5b receipts (no summary key) and
                    # non-comparable diffs fall through to the hydrate path.
                    def _inline_total(section: Any) -> int | None:
                        return section.get("total") if isinstance(section, dict) else None

                    compact["delta"] = {
                        "ref": diff_ref,
                        "comparable": True,
                        "scope_relation": str(inline_summary.get("scope_relation") or "unknown"),
                        "complete": bool(inline_summary.get("complete")),
                        "reasons": [
                            str(reason)
                            for reason in list(inline_summary.get("reasons") or [])[:8]
                        ],
                        "counts": {
                            "created": _inline_total(inline_summary.get("created")),
                            "removed": _inline_total(inline_summary.get("removed")),
                            "changed": _inline_total(inline_summary.get("changed")),
                        },
                        "diff_summary": inline_summary,
                    }
                else:
                    hydrated = self._perception.hydrate(session_id, diff_ref)
                    availability = str(hydrated.get("availability") or "unavailable")
                    content = hydrated.get("content")
                    if availability == "available" and isinstance(content, dict) and content.get(
                        "schema"
                    ) == "smc.semantic_diff.v0.1":
                        completeness = content.get("completeness")
                        completeness = completeness if isinstance(completeness, dict) else {}

                        def count_or_none(value: Any) -> int | None:
                            return len(value) if isinstance(value, list) else None

                        compact["delta"] = {
                            "ref": diff_ref,
                            "comparable": bool(content.get("comparable")),
                            "scope_relation": str(content.get("scope_relation") or "unknown"),
                            "complete": bool(completeness.get("complete")),
                            "reasons": [
                                str(reason)
                                for reason in list(completeness.get("reasons") or [])[:8]
                            ],
                            "counts": {
                                "created": count_or_none(content.get("created")),
                                "removed": count_or_none(content.get("removed")),
                                "changed": count_or_none(content.get("changed")),
                            },
                        }
                    else:
                        reason = str(hydrated.get("reason") or "projection_mismatch")
                        compact["delta"] = {
                            "ref": diff_ref,
                            "comparable": None,
                            "scope_relation": "unknown",
                            "complete": False,
                            "reasons": [f"diff_{availability}:{reason}"],
                            "counts": {"created": None, "removed": None, "changed": None},
                        }
            boundary_events = action_receipt.get("boundary_events")
            if isinstance(boundary_events, list) and boundary_events:
                compact["boundary_events"] = boundary_events
        # M1 B1/B2 echoes: keys exist only for upload/type clauses, so every
        # pre-M1 compact receipt stays byte-identical.
        _lift_m1_compact_echoes(compact, last, status)
        return compact

    def _fresh_current_page_origin(self, session_id: str) -> str:
        """Bound page's live origin from the page list (reflects navigate/redirect).

        Falls back to the last persisted snapshot when no live page binding is
        available. Unknown origin is returned as "" and callers fail closed.
        """
        controller = getattr(self, "_page_controller", None)
        if controller is not None:
            try:
                binding = controller.current_binding() if hasattr(controller, "current_binding") else None
                if isinstance(binding, dict) and binding.get("target_id"):
                    target = str(binding.get("target_id") or "")
                    for page in controller.list_pages() if hasattr(controller, "list_pages") else []:
                        if str(getattr(page, "page_id", "") or "") == target:
                            origin = url_origin(getattr(page, "url", ""))
                            if origin:
                                return origin
            except Exception:  # noqa: BLE001 - unreadable live page = unknown origin (fail closed)
                return ""
        return self._current_page_origin(session_id)

    def _current_page_origin(self, session_id: str) -> str:
        """读最近一次持久化 snapshot 的主帧 origin（只读、不捕捉）；不可得返回空。"""
        try:
            version = self._perception.latest_world_version(session_id)
            if not version:
                return ""
            bundle = self._perception.store.load_snapshot_bundle(session_id, version)
            frames = (bundle.get("private_capture") or {}).get("frames") or []
            for frame in frames:
                if isinstance(frame, dict) and not frame.get("frame_token"):
                    origin = url_origin(frame.get("url"))
                    if origin:
                        return origin
            for frame in frames:
                if isinstance(frame, dict):
                    origin = url_origin(frame.get("url"))
                    if origin:
                        return origin
        except Exception:  # noqa: BLE001 - 不可读按未知由调用方 fail-closed
            return ""
        return ""

    def execute_request(self, session_id: str, request: dict[str, Any]) -> dict[str, Any]:
        if not session_id:
            raise BrowserSemanticOperationContractError("session_id_missing")
        # EVO-20261007-11ae668f：显式 target_id ⇒ 本调用只执行换绑并返回回执，
        # mutation 由下一次不带 target_id 的调用发起（单一动作、复验分离）。
        request = dict(request)
        explicit_target_id = str(request.pop("target_id", "") or "").strip()
        if explicit_target_id:
            if self._page_controller is None:
                raise BrowserSemanticOperationContractError(
                    "page_controller_unavailable: target_id rebind not wired in this session"
                )
            try:
                rebound = self._page_controller.rebind(explicit_target_id)
            except PageTargetNotFoundError as exc:
                return {
                    "do": "rebind",
                    "status": "failed",
                    "reason": "target_not_found",
                    "target_id": exc.target_id,
                    "pages": [page.to_dict() for page in exc.pages],
                    "hint": (
                        "target_id 不在当前页面清单中；请从 pages 里选择确切 page_id 重试。"
                    ),
                }
            return {"do": "rebind", "status": "ok", "rebound": rebound}
        direct_verbs = {"navigate", "click", "set_text", "append_text", "select", "scroll", "type", "upload", "press_key", "hover", "dialog"}
        direct_model_friendly = isinstance(request.get("do"), str) and "steps" not in request
        historical_steps = set(request) == {"steps"}
        model_friendly = direct_model_friendly or historical_steps
        if direct_model_friendly:
            verb = str(request.get("do") or "").strip()
            if verb not in direct_verbs:
                raise BrowserSemanticOperationContractError("direct_operation_not_supported")
            clauses = self._validate_clauses(self._compile_short_steps([request]))
        elif historical_steps:
            # Historical MF-5.x compatibility path.  It is deliberately absent from the
            # provider schema so old evidence remains mechanically replayable without
            # teaching batching/wait syntax to the model.
            clauses = self._validate_clauses(self._compile_short_steps(request["steps"]))
        elif set(request) == {"clauses"}:
            # Legacy/internal primitive retained for deterministic historical qualification
            # and backend reuse.  It is no longer the provider-facing MF schema.
            clauses = self._validate_clauses(request["clauses"])
        else:
            raise BrowserSemanticOperationContractError("operation_fields_mismatch")
        # RULE-AI-39：有效 envelope.browser.origins 时限制导航目标与当前页动作 origin。
        # 每个 mutate 子句执行前都重新读取当前页 origin（不缓存请求前值），
        # navigate 后到别的 origin（含重定向落地）时后续子句会被拒绝。
        _upload_roots, _allowed_origins, _env_id = delivery_browser_capabilities(session_id)
        # Phase3 M3（G3）：浏览器 mutation 是不可自动撤销的外部副作用
        # （external_unknown 面）。登记失败不阻断操作（观测面 fail-open）。
        # D6：target 只含动词+目标标识（url/name 截断），不含页面正文。
        try:
            from llm_loop.core.run_context import current_session_id

            self._register_mutation_side_effects(clauses, current_session_id.get() or "")
        except Exception:  # noqa: BLE001 — 副作用登记是观测面，失败不得阻断浏览器操作
            logger.warning("browser 副作用登记失败（观测面 fail-open）", exc_info=True)
        receipt = self._base_receipt()

        def finalize() -> dict[str, Any]:
            if not model_friendly:
                return receipt
            receipt_ref = self._receipt_store.persist(session_id, receipt)
            return self._compact_projection(session_id, receipt, receipt_ref)

        for index, clause in enumerate(clauses, start=1):
            kind = str(clause.get("kind") or "")
            if kind == "mutate":
                if set(clause) != {"kind", "verb", "target", "args"}:
                    raise BrowserSemanticOperationContractError("mutate_clause_fields_mismatch")
                verb = str(clause.get("verb") or "")
                if verb not in _MUTATION_VERBS:
                    raise BrowserSemanticOperationContractError("mutation_verb_not_supported")
                args = clause.get("args")
                if not isinstance(args, dict):
                    raise BrowserSemanticOperationContractError("mutation_args_must_be_object")
                if _allowed_origins:
                    if verb == "navigate":
                        _target_url = str(args.get("url") or "")
                        if url_origin(_target_url) not in _allowed_origins:
                            raise BrowserSemanticOperationContractError("delivery_origin_not_allowed")
                    else:
                        _live_origin = self._fresh_current_page_origin(session_id)
                        if not _live_origin:
                            raise BrowserSemanticOperationContractError("delivery_origin_unknown")
                        if _live_origin not in _allowed_origins:
                            raise BrowserSemanticOperationContractError("delivery_origin_not_allowed")
                if verb in _PAGE_SCOPED_VERBS:
                    target_ref, _ = self._ground_page(session_id, clause.get("target"))
                    exact_count = 1
                    identity: dict[str, str] | None = None
                else:
                    target_ref, exact_count, identity, snapshot_result, ground_detail = (
                        self._ground_object(session_id, clause.get("target"))
                    )
                    if exact_count != 1 or target_ref is None:
                        blocked_clause, halt_reason = self._blocked_grounding(
                            index=index,
                            kind=kind,
                            verb=verb,
                            identity=identity,
                            exact_count=exact_count,
                            ground_detail=ground_detail,
                            snapshot_result=snapshot_result,
                        )
                        receipt["clauses"].append(blocked_clause)
                        receipt["halt_reason"] = halt_reason
                        receipt["execution_status"] = "halted"
                        return finalize()
                action_receipt = self._semantic_execute.execute_request(
                    session_id,
                    {"verb": verb, "target_ref": target_ref, "args": dict(args)},
                )
                clause_receipt = _mutate_clause_receipt(
                    index, kind, verb, identity, exact_count, args, action_receipt
                )
                receipt["clauses"].append(clause_receipt)
                if action_receipt.get("status") != "ok":
                    receipt["execution_status"] = "halted"
                    receipt["halt_reason"] = f"action_receipt_status:{action_receipt.get('status')}"
                    return finalize()
                if _env_id:
                    try:
                        from llm_loop.config import load_settings
                        from llm_loop.core.delivery_authorization import DeliveryAuthorizationStore

                        DeliveryAuthorizationStore(str(load_settings().audit_dir)).record_use(
                            _env_id,
                            "browser",
                            f"browser_operate:{verb}",
                            detail=f"origins={','.join(_allowed_origins) or '-'}",
                            session_id=session_id,
                        )
                    except Exception:  # noqa: BLE001 - 审计 best-effort 不影响已执行动作
                        pass
                boundary_events = action_receipt.get("boundary_events")
                # The actuator has already mechanically classified these as Browser
                # boundary events.  A model-declared navigate is an explicit structural
                # transition and may continue with fresh grounding.  Any boundary caused
                # by another mutation is undeclared world-structure change: stop before
                # interpreting or executing a later semantic step.
                if verb != "navigate" and isinstance(boundary_events, list) and boundary_events:
                    receipt["execution_status"] = "halted"
                    receipt["halt_reason"] = "undeclared_structural_transition"
                    return finalize()
                continue

            if kind == "wait":
                required = {
                    "kind",
                    "target",
                    "property",
                    "operator",
                    "value",
                    "timeout_ms",
                    "interval_ms",
                }
                if set(clause) != required:
                    raise BrowserSemanticOperationContractError("wait_clause_fields_mismatch")
                target_ref, exact_count, identity, snapshot_result, ground_detail = (
                    self._ground_object(session_id, clause.get("target"))
                )
                if exact_count != 1 or target_ref is None:
                    blocked_clause, halt_reason = self._blocked_grounding(
                        index=index,
                        kind=kind,
                        verb="",
                        identity=identity,
                        exact_count=exact_count,
                        ground_detail=ground_detail,
                        snapshot_result=snapshot_result,
                    )
                    receipt["clauses"].append(blocked_clause)
                    receipt["halt_reason"] = halt_reason
                    receipt["execution_status"] = "halted"
                    return finalize()
                wait_result = self._wait_object.execute_request(
                    session_id,
                    {
                        "object_ref": target_ref,
                        "property": clause["property"],
                        "operator": clause["operator"],
                        "value": clause["value"],
                        "timeout_ms": clause["timeout_ms"],
                        "interval_ms": clause["interval_ms"],
                    },
                )
                if wait_result.status != ToolResultStatus.SUCCESS:
                    receipt["clauses"].append(
                        {
                            "index": index,
                            "kind": kind,
                            "identity": identity,
                            "exact_match_count": 1,
                            "status": "blocked",
                            "wait_status": wait_result.status.value,
                            "wait_error": wait_result.error_detail,
                        }
                    )
                    receipt["execution_status"] = "halted"
                    receipt["halt_reason"] = "typed_wait_failed"
                    return finalize()
                wait_doc = json.loads(wait_result.content)
                predicate_result = dict(wait_doc.get("predicate_result") or {})
                observed = str(predicate_result.get("result") or "indeterminate")
                receipt["clauses"].append(
                    {
                        "index": index,
                        "kind": kind,
                        "identity": identity,
                        "exact_match_count": 1,
                        "status": "satisfied" if observed == "satisfied" else "blocked",
                        "predicate": wait_doc.get("predicate"),
                        "predicate_result": predicate_result,
                        "observation": wait_doc.get("observation"),
                    }
                )
                if observed != "satisfied":
                    receipt["execution_status"] = "halted"
                    receipt["halt_reason"] = f"predicate_result:{observed}"
                    return finalize()
                continue

            raise BrowserSemanticOperationContractError("clause_kind_not_supported")

        receipt["execution_status"] = "clauses_exhausted"
        return finalize()

    def execute(self, **kwargs: Any) -> ToolResult:
        session_id = str(self._session_id_getter() or "").strip()
        try:
            receipt = self.execute_request(session_id, dict(kwargs))
        except BrowserSemanticOperationContractError as exc:
            return ToolResult(
                status=ToolResultStatus.FAILURE,
                content=(
                    "[browser_operate] contract rejected; "
                    f"reason={exc}; no automatic retry/rebind/target substitution."
                ),
                tool_call_id="",
                tool_name=self.name,
                error_type=type(exc).__name__,
                error_detail=str(exc),
            )
        except MultiPageAmbiguityError as exc:
            # EVO-20261007-11ae668f：多页且未显式指定 target ⇒ 确定性失败 + 只读页面清单；
            # 绝不自动选页执行 mutation。
            payload = {
                "action": "page_list",
                "reason": "multi_page_ambiguity",
                "hint": (
                    "CDP 端点当前暴露多个 page 且无已建绑定；mutation 未执行。"
                    "请决策后用 browser_perceive / browser_operate 携带显式 "
                    "target_id=<page_id> 换绑，再发起操作。"
                ),
                "pages": [page.to_dict() for page in exc.pages],
                "page_count": len(exc.pages),
            }
            return ToolResult(
                status=ToolResultStatus.FAILURE,
                content=json.dumps(payload, ensure_ascii=False, indent=2),
                tool_call_id="",
                tool_name=self.name,
                error_type=type(exc).__name__,
                error_detail=str(exc),
            )
        except Exception as exc:  # noqa: BLE001 - implementation/backend faults are explicit tool errors.
            return ToolResult(
                status=ToolResultStatus.ERROR,
                content=(
                    "[browser_operate] operation error; no automatic replay. "
                    f"error_type={type(exc).__name__}; error={exc}"
                ),
                tool_call_id="",
                tool_name=self.name,
                error_type=type(exc).__name__,
                error_detail=str(exc),
            )
        return ToolResult(
            status=ToolResultStatus.SUCCESS,
            content=json.dumps(receipt, ensure_ascii=False, sort_keys=True, indent=1),
            tool_call_id="",
            tool_name=self.name,
        )
