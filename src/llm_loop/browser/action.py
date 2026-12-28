"""SMC Browser Phase 1 mutation orchestration and append-only ActionReceipts.

This layer owns only mechanical dispatch boundaries.  It never decides whether an
action advances or completes a user task, never chooses a substitute target, and never
replays a mutation automatically.
"""

from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import stat
import threading
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any, NamedTuple, Protocol
from urllib.parse import urlparse

from llm_loop.browser.channel_binding import extract_browser_ws_uuid
from llm_loop.browser.perception import BrowserPerceptionAdapter, diff_summary_for_receipt
from llm_loop.config import _raw_env
from llm_loop.core.run_context import current_task_execution, current_workspace_root
from llm_loop.core.tool_execution_journal import current_effect_mutation_authority
from llm_loop.net_guard import browser_allowed_hosts, check_url

_MUTATION_CONTRACT: dict[str, dict[str, Any]] = {
    "click": {"version_scopes": {"object"}, "args": set()},
    "fill": {"version_scopes": {"object"}, "args": {"text", "mode"}},
    "select": {"version_scopes": {"object"}, "args": {"value"}},
    "navigate": {"version_scopes": {"resource"}, "args": {"url"}},
    "scroll": {"version_scopes": {"object"}, "args": {"delta_pages"}},
    # M1 (DESIGN-20261027 B1/B2): two additive object verbs. The six frozen
    # verbs above are byte-identical to the pre-M1 contract.
    "type": {"version_scopes": {"object"}, "args": {"text"}},
    "upload": {"version_scopes": {"object"}, "args": {"paths"}},
    # M2-A (DESIGN-20261027 B3): page-level key chord verb. Resource scope:
    # the key events land on the host-bound page's focused element, so the
    # precondition is the page grounding, exactly like navigate.
    "press_key": {"version_scopes": {"resource"}, "args": {"keys"}},
    # M2-A (DESIGN-20261027 B4): object verb; zero-arg pointer move whose
    # only actuation is one Input.dispatchMouseEvent(mouseMoved).
    "hover": {"version_scopes": {"object"}, "args": set()},
    # M2-A (DESIGN-20261027 B5): page-scoped dialog verb; "prompt_text" is a
    # documented v1 simplification (see the dev report deviation note).
    "dialog": {"version_scopes": {"resource"}, "args": {"action"}},
}
_TERMINAL = frozenset({"ok", "failed", "rejected"})

# M1 B1 (DESIGN-20261027 §4.1/§5.5, delegation order): upload path policy runs
# entirely in Python BEFORE any CDP request. Check order per contract:
#   realpath -> allow_roots -> existence -> regular file -> per-file size -> count.
# Error codes are the design-book codes (path_not_allowed / path_not_found /
# too_large / not_regular_file); the two count/text bounds get deterministic
# codes of the same vocabulary (paths_count_invalid / type_text_too_long).
_UPLOAD_MAX_FILES = 8
_UPLOAD_MAX_FILE_BYTES_DEFAULT = 100 * 1024 * 1024
_TYPE_MAX_TEXT_LENGTH = 2000
_TYPE_PREVIEW_LENGTH = 20


def _default_upload_root() -> str:
    return os.path.realpath(str(current_workspace_root.get() or os.getcwd()))


def url_origin(url: Any) -> str:
    """URL → scheme://host[:port] origin；非 http(s) 或无 host 返回空串."""
    parsed = urlparse(str(url or "").strip())
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return ""
    return f"{parsed.scheme}://{parsed.netloc}"


def delivery_browser_capabilities(session_id: str = "") -> tuple[list[str], list[str], str]:
    """返回当前会话有效 envelope 的 (upload_roots, origins, envelope_id)。

    任一绑定不满足/不可读 → 空（fail-closed，不扩大默认权限）。
    """
    try:
        from llm_loop.config import load_settings
        from llm_loop.core.autonomy_mandate import AutonomyMandateStore, effective_status
        from llm_loop.core.delivery_authorization import DeliveryAuthorizationStore
        from llm_loop.core.run_context import current_session_id
        from llm_loop.introspection.goal import GoalStore

        sid = str(session_id or current_session_id.get() or "")
        if not sid:
            return [], [], ""
        audit = str(load_settings().audit_dir)
        ident = GoalStore(audit).active_identity(sid)
        if not ident:
            return [], [], ""
        gid, gen = ident
        mandate = AutonomyMandateStore(audit).latest(sid, gid, gen)
        if not mandate or effective_status(mandate) != "active":
            return [], [], ""
        env = DeliveryAuthorizationStore(audit).resolve_active(
            session_id=sid,
            goal_id=gid,
            goal_generation=gen,
            mandate_id=str(mandate.get("mandate_id") or ""),
            capability="browser",
        )
        if not env:
            return [], [], ""
        browser = (env.get("capabilities") or {}).get("browser") or {}
        roots = [str(r) for r in (browser.get("upload_roots") or []) if str(r or "")]
        origins = [str(o) for o in (browser.get("origins") or []) if str(o or "")]
        return roots, origins, str(env.get("envelope_id") or "")
    except Exception:  # noqa: BLE001 - 授权不可读按未授权
        return [], [], ""


def upload_allow_roots() -> list[str]:
    """Allowed upload roots: env override, else the current workspace root.

    fix(P2-2, review-M1): a configured entry that resolves to the filesystem
    root (os.sep) would silently allow every absolute host path, so such
    entries are rejected here; when nothing valid remains the default
    workspace root applies (fail-bounded, same posture as
    upload_max_file_bytes). The env key is host-owned configuration — no
    in-session model path can write it.

    fix(gate2, review-M1): reads route through the sanctioned access layer
    ``config._raw_env`` (same pattern as tools/mcp_auth.py: 环境访问点收口，
    不直读 os.environ); literal keys at the call site stay auditable.
    Semantics are unchanged: unset/empty -> "" -> default workspace root.

    RULE-AI-39: 有效会话 envelope.browser.upload_roots 追加到允许根（仍按
    realpath 边界匹配，根 "/" 被拒绝）。
    """
    raw = _raw_env("LFL_BROWSER_UPLOAD_ALLOW_ROOTS").strip()
    if not raw:
        roots = [_default_upload_root()]
    else:
        resolved = [os.path.realpath(item.strip()) for item in raw.split(",") if item.strip()]
        bounded = [item for item in resolved if item != os.sep]
        # every configured entry was a filesystem root: fall back to the default
        # workspace root instead of allowing the whole host.
        roots = [_default_upload_root()] if resolved and not bounded else bounded
    extra_roots, _origins, _env_id = delivery_browser_capabilities()
    for root in extra_roots:
        real = os.path.realpath(root)
        if real != os.sep and real not in roots:
            roots.append(real)
    return roots


def upload_max_file_bytes() -> int:
    # fix(gate2, review-M1): sanctioned env access layer (same as
    # upload_allow_roots above); unset/empty/invalid -> default bound.
    raw = _raw_env("LFL_BROWSER_UPLOAD_MAX_FILE_BYTES").strip()
    try:
        value = int(raw)
    except ValueError:
        return _UPLOAD_MAX_FILE_BYTES_DEFAULT
    return value if value > 0 else _UPLOAD_MAX_FILE_BYTES_DEFAULT


def resolve_upload_paths(paths: list[str]) -> list[str]:
    """Canonicalize upload paths (symlinks resolved) for validation + dispatch."""
    return [os.path.realpath(str(item)) for item in paths]


# M2-A B3 (DESIGN-20261027 §4.1/§5.1, U5): the host-destroying chord blacklist
# is a hardcoded constant, not configuration - exactly the four verb-table
# additions of this milestone share this single policy function at three
# enforcement points (semantic_operation compile -> adapter _validate ->
# cdp actuator boundary), mirroring the M1 upload_paths_policy_error pattern.
#   key_not_allowed : the chord would close/quit/switch the host tab or app
#                     (Meta+W/Q/T/N/S/P/H/M, Meta+`, Meta+Tab, Meta+Space,
#                      Ctrl+Meta+Q, Meta+Shift+Q, Escape+Meta-class system keys)
#   key_args_invalid: not a single-key-or-modifier-chord string (empty, >32
#                     chars, two non-modifier tokens, duplicate modifier).
_PRESS_KEY_ALIASES = {
    "cmd": "meta",
    "command": "meta",
    "meta": "meta",
    "ctrl": "control",
    "control": "control",
    "alt": "alt",
    "option": "alt",
    "shift": "shift",
}
_PRESS_KEY_META_BLOCKED_KEYS = frozenset(
    {"w", "q", "t", "n", "s", "p", "h", "m", "tab", "space", "`", "backquote", "backtick"}
)


#: B-03（DESIGN v1.1 §3.6）：命名键闭集——策略层与 CDP 键表共用同一真值。
#: token 一律小写；单字符（字母/数字/可打印符号）不在本表也合法；
#: 闭集之外的多字符键名不允许（投递前确定性拒绝，零 CDP）。
PRESS_KEY_NAMED_TOKENS: frozenset[str] = frozenset({
    "`", "backquote", "backtick",
    "backspace", "delete", "enter", "escape", "tab", "space",
    "arrowleft", "arrowup", "arrowright", "arrowdown",
    "home", "end", "pageup", "pagedown",
    *(f"f{i}" for i in range(1, 13)),
})


def parse_key_chord(raw: Any) -> tuple[tuple[str, ...], str] | tuple[None, None]:
    """Split "Meta+A" into canonical modifiers + key; (None, None) = invalid.

    Contract: exactly one non-modifier key token plus 0..4 distinct modifier
    tokens. Modifiers normalize through _PRESS_KEY_ALIASES (Cmd->Meta,
    Ctrl->Control); the key token lowercases. Anything else - empty input,
    a chord longer than 32 chars, two keys, a repeated modifier - is invalid.
    """
    if not isinstance(raw, str) or not raw.strip() or len(raw) > 32:
        return None, None
    tokens = [token.strip() for token in raw.split("+") if token.strip()]
    if not tokens:
        return None, None
    modifiers: list[str] = []
    key = ""
    for token in tokens:
        canonical = _PRESS_KEY_ALIASES.get(token.lower())
        if canonical is not None:
            if canonical in modifiers:
                return None, None
            modifiers.append(canonical)
            continue
        if key:
            return None, None
        key = token.lower()
    if not key:
        return None, None
    return tuple(sorted(modifiers)), key


def press_key_policy_error(keys: Any) -> str | None:
    """Validate a key chord; None means accepted, else a deterministic code.

    Any failure here must surface as a deterministic rejection code before the
    dispatcher is reached (no snapshot, no grounding, no CDP request).
    """
    modifiers, key = parse_key_chord(keys)
    if modifiers is None or not key:
        return "key_args_invalid"
    if "meta" in modifiers and key in _PRESS_KEY_META_BLOCKED_KEYS:
        # Meta+Q already covers Ctrl+Meta+Q and Meta+Shift+Q (same key token).
        return "key_not_allowed"
    if "meta" in modifiers and key == "escape":
        # Escape+Meta-class system chords (incl. Meta+Alt+Esc) close app-level
        # UI irreversibly from the page's point of view.
        return "key_not_allowed"
    if len(key) != 1 and key not in PRESS_KEY_NAMED_TOKENS:
        # B-03（§3.6）：闭集外多字符键名（如 notakey）不允许——键表无法
        # 产出规范 DOM 键值，投递前确定性拒绝（零 CDP 请求）。
        return "key_not_allowed"
    return None


def upload_paths_policy_error(paths: Any) -> str | None:
    """Validate upload paths in the contract order; None means accepted.

    Any failure here must surface as a deterministic rejection code and the
    dispatcher must never be reached for this action (no CDP request).
    """
    if not isinstance(paths, list) or not all(
        isinstance(item, str) and item.strip() for item in paths
    ):
        return "upload_args_invalid"
    roots = upload_allow_roots()
    max_bytes = upload_max_file_bytes()
    for raw in paths:
        resolved = os.path.realpath(raw)
        if not any(
            resolved == root or resolved.startswith(root + os.sep) for root in roots
        ):
            return "path_not_allowed"
        if not os.path.exists(resolved):
            return "path_not_found"
        try:
            mode = os.stat(resolved).st_mode
        except OSError:
            return "path_not_found"
        if not stat.S_ISREG(mode):
            # directories, devices, sockets, FIFOs all rejected here
            return "not_regular_file"
        if os.path.getsize(resolved) > max_bytes:
            return "too_large"
    if not 1 <= len(paths) <= _UPLOAD_MAX_FILES:
        return "paths_count_invalid"
    return None


def upload_paths_facts(paths: list[str]) -> list[dict[str, Any]]:
    """Per-file mechanical facts for receipts: ok/name/size/mime (no full paths)."""
    facts: list[dict[str, Any]] = []
    for raw in paths:
        resolved = os.path.realpath(str(raw))
        entry: dict[str, Any] = {"ok": os.path.isfile(resolved), "name": os.path.basename(resolved)}
        try:
            entry["size"] = os.path.getsize(resolved)
        except OSError:
            entry["size"] = None
        entry["mime"] = mimetypes.guess_type(resolved)[0] or "application/octet-stream"
        facts.append(entry)
    return facts


_ARGS_NORMALIZATION_RULES = {"verb_wrapper_unwrap"}


def _valid_args_normalization(field: Any) -> bool:
    """Machine-authored receipt field; never part of the model-owned surface."""
    if not isinstance(field, dict) or set(field) != {"applied", "rule"}:
        return False
    if not isinstance(field["applied"], bool):
        return False
    if field["applied"]:
        return isinstance(field["rule"], str) and field["rule"] in _ARGS_NORMALIZATION_RULES
    return field["rule"] is None


def _session_hash(session_id: str) -> str:
    return hashlib.sha256(session_id.encode("utf-8")).hexdigest()


def _action_hash(action_id: str) -> str:
    return hashlib.sha256(action_id.encode("utf-8")).hexdigest()


def _sha256_json(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _safe_arg_facts(
    verb: str,
    args: dict[str, Any],
    *,
    upload_files: list[str] | None = None,
) -> dict[str, Any]:
    """Return privacy-safe mechanical request facts; never persist sensitive values."""
    if verb == "fill":
        text = str(args.get("text") or "")
        return {
            "mode": str(args.get("mode") or ""),
            "text_length": len(text),
            "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        }
    if verb == "type":
        # M1 B2: same privacy shape as fill - length + digest only, never the
        # text itself (the 20-char preview is model-facing compact output only).
        text = str(args.get("text") or "")
        return {
            "text_length": len(text),
            "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        }
    if verb == "upload":
        # M1 B1: basename + size + content sha256 per file; full paths are
        # never persisted (T1 mitigation alongside the allow_roots gate).
        # fix(P0-1, review-M1): content reads happen only on the re-verified
        # resolved absolute paths (upload_files), taken AFTER the pre-dispatch
        # recheck in execute(); the reservation fingerprint uses
        # _fingerprint_arg_facts instead, so a file swapped inside the
        # validate->dispatch window can never get its digest persisted.
        raw_paths = args.get("paths")
        resolved_paths = (
            list(upload_files)
            if upload_files is not None
            else (
                [os.path.realpath(str(item)) for item in raw_paths]
                if isinstance(raw_paths, list)
                else []
            )
        )
        files: list[dict[str, Any]] = []
        for resolved in resolved_paths:
            fact: dict[str, Any] = {"name": os.path.basename(resolved)}
            try:
                fact["size"] = os.path.getsize(resolved)
                with open(resolved, "rb") as handle:
                    digest = hashlib.sha256()
                    for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                        digest.update(chunk)
                fact["sha256"] = digest.hexdigest()
            except OSError:
                fact["size"] = None
                fact["sha256"] = None
            files.append(fact)
        return {"files": files}
    if verb == "select":
        value = str(args.get("value") or "")
        return {
            "value_length": len(value),
            "value_sha256": hashlib.sha256(value.encode("utf-8")).hexdigest(),
        }
    if verb == "navigate":
        url = str(args.get("url") or "")
        return {
            "url_length": len(url),
            "url_sha256": hashlib.sha256(url.encode("utf-8")).hexdigest(),
        }
    if verb == "press_key":
        # M2-A B3: key names are not user content (bounded, no free text);
        # echoing the chord verbatim keeps receipts replay-auditable.
        return {"keys": str(args.get("keys") or "")}
    if verb == "dialog":
        # M2-A B5: the action word only; the dialog message itself is page
        # content and never persisted here.
        return {"action": str(args.get("action") or "")}
    if verb == "scroll":
        return {"delta_pages": args.get("delta_pages")}
    return {}


def _fingerprint_arg_facts(verb: str, args: dict[str, Any]) -> dict[str, Any]:
    """Reservation-fingerprint facts: declared action shape only, zero file I/O.

    fix(P0-1, review-M1): the fingerprint is computed right after _validate,
    i.e. inside the attacker-controlled swap window (validate -> captures ->
    dispatch). Reading file contents there would digest a swapped sensitive
    file into the persisted reservation marker. Content digests are now taken
    exclusively from re-verified resolved paths at dispatch-grounding time
    (_safe_arg_facts(upload_files=...)); the fingerprint digests the DECLARED
    path strings instead, which keeps duplicate-action detection a pure
    function of the declared action.
    """
    if verb == "upload":
        raw_paths = args.get("paths")
        declared = [str(item) for item in raw_paths] if isinstance(raw_paths, list) else []
        return {
            "files": [
                {
                    "name": os.path.basename(item),
                    "declared_sha256": hashlib.sha256(item.encode("utf-8")).hexdigest(),
                }
                for item in declared
            ]
        }
    return _safe_arg_facts(verb, args)


def _dispatch_safe_arg_facts(
    verb: str,
    action: dict[str, Any],
    dispatch_args: dict[str, Any],
) -> dict[str, Any]:
    """fix(P0-1): upload content digests are taken from the re-verified
    resolved paths only (after the upload recheck), never from the declared
    path strings still sitting in the action contract.
    """
    return _safe_arg_facts(
        verb,
        dict(action["args"]),
        upload_files=(dispatch_args.get("paths") if verb == "upload" else None),
    )


def _dispatch_error_reason(exc: Exception, reasons: list[str]) -> str:
    """M2-A: actuator contract rejections (duck-typed error_code, e.g.
    key_not_allowed / element_not_visible / dialog_not_open) produced no side
    effect by construction, so they surface their stable code instead of the
    ambiguous-outcome marker; every other dispatch error stays ambiguous."""
    code = getattr(exc, "error_code", None)
    if isinstance(code, str) and code:
        return code
    reasons.append("dispatch_outcome_ambiguous")
    return f"dispatch_error:{type(exc).__name__}"


def _landing_url_key(url: str) -> tuple[Any, ...]:
    """R2-7: normalization key for comparing requested vs landed URLs.

    Ignores the fragment, lowercases scheme/host, and treats an empty path as
    "/" so a plain ``https://example.com`` -> ``https://example.com/`` hop is
    NOT misreported as a redirect. Any genuinely different host/path still
    compares unequal and triggers the landing recheck.
    """
    try:
        p = urlparse(str(url or ""))
        return (
            p.scheme.lower(),
            (p.hostname or "").lower(),
            p.port,
            p.path or "/",
            p.params,
            p.query,
        )
    except ValueError:
        return (str(url or ""),)


@dataclass(frozen=True)
class BrowserDispatchResult:
    """Mechanical actuator acknowledgement, not task success."""

    acknowledged: bool
    boundary_events: tuple[dict[str, Any], ...] = ()
    completeness_reasons: tuple[str, ...] = ("boundary_detector_non_exhaustive",)
    # M2 B-01 (T-16): input pipeline marker for fill dispatches
    # (insert_text | legacy_degraded); None for verbs without a pipeline.
    input_pipeline: str | None = None
    # M2 B-05: scoped scroll fact (scope/before/after/max) so the receipt
    # carries the actual scrolling target instead of a silent page no-op.
    scroll_fact: dict[str, Any] | None = None
    # M2 B-01: honest readback verification fact when the landed DOM value
    # differs from the intended one (maxlength truncation, controlled
    # component reversion). None means verified-equal (or not applicable).
    readback: dict[str, Any] | None = None


class BrowserCaptureBackend(Protocol):
    def capture(self) -> dict[str, Any]: ...


class BrowserMutationActuator(Protocol):
    def dispatch(
        self,
        *,
        verb: str,
        physical_target: str | None,
        args: dict[str, Any],
    ) -> BrowserDispatchResult: ...


class BrowserActionReceiptStore:
    """Append-only, session-fenced Browser ActionReceipt journal.

    A small internal reservation record prevents concurrent duplicate action_id dispatch.
    Canonical receipts remain immutable JSONL revisions with monotonic receipt_seq.
    """

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).expanduser()
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def _dir(self, session_id: str, action_id: str) -> Path:
        return self.root / _session_hash(session_id) / _action_hash(action_id)

    def _receipt_path(self, session_id: str, action_id: str) -> Path:
        return self._dir(session_id, action_id) / "receipts.jsonl"

    def reserve(self, session_id: str, action_id: str, action_fingerprint: str) -> bool:
        if not session_id or not action_id:
            raise ValueError("session_id and action_id are required")
        directory = self._dir(session_id, action_id)
        directory.mkdir(parents=True, exist_ok=True)
        marker = directory / "reservation.json"
        with self._lock:
            try:
                fd = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                return False
            try:
                payload = {
                    "owner_session_sha256": _session_hash(session_id),
                    "action_id_sha256": _action_hash(action_id),
                    "action_fingerprint": action_fingerprint,
                }
                os.write(fd, json.dumps(payload, sort_keys=True).encode("utf-8"))
                os.fsync(fd)
            finally:
                os.close(fd)
            return True

    def _next_seq(self, session_id: str, action_id: str) -> int:
        history = self.list_action(session_id, action_id)
        return int(history[-1]["receipt_seq"]) + 1 if history else 1

    def append(self, session_id: str, action_id: str, receipt: dict[str, Any]) -> dict[str, Any]:
        if receipt.get("action_id") != action_id:
            raise ValueError("receipt action_id mismatch")
        path = self._receipt_path(session_id, action_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        lock_path = path.with_name("receipts.lock")
        with self._lock, lock_path.open("a+", encoding="utf-8") as lock_handle:
            try:
                import fcntl
            except ImportError:  # pragma: no cover - process-local lock remains on Windows.
                fcntl = None  # type: ignore[assignment]
            if fcntl is not None:
                fcntl.flock(lock_handle.fileno(), fcntl.LOCK_EX)
            try:
                seq = self._next_seq(session_id, action_id)
                doc = dict(receipt)
                doc["receipt_seq"] = seq
                doc["receipt_id"] = f"rcp_{_action_hash(action_id)[:16]}_{seq:04d}"
                line = json.dumps(doc, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                with path.open("a", encoding="utf-8") as handle:
                    handle.write(line + "\n")
                    handle.flush()
                    os.fsync(handle.fileno())
                return doc
            finally:
                if fcntl is not None:
                    fcntl.flock(lock_handle.fileno(), fcntl.LOCK_UN)

    def list_action(self, session_id: str, action_id: str) -> list[dict[str, Any]]:
        path = self._receipt_path(session_id, action_id)
        if not path.is_file():
            return []
        docs: list[dict[str, Any]] = []
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        for line in lines:
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(item, dict) and item.get("action_id") == action_id:
                docs.append(item)
        return docs

    def persist_dispatch_grounding(
        self,
        session_id: str,
        action_id: str,
        *,
        action_fingerprint: str,
        verb: str,
        physical_target: str | None,
        safe_args: dict[str, Any],
        before_version: str,
    ) -> str:
        directory = self._dir(session_id, action_id)
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / "dispatch.json"
        ref = f"grounding://browser-action/v0.1/{_action_hash(action_id)}/dispatch"
        doc = {
            "schema": "smc.browser_action_dispatch_grounding.v0.1",
            "owner_session_sha256": _session_hash(session_id),
            "action_id_sha256": _action_hash(action_id),
            "action_fingerprint": action_fingerprint,
            "verb": verb,
            "physical_target_sha256": (
                hashlib.sha256(str(physical_target).encode("utf-8")).hexdigest()
                if physical_target is not None
                else None
            ),
            "args": safe_args,
            "before_version": before_version,
        }
        if path.exists():
            raise FileExistsError("dispatch grounding already exists")
        tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
        try:
            tmp.write_text(
                json.dumps(doc, ensure_ascii=False, sort_keys=True, indent=2),
                encoding="utf-8",
            )
            os.replace(tmp, path)
        finally:
            with suppress(FileNotFoundError):
                tmp.unlink()
        return ref

    def hydrate_dispatch_grounding(
        self, session_id: str, action_id: str
    ) -> dict[str, Any] | None:
        path = self._dir(session_id, action_id) / "dispatch.json"
        if not path.is_file():
            return None
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if not isinstance(doc, dict) or doc.get("owner_session_sha256") != _session_hash(session_id):
            return None
        return doc


class _BeforeObservation(NamedTuple):
    """派发前观察结果：FR-1 门判定 + capture/light-mode 证据。"""

    guard_verdict: Any
    before_raw: dict[str, Any]
    before_version: str
    before_ref: str | None
    light_mode: bool
    rejected: Any


class BrowserActionAdapter:
    """Mechanical Browser mutation guard + single-dispatch receipt orchestrator."""

    def __init__(
        self,
        *,
        perception: BrowserPerceptionAdapter,
        receipt_store: BrowserActionReceiptStore,
        capture_backend: BrowserCaptureBackend,
        actuator: BrowserMutationActuator,
        guard_collector: Callable[[str], dict[str, Any]] | None = None,
        guard_enabled: bool = False,
        settle_enabled: bool = False,
        receipt_diff_summary_enabled: bool = False,
        receipt_diff_summary_cap: int = 32,
        review_authorizer: Callable[[str, dict[str, Any], dict[str, Any] | None, dict[str, Any]], Any] | None = None,
        dialog_state_probe: Callable[[], dict[str, Any]] | None = None,
    ) -> None:
        self.perception = perception
        self.receipt_store = receipt_store
        self.capture_backend = capture_backend
        self.actuator = actuator
        self._review_authorizer = review_authorizer  # P0-B physical dispatch fence
        # R5 dialog fast path: read-only observation probe (the mutation
        # actuator's dialog_state). Default None = byte-identical behavior
        # (the capture-failure fallback below stays the only light-mode entry).
        self.dialog_state_probe = dialog_state_probe
        # FR-1 local semantic guard (DESIGN-20261007-browser-semantic-guard).
        # Default off: the guard is an additive pre-dispatch gate; enabling it
        # must never change behavior for sessions that did not ask for it.
        self.guard_collector = guard_collector
        self.guard_enabled = bool(guard_enabled) and guard_collector is not None
        # FR-2 post-dispatch settle wait. Default off for the same NFR-3
        # reason: with the flag off the execute path is byte-identical to the
        # pre-FR-2 behavior (no settle round trip, no "wait" receipt field).
        self.settle_enabled = bool(settle_enabled)
        # FR-5b inline diff summary on the terminal receipt. Default off:
        # with the flag off the persisted receipt stays byte-identical to the
        # pre-FR-5b shape (no "diff_summary" key inside observed_effects).
        # Cap starts at 32; Q5 calibration may move the number only.
        self.receipt_diff_summary_enabled = bool(receipt_diff_summary_enabled)
        self.receipt_diff_summary_cap = max(1, int(receipt_diff_summary_cap))

    def _task_host_authorization_reason(self) -> str | None:
        """Verify a Host-only exact CDP binding and signed Task app scope.

        The model's scope_ref is intentionally never consulted. Both CDP hosts
        must share the factory-owned coordinator; the read-only host must have
        established the channel and the OS process/Chrome UUID are reattested
        on each check. The mutation host itself enforces coordinator matching
        when opening its session. A missing/real-profile/stale binding stays HOLD.
        """
        task = current_task_execution.get()
        if task is None:
            return None
        coordinator = getattr(self.capture_backend, "_binding_coordinator", None)
        if coordinator is None or coordinator is not getattr(self.actuator, "_binding_coordinator", None):
            return "task_browser_host_binding_unavailable"
        try:
            binding = coordinator.binding
            if binding is None:
                return "task_browser_host_binding_unavailable"
            argv_hash = str(binding.argv_sha256 or "")
            if (
                binding.verdict != "dedicated"
                or len(argv_hash) != 64
                or any(ch not in "0123456789abcdef" for ch in argv_hash)
                or not binding.browser_ws_uuid
                or not binding.target_id
                or not binding.target_ws_url
            ):
                return "task_browser_host_attestation_unavailable"
            backend = self.capture_backend
            actuator = self.actuator
            if (
                getattr(backend, "_session", None) is None
                or getattr(backend, "_bound_target_id", None) != binding.target_id
                or getattr(backend, "_bound_websocket_url", None) != binding.target_ws_url
                or str(getattr(actuator, "_configured_target_id", "") or "")
                not in ("", binding.target_id)
            ):
                return "task_browser_host_binding_unavailable"
            if getattr(actuator, "_session", None) is not None and (
                getattr(actuator, "_bound_target_id", None) != binding.target_id
                or getattr(actuator, "_bound_websocket_url", None) != binding.target_ws_url
            ):
                return "task_browser_host_binding_unavailable"
            attest = getattr(backend, "_attest_fn", None)
            version_probe = getattr(backend, "_http_get_version_dict", None)
            debug_url = getattr(backend, "debug_base_url", None)
            if not callable(attest) or not callable(version_probe) or not isinstance(debug_url, str):
                return "task_browser_host_binding_unavailable"
            fresh = attest(debug_url)  # Host lsof/PID/native argv, not CDP self-report
            if getattr(fresh, "verdict", None) != "dedicated" or getattr(fresh, "argv_sha256", None) != argv_hash:
                return "task_browser_host_attestation_stale"
            version = version_probe(f"{debug_url}/json/version")
            if not isinstance(version, dict) or extract_browser_ws_uuid(
                str(version.get("webSocketDebuggerUrl") or "")
            ) != binding.browser_ws_uuid:
                return "task_browser_host_process_changed"
            # Lease identity is stable and pre-signable; the live process/target
            # identity is independently enforced by the fresh dedicated-profile
            # OS attestation and the shared immutable CDP channel binding above.
            # Never require the issuer to pre-sign a runtime-only process digest.
            authorize_app = getattr(task, "authorize_app", None)
            if not callable(authorize_app):
                return "task_browser_lease_unavailable"
            try:
                # CDP uses a dedicated OS-attested channel; this is not AX/TCC.
                # TaskExecution still verifies Host signature, parent, Lane CAS,
                # expiry and revocation on EVERY invocation.
                authorize_app(
                    "lfl.cdp.dedicated", verb="edit",
                    os_permission_granted=bool(
                        getattr(fresh, "argv_sha256", None)
                        and getattr(fresh, "verdict", None) == "dedicated"
                    ),
                    backend_supported=bool(callable(attest) and callable(version_probe)),
                )
            except Exception as exc:  # noqa: BLE001 - fail-closed signed-lease boundary
                return str(getattr(exc, "reason_code", "task_browser_lease_unavailable"))
            return None
        except Exception:  # noqa: BLE001 - incomplete Host evidence never grants authority
            return "task_browser_host_binding_unavailable"

    @staticmethod
    def _settle_mode(verb: str, semantic_object: dict[str, Any] | None) -> str:
        """Server-side fixed rule for the FR-2 settle predicate mode.

        Combobox-class clicks wait for "visible option appears" (200ms cap);
        everything else settles on the 2-rAF/50ms baseline. Misclassification
        is fail-safe: a missed combobox only loses the longer predicate and
        falls back to the baseline race.
        """
        if verb == "click" and isinstance(semantic_object, dict):
            kind = str(semantic_object.get("kind") or "")
            role = str((semantic_object.get("attributes") or {}).get("role") or "").strip().lower()
            # kind truth: the capture layer normalizes role=combobox elements
            # to kind="select" (_kind_for), so "select" is the post-merge
            # surface where combobox semantics actually live.
            if kind in {"select", "combobox"} or role in {"combobox", "listbox"}:
                return "combobox_options"
        return "raf_baseline"

    def _settle_after_dispatch(
        self, *, verb: str, semantic_object: dict[str, Any] | None, physical_target: str | None
    ) -> dict[str, Any]:
        """Run the FR-2 settle wait; degrade to an honest verdict, never raise.

        Settle is an observation-quality enhancement following a dispatch, not
        a safety gate: channel/actuator failures are recorded as
        verdict "unavailable" so the post-capture path proceeds exactly as it
        would have without FR-2.
        """
        mode = self._settle_mode(verb, semantic_object)
        settle = getattr(self.actuator, "settle", None)
        if not callable(settle):
            return {"schema": "smc.browser_wait_verdict.v0.1", "mode": mode, "verdict": "unavailable", "reason": "actuator_no_settle"}
        try:
            observed = settle(physical_target=physical_target, mode=mode)
            return observed if isinstance(observed, dict) else {
                "schema": "smc.browser_wait_verdict.v0.1",
                "mode": mode, "verdict": "unavailable", "reason": "settle_invalid_receipt",
            }
        except Exception as exc:  # noqa: BLE001 - settle must never break the dispatch path.
            return {"schema": "smc.browser_wait_verdict.v0.1", "mode": mode, "verdict": "unavailable", "reason": f"settle_error:{type(exc).__name__}"}

    @staticmethod
    def _validate(action: dict[str, Any]) -> str | None:
        required = {
            "schema",
            "domain",
            "scope_ref",
            "action_id",
            "verb",
            "target_id",
            "args",
            "args_normalization",
            "operation_class",
            "idempotency_class",
            "atomicity_class",
            "expected_version",
            "version_scope",
            "version_precondition",
        }
        if set(action) != required:
            return "semantic_action_fields_mismatch"
        if action.get("schema") != "smc.semantic_action.v0.1" or action.get("domain") != "browser":
            return "semantic_action_schema_mismatch"
        if any(not str(action.get(key) or "").strip() for key in ("scope_ref", "action_id", "target_id")):
            return "semantic_action_identity_missing"
        verb = str(action.get("verb") or "")
        contract = _MUTATION_CONTRACT.get(verb)
        if contract is None:
            return "verb_not_in_browser_mutation_profile"
        if action.get("operation_class") != "mutate":
            return "operation_class_mismatch"
        if action.get("idempotency_class") != "unknown":
            return "idempotency_class_mismatch"
        if action.get("atomicity_class") != "single_dispatch":
            return "atomicity_class_mismatch"
        if action.get("version_precondition") != "required":
            return "version_precondition_mismatch"
        if str(action.get("version_scope") or "") not in contract["version_scopes"]:
            return "version_scope_mismatch"
        if not str(action.get("expected_version") or ""):
            return "expected_version_missing"
        args = action.get("args")
        if not isinstance(args, dict) or set(args) != contract["args"]:
            return "args_contract_mismatch"
        if not _valid_args_normalization(action.get("args_normalization")):
            return "args_normalization_mismatch"
        if verb == "fill" and str(args.get("mode")) not in {"replace", "append"}:
            return "fill_mode_invalid"
        if verb in {"fill", "select", "navigate"}:
            key = {"fill": "text", "select": "value", "navigate": "url"}[verb]
            if not isinstance(args.get(key), str) or (verb == "navigate" and not args.get(key)):
                return f"{verb}_args_invalid"
        if verb == "navigate":
            parsed = urlparse(str(args.get("url") or ""))
            if parsed.scheme not in {"http", "https"} or not parsed.hostname:
                return "navigate_url_scheme_rejected"
            if parsed.username or parsed.password:
                return "navigate_url_credentials_rejected"
            # P1-2/S1-4（建议书 2026-10-25）：navigate 出站闸门（net_guard 单一事实源）。
            # 默认拒绝私网/回环/链路本地/保留/CGNAT/非全球单播目标；显式站点授权经
            # LFL_BROWSER_ALLOWED_HOSTS（逗号分隔，支持 `*.suffix`）。闸门自身异常
            # fail-closed：宁可拒绝导航，不可放行到本机/内网控制面。
            try:
                host_ok, host_reason = check_url(
                    str(args.get("url") or ""),
                    mode="browser",
                    allowed_hosts=browser_allowed_hosts(),
                )
            except Exception as exc:  # noqa: BLE001 — 判定内部异常必须拒绝导航
                return f"navigate_host_blocked:check_error:{type(exc).__name__}"
            if not host_ok:
                return f"navigate_host_blocked:{host_reason}"
        if verb == "scroll":
            delta = args.get("delta_pages")
            if isinstance(delta, bool) or not isinstance(delta, (int, float)):
                return "scroll_args_invalid"
        if verb == "type":
            # M1 B2: empty text is a valid explicit no-op (not an error); only
            # the >2000 bound is a deterministic rejection.
            text = args.get("text")
            if not isinstance(text, str):
                return "type_args_invalid"
            if len(text) > _TYPE_MAX_TEXT_LENGTH:
                return "type_text_too_long"
        if verb == "upload":
            # M1 B1: full path policy (realpath/allow_roots/existence/regular
            # file/size/count) - any failure rejects before any capture or CDP.
            return upload_paths_policy_error(args.get("paths"))
        if verb == "press_key":
            # M2-A B3: the chord blacklist re-runs here (defense in depth for
            # direct semantic_execute callers); compile-time already rejected.
            return press_key_policy_error(args.get("keys"))
        if verb == "dialog" and str(args.get("action") or "") not in {"accept", "dismiss"}:
            # M2-A B5: closed action vocabulary; the open/closed gate itself
            # lives in the actuator (drained dialog state).
            return "dialog_action_invalid"
        return None

    @staticmethod
    def _receipt_base(action: dict[str, Any]) -> dict[str, Any]:
        return {
            "schema": "smc.action_receipt.v0.1",
            "domain": "browser",
            "scope_ref": str(action.get("scope_ref") or "invalid"),
            "action_id": str(action.get("action_id") or "invalid"),
            "receipt_id": "pending",
            "receipt_seq": 0,
            "verb": str(action.get("verb") or "click"),
            "operation_class": str(action.get("operation_class") or "mutate"),
            "idempotency_class": str(action.get("idempotency_class") or "unknown"),
            "atomicity_class": str(action.get("atomicity_class") or "single_dispatch"),
            "target_id": str(action.get("target_id") or "invalid"),
            "args_normalization": (
                dict(action["args_normalization"])
                if _valid_args_normalization(action.get("args_normalization"))
                else {"applied": False, "rule": None}
            ),
            "status": "rejected",
            "before_version": None,
            "after_version": None,
            "observed_effects": {
                "diff_ref": None,
                "scope_transition_ref": None,
                "provisional": True,
            },
            "boundary_events": [],
            "grounding_refs": {"before": None, "after": None, "dispatch": None},
            "completeness": {"complete": False, "reasons": []},
            "predicate_result": None,
            "retry": {
                "attempt_count": 1,
                "automatic_retry_performed": False,
                "mechanism": None,
                "reason": None,
            },
        }

    def _dialog_open_confirmed(self, action: dict[str, Any]) -> bool:
        """R5：只读 dialog 探针是否确认 dialog 已打开（未接线/异常 ⇒ False ⇒ 原路径）。"""
        if str(action["verb"]) != "dialog" or not callable(self.dialog_state_probe):
            return False
        try:
            state = self.dialog_state_probe()
        except Exception:  # noqa: BLE001 - probe failure falls through to capture
            return False
        return isinstance(state, dict) and state.get("open") is True

    def _observe_before_dispatch(
        self, session_id: str, action: dict[str, Any]
    ) -> _BeforeObservation:
        """FR-1 语义门 + 派发前观察（全量 capture，或 dialog/导航的 light-mode 探测）。

        R5 快路径：探针确认 dialog 已打开且 verb=dialog 时，全量 capture 结构性不可行
        （同步 modal 冻结 renderer，capture 只能烧满 recv 超时后降级），直接进入既有
        light-mode 语义——browser-process 的 page-target 探测仍是机械存在门，
        before_version 取模型声明版本，探测失败照旧拒绝（不做静默降级）。
        探针未接线（默认）或异常 ⇒ 回落到原路径，与 R5 之前逐字节一致。

        拒绝时回执放进 `rejected`，由调用方原样返回。
        """
        guard_verdict = self._run_guard(session_id, action)
        if isinstance(guard_verdict, dict) and guard_verdict.get("verdict") == "reject":
            return _BeforeObservation(
                guard_verdict, {}, "", None, False,
                self._append_rejected(
                    session_id, action,
                    str(guard_verdict.get("reason") or "guard_rejected"),
                    guard=guard_verdict,
                ),
            )
        if self._dialog_open_confirmed(action):
            probe_page_target = getattr(self.capture_backend, "probe_page_target", None)
            if not callable(probe_page_target):
                return _BeforeObservation(
                    None, {}, "", None, False,
                    self._append_rejected(
                        session_id, action,
                        "pre_dispatch_observation_failed:dialog_open_fast_path"
                        "; lightweight_probe_unavailable",
                    ),
                )
            try:
                probe_page_target()
            except Exception as probe_exc:  # noqa: BLE001 - probe failure is a mechanical fact.
                return _BeforeObservation(
                    None, {}, "", None, False,
                    self._append_rejected(
                        session_id, action,
                        "pre_dispatch_observation_failed:dialog_open_fast_path"
                        f"; lightweight_probe_failed:{type(probe_exc).__name__}",
                    ),
                )
            return _BeforeObservation(
                None, {}, str(action["expected_version"]), None, True, None,
            )
        try:
            before_raw = self.capture_backend.capture()
            before_result = self.perception.snapshot(session_id, before_raw, projection_limit=1)
            before_snapshot = dict(before_result.get("snapshot") or {})
            before_version = str(before_snapshot.get("snapshot_id") or "")
            before_ref = str(before_snapshot.get("objects_ref") or "") or None
        except Exception as exc:  # noqa: BLE001 - observer failure is a mechanical rejection fact.
            # EVO-20260918-4766011b + M2-A B5：navigate/dialog 是资源级转换动词，前置只需
            # page target 存在；全量观察结构性失败时退回轻量探测，而不是砍掉唯一逃生动词。
            probe_page_target = getattr(self.capture_backend, "probe_page_target", None)
            if str(action["verb"]) in {"navigate", "dialog"} and callable(probe_page_target):
                try:
                    probe_page_target()
                except Exception as probe_exc:  # noqa: BLE001 - probe failure is a mechanical fact.
                    return _BeforeObservation(
                        None, {}, "", None, False,
                        self._append_rejected(
                            session_id, action,
                            f"pre_dispatch_observation_failed:{type(exc).__name__}"
                            f"; lightweight_probe_failed:{type(probe_exc).__name__}",
                        ),
                    )
                return _BeforeObservation(
                    None, {}, str(action["expected_version"]), None, True, None,
                )
            return _BeforeObservation(
                None, {}, "", None, False,
                self._append_rejected(
                    session_id, action,
                    f"pre_dispatch_observation_failed:{type(exc).__name__}",
                ),
            )
        return _BeforeObservation(guard_verdict, before_raw, before_version, before_ref, False, None)

    def _load_before_bundle_light_dialog(
        self, session_id: str, before_version: str
    ) -> tuple[dict[str, Any], str | None]:
        """R5 minimal compat (light_mode+dialog only): degrade a bundle miss to an
        empty mechanical floor and report the degradation.

        The lightweight assessment above already gates bundle availability, so a
        miss here can only be a sub-millisecond retention race, and dialog needs
        no object_grounding - an empty dict is a safe floor. Review P1-2
        (2026-10-28): the floor is a degradation, not a normal path, and it can
        only end in the deterministic navigate_page_target_mismatch rejection;
        the returned reason is carried onto that receipt instead of being
        swallowed silently (pre-R5 the exception surfaced).
        """
        try:
            return self.perception.store.load_snapshot_bundle(session_id, before_version), None
        except (ValueError, PermissionError) as exc:
            return {}, f"snapshot_bundle_unavailable:{type(exc).__name__}"

    def _append_rejected(
        self,
        session_id: str,
        action: dict[str, Any],
        reason: str,
        *,
        before_version: str | None = None,
        before_ref: str | None = None,
        guard: dict[str, Any] | None = None,
        extra_reasons: tuple[str, ...] = (),
    ) -> dict[str, Any]:
        receipt = self._receipt_base(action)
        receipt["status"] = "rejected"
        receipt["before_version"] = before_version
        receipt["grounding_refs"]["before"] = before_ref
        receipt["completeness"] = {"complete": False, "reasons": [reason, *extra_reasons]}
        receipt["retry"]["reason"] = reason
        if guard is not None:
            receipt["guard"] = guard
        return self.receipt_store.append(session_id, str(action["action_id"]), receipt)

    @staticmethod
    def _physical_target(bundle: dict[str, Any], target_id: str) -> str | None:
        identity = ((bundle.get("private_capture") or {}).get("identity") or {}).get(target_id)
        if not isinstance(identity, dict) or identity.get("stable") is not True:
            return None
        physical = str(identity.get("physical_id") or "").strip()
        if not physical:
            return None
        source = str(identity.get("source") or "")
        if source not in {"dom", "ax"}:
            return None
        return physical if physical.startswith("dom:") else f"dom:{physical}"

    def _run_guard(
        self, session_id: str, action: dict[str, Any]
    ) -> dict[str, Any] | None:
        """FR-1 pre-dispatch local semantic guard.

        None means not applicable (disabled, no collector, resource-level
        verb, unreadable baseline): the version mechanism stays the sole gate,
        exactly the pre-FR-1 behavior. Reject verdicts short-circuit before
        the full before-capture; a pass verdict may later exempt a version
        mismatch whose cause is provably outside the target's semantic
        neighborhood (animation/ads -- the false-invalidation class FR-1
        exists to absorb).
        """

        if not self.guard_enabled or self.guard_collector is None:
            return None
        verb = str(action["verb"])
        if verb not in {"click", "fill", "select", "scroll", "type", "upload", "hover"}:
            return None
        try:
            baseline = self.perception.guard_baseline(
                session_id, str(action["expected_version"]), str(action["target_id"])
            )
        except Exception:  # noqa: BLE001 - unreadable baseline degrades to version-only gate.
            return None
        if not isinstance(baseline, dict):
            return None
        physical_id = str(baseline.get("physical_id") or "")
        if not physical_id:
            return None
        try:
            raw = self.guard_collector(physical_id)
        except Exception as exc:  # noqa: BLE001 - any probe channel failure fails closed.
            return {
                "schema": "smc.browser_guard_verdict.v0.1",
                "domain": "browser",
                "verdict": "reject",
                "reason": f"guard_timeout:{type(exc).__name__}",
                "mismatched_layer": None,
                "occluded": False,
                "observed": {},
            }
        return self.perception.assess_guard(baseline=baseline, raw=raw)

    def _recheck_navigate_landing(self, *, requested_url: str) -> str | None:
        """R2-7 (red-team round 2 #7): post-navigate landing-URL recheck.

        The pre-dispatch gate only validates the URL the model ASKED for. A
        server-side 30x (or meta/JS hop) can move the page after the
        Page.navigate ack — classic public->loopback pivot onto the local web
        control plane. After an acknowledged navigate we therefore read the
        page's CURRENT url through the read-only page-target probe channel
        (same source as the lightweight pre-dispatch probe); when it differs
        from the request (normalized: fragment ignored, empty path == "/")
        the landed URL is re-run through net_guard.check_url(mode="browser")
        with the same allowlist/private policy. A rejected landing triggers a
        best-effort escape navigation to about:blank and a failure reason
        ("redirect_blocked:<net_guard reason>"); an accepted landing keeps
        the ok path. Channel honesty: backends without the probe keep the
        legacy behavior (no recheck possible); a probe that RAISES is
        fail-closed ("redirect_recheck_unavailable:<type>") rather than
        silently trusting an unobservable landing.
        """
        # 可选能力（`BrowserCaptureBackend` 契约里没有，旧后端也不实现）：
        # 显式声明探针形状，而不是依赖 getattr 的隐式 Any——契约本身是动态的，
        # 但动态边界应当写在类型上（下方 `info.get` 与 fail-closed 分支都依赖它）。
        probe: Callable[[], dict[str, Any]] | None = getattr(
            self.capture_backend, "probe_page_target", None
        )
        if not callable(probe):
            return None  # 旧捕获后端无只读探针：无从复检，维持既有行为
        try:
            info = probe() or {}
            current_url = str(info.get("url") or "")
        except Exception as exc:  # noqa: BLE001 - unreadable landing == unprovable safety
            return f"redirect_recheck_unavailable:{type(exc).__name__}"
        try:
            current_scheme = urlparse(current_url).scheme.lower()
        except ValueError:
            current_scheme = ""
        # 未落地（about:blank / 空串）：无外部落地面可观，交由后续观察如实暴露。
        if not current_url or current_scheme == "about":
            return None
        if _landing_url_key(current_url) == _landing_url_key(requested_url):
            return None
        try:
            landed_ok, landed_reason = check_url(
                current_url,
                mode="browser",
                allowed_hosts=browser_allowed_hosts(),
            )
        except Exception as exc:  # noqa: BLE001 — 复检通道异常 fail-closed
            return f"check_error:{type(exc).__name__}"
        if landed_ok:
            return None
        # 落地被拒：尽力中断暴露（about:blank）；逃生失败不影响失败回执本身。
        with suppress(Exception):  # noqa: BLE001 — best-effort escape
            self.actuator.dispatch(
                verb="navigate", physical_target=None, args={"url": "about:blank"}
            )
        return str(landed_reason or "blocked")

    def _recheck_upload_dispatch_args(
        self,
        verb: str,
        action: dict[str, Any],
        session_id: str,
        before_version: str,
        before_ref: str | None,
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        """fix(P0-1, review-M1 A2): re-verify the FINAL resolved upload paths
        right before any dispatch facts are taken and before the actuator is
        called.

        _validate approved the paths as DECLARED; the capture windows since
        then are attacker swap time (deterministic probe: a symlink flip
        inside the first capture hook used to send /private/etc/passwd
        straight to dispatch with status=ok). Re-resolved absolute paths go
        through the same policy once more; any failure rides the existing
        rejected path (zero dispatch, zero dispatch.json). Residual window:
        recheck -> browser file open (sub-millisecond); fd passing
        (openat/O_NOFOLLOW) is registered as an M2 follow-up.

        Returns ``(dispatch_args, None)`` on success, or
        ``(None, rejected_receipt)`` when the recheck rejects.
        """
        dispatch_args = dict(action["args"])
        if verb != "upload":
            return dispatch_args, None
        raw_paths = dispatch_args.get("paths")
        if isinstance(raw_paths, list):
            dispatch_args["paths"] = resolve_upload_paths(raw_paths)
        recheck_error = upload_paths_policy_error(dispatch_args.get("paths"))
        if recheck_error is not None:
            return None, self._append_rejected(
                session_id,
                action,
                recheck_error,
                before_version=before_version,
                before_ref=before_ref,
            )
        return dispatch_args, None

    def _post_dispatch_observation(
        self, session_id: str, before_version: str, dispatch_authority_lost: bool
    ) -> tuple[str | None, str | None, str | None, dict[str, Any] | None, list[str]]:
        """Post-dispatch after-observation + semantic diff (evidence only).

        Returns ``(after_version, after_ref, diff_ref, semantic_diff,
        post_reasons)``; an observation failure degrades evidence via
        post_reasons and never gates the receipt. Authority-lost dispatches
        skip the observation entirely (same semantics as the inline block).
        """
        after_version: str | None = None
        after_ref: str | None = None
        diff_ref: str | None = None
        semantic_diff: dict[str, Any] | None = None
        post_reasons: list[str] = []
        if dispatch_authority_lost:
            return after_version, after_ref, diff_ref, semantic_diff, post_reasons
        try:
            after_raw = self.capture_backend.capture()
            after_result = self.perception.snapshot(session_id, after_raw, projection_limit=1)
            after_snapshot = dict(after_result.get("snapshot") or {})
            after_version = str(after_snapshot.get("snapshot_id") or "") or None
            after_ref = str(after_snapshot.get("objects_ref") or "") or None
            if after_version is not None:
                diff = self.perception.diff(
                    session_id,
                    from_version=before_version,
                    to_version=after_version,
                )
                semantic_diff = diff
                diff_ref = str(diff.get("full_list_ref") or "") or None
                if not bool((diff.get("completeness") or {}).get("complete")):
                    post_reasons.extend(
                        str(x) for x in (diff.get("completeness") or {}).get("reasons", [])
                    )
        except Exception as exc:  # noqa: BLE001 - post-observation failure degrades evidence only.
            post_reasons.append(f"post_dispatch_observation_failed:{type(exc).__name__}")
        return after_version, after_ref, diff_ref, semantic_diff, post_reasons

    def execute(self, session_id: str, action: dict[str, Any]) -> dict[str, Any]:
        if not session_id:
            raise ValueError("session_id is required")
        # args_normalization is machine-authored and never part of the model-owned
        # surface (see _valid_args_normalization). The model-facing browser_action
        # tool legitimately omits it, so inject the canonical "not applied" default
        # instead of failing validation with semantic_action_fields_mismatch.
        if "args_normalization" not in action:
            action = {**action, "args_normalization": {"applied": False, "rule": None}}
        validation_error = self._validate(action)
        action_id = str(action.get("action_id") or "invalid")
        if validation_error is not None:
            # A canonical-shaped action with a cross-field mismatch gets a canonical
            # rejected receipt.  Inputs that cannot themselves be represented by the
            # frozen ActionReceipt schema are protocol errors rather than fake receipts.
            if (
                action.get("schema") != "smc.semantic_action.v0.1"
                or action.get("domain") != "browser"
                or action.get("verb") not in _MUTATION_CONTRACT
                or not str(action.get("action_id") or "").strip()
                or not str(action.get("scope_ref") or "").strip()
                or not str(action.get("target_id") or "").strip()
            ):
                raise ValueError(f"Browser SemanticAction contract rejected: {validation_error}")
            return self._append_rejected(session_id, action, validation_error)
        # Only Host CDP+OS attestation and a matching signed Task Lease can
        # authorize browser mutation; the model's scope_ref is never identity.
        task_denial = self._task_host_authorization_reason()
        if task_denial is not None:
            return self._append_rejected(session_id, action, task_denial)
        fingerprint = _sha256_json(
            {
                "scope_ref": action["scope_ref"],
                "action_id": action_id,
                "verb": action["verb"],
                "target_id": action["target_id"],
                # fix(P0-1): declared-shape facts only (no file reads) — the
                # reservation marker must not digest a swapped file.
                "args": _fingerprint_arg_facts(str(action["verb"]), dict(action["args"])),
                "expected_version": action["expected_version"],
                "version_scope": action["version_scope"],
            }
        )
        if not self.receipt_store.reserve(session_id, action_id, fingerprint):
            return self._append_rejected(session_id, action, "duplicate_action_id")
        before = self._observe_before_dispatch(session_id, action)
        if before.rejected is not None:
            return before.rejected
        guard_verdict = before.guard_verdict
        before_raw = before.before_raw
        before_version = before.before_version
        before_ref = before.before_ref
        light_mode = before.light_mode
        if not light_mode:
            assessment = self.perception.assess_version_precondition(
                session_id,
                expected_version=str(action["expected_version"]),
                observed_version=before_version,
                version_scope=str(action["version_scope"]),
                scope_ref=str(action["scope_ref"]),
                target_id=(str(action["target_id"]) if action["version_scope"] == "object" else None),
            )
            if assessment.get("result") != "match":
                # FR-1 exemption: a guard pass proves the target's semantic
                # neighborhood (document url/ready-state, target semantics,
                # neighborhood structure) is unchanged since the model's
                # expected observation, so a version mismatch must come from
                # content OUTSIDE that neighborhood (animation, ad rotation) --
                # the false-invalidation class FR-1 exists to absorb. Any
                # availability-style failure can never reach a guard pass
                # (the baseline itself was unreadable), so this branch is
                # reachable only for comparable-but-different observations.
                guard_pass = (
                    isinstance(guard_verdict, dict)
                    and guard_verdict.get("verdict") == "pass"
                )
                if not guard_pass:
                    return self._append_rejected(
                        session_id,
                        action,
                        f"version_precondition_{assessment.get('result')}:{assessment.get('reason')}",
                        before_version=before_version,
                        before_ref=before_ref,
                        guard=guard_verdict,
                    )
                # FR-1 observability: the exemption must be visible on the
                # receipt (the model has to see "mismatch absorbed because
                # semantics are stable", not a plain ok indistinguishable
                # from a genuine version match).
                # guard_pass already implies a dict; explicitly narrow before
                # touching it so Pyright can prove these writes are safe.
                if isinstance(guard_verdict, dict):
                    guard_verdict["exempted"] = True
                    guard_verdict["exemption_reason"] = "version_mismatch_semantics_stable"
        else:
            # Lightweight resource-level precondition: reuse the full mechanical
            # assessment against the model-declared version itself (both sides of
            # the comparison are the expected bundle; availability, scope lineage
            # and resource-scope matching still run inside assess).
            assessment = self.perception.assess_version_precondition(
                session_id,
                expected_version=before_version,
                observed_version=before_version,
                version_scope="resource",
                scope_ref=str(action["scope_ref"]),
            )
            if assessment.get("result") != "match":
                return self._append_rejected(
                    session_id,
                    action,
                    f"version_precondition_lightweight_{assessment.get('result')}:{assessment.get('reason')}",
                    before_version=before_version,
                    before_ref=before_ref,
                )

        bundle_fallback_reason: str | None = None
        if light_mode and str(action["verb"]) == "dialog":
            before_bundle, bundle_fallback_reason = self._load_before_bundle_light_dialog(
                session_id, before_version
            )
        else:
            before_bundle = self.perception.store.load_snapshot_bundle(session_id, before_version)
        verb = str(action["verb"])
        target_id = str(action["target_id"])
        scope_ref = str(action["scope_ref"])
        physical_target: str | None = None
        semantic_object: dict[str, Any] | None = None
        if verb in {"click", "fill", "select", "scroll", "type", "upload", "hover"}:
            object_grounding = (before_bundle.get("object_grounding") or {}).get(target_id)
            semantic_object = (object_grounding or {}).get("semantic_object") if isinstance(object_grounding, dict) else None
            if not isinstance(semantic_object, dict) or str(semantic_object.get("scope_ref") or "") != scope_ref:
                return self._append_rejected(
                    session_id,
                    action,
                    "target_scope_mismatch",
                    before_version=before_version,
                    before_ref=before_ref,
                )
            physical_target = self._physical_target(before_bundle, target_id)
            if physical_target is None:
                return self._append_rejected(
                    session_id,
                    action,
                    "target_identity_not_stably_resolved",
                    before_version=before_version,
                    before_ref=before_ref,
                )
        # M2-A B3/B5: press_key and dialog are resource-scoped like navigate
        # (page grounding, no object target).
        elif verb in {"navigate", "press_key", "dialog"}:
            page_scope = next(
                (
                    item
                    for item in list(before_bundle.get("scope_facts") or [])
                    if item.get("kind") == "page"
                ),
                None,
            )
            if (
                not isinstance(page_scope, dict)
                or str(page_scope.get("scope_ref") or "") != scope_ref
                or target_id != scope_ref
            ):
                return self._append_rejected(
                    session_id,
                    action,
                    "navigate_page_target_mismatch",
                    before_version=before_version,
                    before_ref=before_ref,
                    extra_reasons=(bundle_fallback_reason,) if bundle_fallback_reason else (),
                )

        # The final ground/target identity is known here, and the physical actuator
        # has not been called. All model-facing browser mutation aliases funnel here.
        # Only publication-class clicks trigger the extra gate; drafts, edits and
        # navigation remain under existing version/effect constraints.
        if self._review_authorizer is not None:
            try:
                review_decision = self._review_authorizer(
                    session_id, action, semantic_object, before_raw,
                )
            except Exception as exc:  # noqa: BLE001 - a broken review verifier must deny
                return self._append_rejected(
                    session_id, action, f"review_admission_verifier_error:{type(exc).__name__}",
                    before_version=before_version, before_ref=before_ref,
                )
            if not review_decision.allowed:
                return self._append_rejected(
                    session_id, action, "review_admission_blocked:" + review_decision.reason,
                    before_version=before_version, before_ref=before_ref,
                )

        # fix(P0-1, review-M1 A2): upload paths are re-resolved and re-checked
        # (same policy) after the capture windows, right before dispatch facts.
        dispatch_args, upload_rejected = self._recheck_upload_dispatch_args(
            verb, action, session_id, before_version, before_ref
        )
        if upload_rejected is not None:
            return upload_rejected
        # Invariant of _recheck_upload_dispatch_args: exactly one of the two
        # tuple slots is None; the guard above leaves dispatch_args non-None.
        assert dispatch_args is not None

        dispatch_ref = self.receipt_store.persist_dispatch_grounding(
            session_id,
            action_id,
            action_fingerprint=fingerprint,
            verb=verb,
            physical_target=physical_target,
            safe_args=_dispatch_safe_arg_facts(verb, action, dispatch_args),
            before_version=before_version,
        )
        running = self._receipt_base(action)
        running["status"] = "running"
        running["before_version"] = before_version
        running["grounding_refs"]["before"] = before_ref
        running["grounding_refs"]["dispatch"] = dispatch_ref
        running["completeness"] = {"complete": False, "reasons": ["action_in_progress"]}
        running_receipt = self.receipt_store.append(session_id, action_id, running)

        dispatch_error: Exception | None = None
        dispatch_result: BrowserDispatchResult | None = None
        dispatch_authority_lost = False
        # EVO-20261014-459a8a1e: 记录真实拒绝层（E3/E4）供回执携带。
        dispatch_authority_verdict = None
        with current_effect_mutation_authority() as mutation_allowed:
            if not mutation_allowed:
                dispatch_authority_lost = True
                dispatch_authority_verdict = mutation_allowed
            else:
                # Recheck signed Lease/revocation and OS process identity at the
                # physical effect boundary, after observation and upload checks.
                task_denial = self._task_host_authorization_reason()
                if task_denial is not None:
                    dispatch_authority_lost = True
                    dispatch_authority_verdict = SimpleNamespace(
                        code="E_TASK_BROWSER_HOST", reason=task_denial, facts={}
                    )
                else:
                    try:
                        # M1 B1 + fix(P0-1): dispatch_args carries the canonicalized
                        # absolute upload paths, rechecked above (see helper).
                        dispatch_result = self.actuator.dispatch(
                            verb=str(action["verb"]),
                            physical_target=physical_target,
                            args=dispatch_args,
                        )
                    except Exception as exc:  # noqa: BLE001 - ambiguity must be surfaced, never replayed.
                        dispatch_error = exc

        # R2-7: navigate 被确认后复检落地 URL（重定向闸门）。仅在 dispatch 已被
        # acknowledge 时执行；被拒时已尽力导航到 about:blank，receipt 落 failed
        # （retry.reason=redirect_blocked:<reason>），不改变其它动词的任何路径。
        redirect_block_reason: str | None = None
        if (
            str(action["verb"]) == "navigate"
            and not dispatch_authority_lost
            and dispatch_error is None
            and dispatch_result is not None
            and dispatch_result.acknowledged
        ):
            redirect_block_reason = self._recheck_navigate_landing(
                requested_url=str(dict(action["args"]).get("url") or "")
            )

        # FR-2: post-dispatch settle window between the acknowledged dispatch
        # and the post-capture, so the first valid observation after an
        # interaction lands one polling cycle earlier (DESIGN-20261007). Runs
        # only on the acknowledged mutation path; verdicts are honest
        # (settled/timeout/unavailable) and never gate or fail the receipt.
        wait_verdict: dict[str, Any] | None = None
        if (
            self.settle_enabled
            and not dispatch_authority_lost
            and dispatch_error is None
            and dispatch_result is not None
            and dispatch_result.acknowledged
            and physical_target is not None
        ):
            wait_verdict = self._settle_after_dispatch(
                verb=verb,
                semantic_object=semantic_object,
                physical_target=physical_target,
            )

        # B5 fix (R2 end-to-end, TASK-009 2026-10-28 §6): when the
        # acknowledged dispatch itself opened a blocking JS dialog, the
        # renderer is held by the synchronous modal - a post-capture can only
        # burn its full recv timeout before degrading. Skip it, record the
        # honest fact on the receipt, and never turn the dispatch into an
        # error for a page that structurally cannot render right now.
        dispatch_opened_dialog = (
            dispatch_result is not None
            and dispatch_result.acknowledged
            and any(
                isinstance(item, dict) and str(item.get("event")) == "dialog_opened"
                for item in (dispatch_result.boundary_events or ())
            )
        )

        # FR-2 tail + post-observation live in _post_dispatch_observation
        # (evidence-only; failure degrades, never gates).
        if dispatch_opened_dialog:
            after_version = None
            after_ref = None
            diff_ref = None
            semantic_diff = None
            post_reasons = ["post_capture_skipped:dialog_open"]
        else:
            after_version, after_ref, diff_ref, semantic_diff, post_reasons = (
                self._post_dispatch_observation(session_id, before_version, dispatch_authority_lost)
            )

        terminal = self._receipt_base(action)
        terminal["before_version"] = before_version
        terminal["after_version"] = after_version
        observed_effects: dict[str, Any] = {
            "diff_ref": diff_ref,
            "scope_transition_ref": None,
            "provisional": True,
        }
        if self.receipt_diff_summary_enabled and semantic_diff is not None:
            # FR-5b: inline the field-name granularity summary derived from
            # the very diff document diff_ref points at — ids and changed
            # field names only, never values; value-level consumption still
            # goes through hydrate (no new value exposure surface).
            observed_effects["diff_summary"] = diff_summary_for_receipt(
                semantic_diff, cap=self.receipt_diff_summary_cap
            )
        terminal["observed_effects"] = observed_effects
        if dispatch_result is not None and dispatch_result.acknowledged:
            # M2 B-01 (T-16): pipeline marker + honest readback fact ride the
            # terminal receipt so the caller can tell the real input pipeline
            # from the legacy degraded path and never mistake a mismatch for
            # success.
            if dispatch_result.input_pipeline is not None:
                terminal["input_pipeline"] = dispatch_result.input_pipeline
            if dispatch_result.readback is not None:
                terminal["readback"] = dict(dispatch_result.readback)
            if dispatch_result.scroll_fact is not None:
                terminal["scroll"] = dict(dispatch_result.scroll_fact)
        if guard_verdict is not None:
            # FR-1: persist the guard verdict (pass or the exemption it earned)
            # on the terminal receipt alongside the version it adjudicated.
            terminal["guard"] = guard_verdict
        if wait_verdict is not None:
            # FR-2: persist the settle verdict so the model can tell whether
            # the after observation followed a settled render or a capped/
            # timeout race, instead of guessing from the diff alone.
            terminal["wait"] = wait_verdict
        terminal["grounding_refs"] = {
            "before": before_ref,
            "after": after_ref,
            "dispatch": running_receipt["grounding_refs"]["dispatch"],
        }
        reasons = list(post_reasons)
        if light_mode:
            # EVO-20260918-4766011b follow-up: standalone channel-fact field so
            # callers can distinguish degraded-channel dispatches from fully
            # observed ones. completeness.reasons stays reserved for incomplete/
            # failed semantics, not channel modes.
            terminal["pre_observation_mode"] = "lightweight_probe"
        if dispatch_authority_lost:
            terminal["status"] = "failed"
            reasons.append("dispatch_authority_lost")
            terminal["retry"]["reason"] = "dispatch_authority_lost"
            # EVO-20261014-459a8a1e: 分层诊断码 + 该层机器事实（E3/E4）。
            if dispatch_authority_verdict is not None:
                terminal["effect_fence_code"] = (
                    getattr(dispatch_authority_verdict, "code", "") or "E0_EFFECT_AUTHORITY"
                )
                terminal["effect_fence_reason"] = str(
                    getattr(dispatch_authority_verdict, "reason", "") or ""
                )
                facts = getattr(dispatch_authority_verdict, "facts", None) or {}
                if facts:
                    terminal["effect_fence_facts"] = {
                        str(k): str(v) for k, v in dict(facts).items()
                    }
        elif dispatch_error is not None:
            terminal["status"] = "failed"
            terminal["retry"]["reason"] = _dispatch_error_reason(dispatch_error, reasons)
            # R-02（M1 修订批次，外部审查 §4）：组合键部分投递的清理结果不得停留
            # 在异常对象里。白名单化提升 input_cleanup（B-04 执行器契约字段），
            # 不把异常字符串/dict 整个当结构化契约。
            cleanup = getattr(dispatch_error, "cleanup", None)
            if isinstance(cleanup, dict):
                lifted = {
                    k: cleanup[k]
                    for k in ("pressed", "released", "status", "cause", "recovery")
                    if k in cleanup
                }
                if lifted:
                    terminal["input_cleanup"] = lifted
        elif dispatch_result is None or not dispatch_result.acknowledged:
            terminal["status"] = "failed"
            reasons.append("dispatch_not_acknowledged")
            terminal["retry"]["reason"] = "dispatch_not_acknowledged"
        elif redirect_block_reason is not None:
            # R2-7: 落地 URL 被 net_guard 拒绝（重定向公网→内网/回环等）——已尽力
            # 导航 about:blank 中断暴露；如实落 failed，不宣称 ok。
            terminal["status"] = "failed"
            reasons.append(f"redirect_blocked:{redirect_block_reason}")
            terminal["retry"]["reason"] = f"redirect_blocked:{redirect_block_reason}"
        else:
            terminal["status"] = "ok"
            terminal["boundary_events"] = [dict(x) for x in dispatch_result.boundary_events]
            reasons.extend(dispatch_result.completeness_reasons)
        if dispatch_opened_dialog:
            # B5 fix (R2 end-to-end): honest skip annotation (additive field;
            # absent when the post-capture ran normally).
            terminal["post_capture"] = {"skipped": True, "reason": "dialog_open"}
        # v0.1 boundary detection is intentionally non-exhaustive; terminal evidence is provisional.
        if not reasons:
            reasons.append("boundary_detector_non_exhaustive")
        terminal["completeness"] = {"complete": False, "reasons": sorted(set(reasons))}
        return self.receipt_store.append(session_id, action_id, terminal)
