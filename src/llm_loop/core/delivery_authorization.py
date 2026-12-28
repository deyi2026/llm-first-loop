"""宿主批准的交付授权包（Delivery Authorization Envelope，RULE-AI-39）.

模型只能申请/读取，不能批准、改能力、续期或跨 Goal/会话复用；批准动作由
宿主审批通道执行。记录与审计落盘在 audit_dir，签名密钥本机持久（0600），
读取路径不创建任何文件。
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import stat
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from llm_loop.timekeeping import system_local_now

SCHEMA = "lfl.delivery_authorization/v1"
LEDGER_NAME = "delivery_authorizations.json"
KEY_NAME = "delivery_authorizations.key"
LOCK_NAME = "delivery_authorizations.lock"
AUDIT_NAME = "delivery_authorization_audit.jsonl"
DEFAULT_EXPIRY_DAYS = 30.0
MAX_EXPIRY_DAYS = 90.0
HARD_EXCLUDES = (
    "git_push",
    "external_publish",
    "payment",
    "credentials",
    "sensitive_apps",
    "e6_catastrophic",
)
ALLOWED_CAPABILITIES = (
    "terminal",
    "desktop",
    "browser",
    "local_integration",
    "super_agent",
)
SERVICE_TARGETS = ("web", "feishu", "wecom", "learning")


class DeliveryAuthorizationError(ValueError):
    """授权包参数/状态/签名校验失败（fail-closed）。"""


def _now_iso() -> str:
    return system_local_now().isoformat()


def _ts_iso(ts: float) -> str:
    from datetime import datetime

    return datetime.fromtimestamp(float(ts), tz=system_local_now().tzinfo).isoformat()


def _canonical_existing_path(raw: Any, label: str, *, kind: str) -> str:
    """绝对真实路径校验：必须存在、无 ..、realpath 等于原路径（拒 symlink 逃逸）."""
    text = str(raw or "").strip()
    if not text or "\x00" in text:
        raise DeliveryAuthorizationError(f"{label} 须为非空绝对路径")
    p = Path(text).expanduser()
    if not p.is_absolute():
        raise DeliveryAuthorizationError(f"{label} 须为绝对路径: {text}")
    if ".." in p.parts:
        raise DeliveryAuthorizationError(f"{label} 不得包含 ..: {text}")
    try:
        real = os.path.realpath(str(p))
    except OSError as exc:
        raise DeliveryAuthorizationError(f"{label} realpath 失败: {exc}") from exc
    if real == os.sep:
        raise DeliveryAuthorizationError(f"{label} 不得为根目录: {text}")
    if real != str(p):
        raise DeliveryAuthorizationError(
            f"{label} 须为规范真实路径（禁止 symlink/非规范段）: {text} -> {real}"
        )
    if not os.path.exists(real):
        raise DeliveryAuthorizationError(f"{label} 路径不存在: {real}")
    if kind == "dir" and not os.path.isdir(real):
        raise DeliveryAuthorizationError(f"{label} 须为目录: {real}")
    if kind == "file" and not os.path.isfile(real):
        raise DeliveryAuthorizationError(f"{label} 须为常规文件: {real}")
    return real


def _norm_path_list(
    value: Any, label: str, *, limit: int = 32, kind: str = "dir"
) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > limit:
        raise DeliveryAuthorizationError(f"{label} 须为不超过 {limit} 项的路径数组")
    return [_canonical_existing_path(item, label, kind=kind) for item in value]


def _norm_origin(raw: Any) -> str:
    text = str(raw or "").strip()
    if not text or "*" in text or any(ch.isspace() for ch in text):
        raise DeliveryAuthorizationError(f"browser.origins 非法 origin: {text!r}")
    parts = urlsplit(text)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise DeliveryAuthorizationError(f"browser.origins 仅支持 http(s) origin: {text!r}")
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        raise DeliveryAuthorizationError(f"browser.origins 须为纯 origin（不含路径/参数）: {text!r}")
    return f"{parts.scheme}://{parts.netloc}"


def normalize_capabilities(value: Any) -> dict[str, Any]:
    """严格校验并归一化请求/批准的能力清单（未知键一律拒绝）。"""
    if not isinstance(value, dict) or not value:
        raise DeliveryAuthorizationError("capabilities 须为非空对象")
    unknown = sorted(set(value) - set(ALLOWED_CAPABILITIES))
    if unknown:
        raise DeliveryAuthorizationError(f"capabilities 含不支持/排除的能力: {unknown}")
    out: dict[str, Any] = {}
    if "terminal" in value:
        t = value["terminal"]
        if not isinstance(t, dict):
            raise DeliveryAuthorizationError("terminal 须为对象")
        extra = sorted(set(t) - {"extra_read_roots", "extra_write_roots", "host_files"})
        if extra:
            raise DeliveryAuthorizationError(f"terminal 含未知字段: {extra}")
        norm_t: dict[str, Any] = {}
        if "extra_read_roots" in t:
            raise DeliveryAuthorizationError(
                "terminal.extra_read_roots 未实现（当前沙盒仅写域限制；仅支持 extra_write_roots/host_files）"
            )
        if "extra_write_roots" in t:
            norm_t["extra_write_roots"] = _norm_path_list(
                t["extra_write_roots"], "terminal.extra_write_roots", kind="dir"
            )
        if "host_files" in t:
            rows = t["host_files"]
            if not isinstance(rows, list) or len(rows) > 32:
                raise DeliveryAuthorizationError("terminal.host_files 须为不超过 32 项的数组")
            host_files: list[dict[str, str]] = []
            for row in rows:
                if not isinstance(row, dict) or set(row) != {"path", "mode"}:
                    raise DeliveryAuthorizationError("terminal.host_files 每项须为 {path, mode}")
                mode = str(row.get("mode") or "").strip()
                if mode not in ("read", "write"):
                    raise DeliveryAuthorizationError("terminal.host_files.mode 仅支持 read/write")
                host_files.append(
                    {
                        "path": _canonical_existing_path(
                            row.get("path"), "terminal.host_files.path", kind="file"
                        ),
                        "mode": mode,
                    }
                )
            norm_t["host_files"] = host_files
        if norm_t:
            out["terminal"] = norm_t
    if "desktop" in value:
        d = value["desktop"]
        if not isinstance(d, dict):
            raise DeliveryAuthorizationError("desktop 须为对象")
        extra = sorted(set(d) - {"write", "apps"})
        if extra:
            raise DeliveryAuthorizationError(f"desktop 含未知字段: {extra}")
        write = d.get("write", False)
        if not isinstance(write, bool):
            raise DeliveryAuthorizationError("desktop.write 须为布尔值")
        apps_raw = d.get("apps", [])
        if not isinstance(apps_raw, list) or len(apps_raw) > 64:
            raise DeliveryAuthorizationError("desktop.apps 须为不超过 64 项的数组")
        apps = [str(a or "").strip() for a in apps_raw if str(a or "").strip()]
        if write and not apps:
            raise DeliveryAuthorizationError("desktop.write=true 时必须给出 apps 白名单")
        out["desktop"] = {"write": write, "apps": apps}
    if "browser" in value:
        b = value["browser"]
        if not isinstance(b, dict):
            raise DeliveryAuthorizationError("browser 须为对象")
        extra = sorted(set(b) - {"upload_roots", "origins"})
        if extra:
            raise DeliveryAuthorizationError(f"browser 含未知字段: {extra}")
        norm_b: dict[str, Any] = {}
        if "upload_roots" in b:
            norm_b["upload_roots"] = _norm_path_list(b["upload_roots"], "browser.upload_roots")
        if "origins" in b:
            rows = b["origins"]
            if not isinstance(rows, list) or len(rows) > 32:
                raise DeliveryAuthorizationError("browser.origins 须为不超过 32 项的数组")
            norm_b["origins"] = [_norm_origin(item) for item in rows]
        if norm_b:
            out["browser"] = norm_b
    if "local_integration" in value:
        li = value["local_integration"]
        if not isinstance(li, dict):
            raise DeliveryAuthorizationError("local_integration 须为对象")
        extra = sorted(set(li) - {"merge_to_main", "restart_services"})
        if extra:
            raise DeliveryAuthorizationError(f"local_integration 含未知字段: {extra}")
        norm_li: dict[str, Any] = {}
        if "merge_to_main" in li:
            if not isinstance(li["merge_to_main"], bool):
                raise DeliveryAuthorizationError("local_integration.merge_to_main 须为布尔值")
            norm_li["merge_to_main"] = li["merge_to_main"]
        if "restart_services" in li:
            rows = li["restart_services"]
            if not isinstance(rows, list) or any(s not in SERVICE_TARGETS for s in rows):
                raise DeliveryAuthorizationError(f"local_integration.restart_services 仅支持 {SERVICE_TARGETS}")
            norm_li["restart_services"] = list(dict.fromkeys(rows))
        if norm_li:
            out["local_integration"] = norm_li
    if "super_agent" in value:
        sa = value["super_agent"]
        if not isinstance(sa, dict):
            raise DeliveryAuthorizationError("super_agent 须为对象")
        extra = sorted(set(sa) - {"auto_confirm_plan"})
        if extra:
            raise DeliveryAuthorizationError(f"super_agent 含未知字段: {extra}")
        if "auto_confirm_plan" in sa and not isinstance(sa["auto_confirm_plan"], bool):
            raise DeliveryAuthorizationError("super_agent.auto_confirm_plan 须为布尔值")
        out["super_agent"] = {"auto_confirm_plan": bool(sa.get("auto_confirm_plan", False))}
    if not out:
        raise DeliveryAuthorizationError("capabilities 至少包含一项有效能力")
    return out


def capabilities_sha256(capabilities: dict[str, Any]) -> str:
    raw = json.dumps(capabilities, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def is_path_under_roots(path: str | os.PathLike[str], roots: list[str] | tuple[str, ...]) -> bool:
    """realpath 后按目录边界匹配；根 "/" 永远不匹配。"""
    try:
        target = os.path.realpath(os.path.expanduser(str(path)))
    except OSError:
        return False
    for root in roots or []:
        try:
            base = os.path.realpath(os.path.expanduser(str(root)))
        except OSError:
            continue
        if base == os.sep:
            continue
        if target == base or target.startswith(base + os.sep):
            return True
    return False


def _canonical(record: dict[str, Any]) -> bytes:
    payload = {k: v for k, v in record.items() if k != "signature"}
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _sign(record: dict[str, Any], key: bytes) -> str:
    return hmac.new(key, _canonical(record), hashlib.sha256).hexdigest()


def _parse_iso(raw: str) -> float | None:
    from datetime import datetime

    try:
        dt = datetime.fromisoformat(str(raw))
    except (TypeError, ValueError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=system_local_now().tzinfo)
    return dt.timestamp()


class DeliveryAuthorizationStore:
    """宿主审批的授权包账本（audit_dir 下持久化；读取不产生文件）。"""

    def __init__(self, audit_dir: str | Path) -> None:
        self._dir = Path(audit_dir)
        self._path = self._dir / LEDGER_NAME
        self._key_path = self._dir / KEY_NAME
        self._lock_path = self._dir / LOCK_NAME
        self._audit_path = self._dir / AUDIT_NAME
        self._lock = threading.RLock()

    # ── 基础 IO ─────────────────────────────────────────────────────

    @contextmanager
    def _locked(self) -> Iterator[None]:
        with self._lock:
            self._dir.mkdir(parents=True, exist_ok=True)
            try:
                import fcntl
            except ImportError as exc:  # pragma: no cover - POSIX target
                raise DeliveryAuthorizationError("delivery auth requires POSIX locking") from exc
            fd = os.open(self._lock_path, os.O_CREAT | os.O_RDWR, 0o600)
            with os.fdopen(fd, "r+", encoding="utf-8") as handle:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    def _key(self, *, create: bool = False) -> bytes | None:
        try:
            info = self._key_path.lstat()
        except FileNotFoundError:
            if not create:
                return None
            self._dir.mkdir(parents=True, exist_ok=True)
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
            fd = os.open(self._key_path, flags, 0o600)
            try:
                data = secrets.token_bytes(32)
                os.write(fd, data)
                os.fsync(fd)
            finally:
                os.close(fd)
            return data
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid():
            raise DeliveryAuthorizationError("授权包密钥文件所有权/类型非法")
        return self._key_path.read_bytes()

    def _read_records(self) -> list[dict[str, Any]]:
        if not self._path.exists():
            return []
        key = self._key(create=False)
        if not key:
            raise DeliveryAuthorizationError("授权包账本存在但签名密钥缺失")
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise DeliveryAuthorizationError(f"授权包账本不可读: {exc}") from exc
        if not isinstance(data, list):
            raise DeliveryAuthorizationError("授权包账本格式非法")
        out: list[dict[str, Any]] = []
        for rec in data:
            if not isinstance(rec, dict) or not rec.get("envelope_id"):
                raise DeliveryAuthorizationError("授权包账本条目非法")
            sig = str(rec.get("signature") or "")
            if not hmac.compare_digest(sig, _sign(rec, key)):
                raise DeliveryAuthorizationError("授权包账本签名校验失败（fail-closed）")
            out.append(rec)
        return out

    def _write_records(self, records: list[dict[str, Any]]) -> None:
        self._dir.mkdir(parents=True, exist_ok=True)
        key = self._key(create=True)
        assert key is not None
        signed = []
        for rec in records:
            clean = {k: v for k, v in rec.items() if k != "signature"}
            clean["signature"] = _sign(clean, key)
            signed.append(clean)
        tmp = self._path.with_name(f".{self._path.name}.{secrets.token_hex(16)}.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(signed, handle, ensure_ascii=False, indent=1)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, self._path)
        finally:
            tmp.unlink(missing_ok=True)

    @staticmethod
    def effective_state(record: dict[str, Any], *, now: float | None = None) -> str:
        raw = str(record.get("status") or "")
        if raw in ("requested", "active"):
            exp = record.get("expires_at_ts")
            if not isinstance(exp, (int, float)):
                exp = _parse_iso(str(record.get("expires_at") or "")) or 0.0
            current = float(now) if now is not None else time.time()
            if float(exp) <= current:
                return "expired"
        return raw

    # ── 写路径 ─────────────────────────────────────────────────────

    def request(
        self,
        *,
        session_id: str,
        goal_id: str,
        goal_generation: str,
        mandate_id: str,
        capabilities: dict[str, Any],
        reason: str = "",
        expires_in_days: float | None = None,
        now: float | None = None,
    ) -> dict[str, Any]:
        from llm_loop.core.autonomy_mandate import AutonomyMandateStore, effective_status

        sid = str(session_id or "").strip()
        gid = str(goal_id or "").strip()
        gen = str(goal_generation or "").strip()
        mid = str(mandate_id or "").strip()
        if not sid or not gid or not gen or not mid:
            raise DeliveryAuthorizationError("request 需要 session_id/goal_id/goal_generation/mandate_id")
        if not str(reason or "").strip():
            raise DeliveryAuthorizationError("request 需要非空 reason（用户授权意图摘要）")
        mandate = AutonomyMandateStore(str(self._dir)).latest(sid, gid, gen)
        if not mandate or str(mandate.get("mandate_id") or "") != mid:
            raise DeliveryAuthorizationError("需要与 Goal 绑定的活动自主授权（mandate）")
        if effective_status(mandate) != "active":
            raise DeliveryAuthorizationError("mandate 非 active，不能申请授权包")
        ts = float(now if now is not None else time.time())
        days = float(DEFAULT_EXPIRY_DAYS if expires_in_days is None else expires_in_days)
        if days <= 0 or days > MAX_EXPIRY_DAYS:
            raise DeliveryAuthorizationError(f"expires_in_days 须在 (0, {MAX_EXPIRY_DAYS}]")
        mandate_exp = float(mandate.get("expires_at") or 0.0)
        exp_ts = min(ts + days * 86400.0, mandate_exp)
        if exp_ts <= ts + 60:
            raise DeliveryAuthorizationError("mandate 即将到期，无法申请有效授权包")
        norm_caps = normalize_capabilities(capabilities)
        digest = capabilities_sha256(norm_caps)
        with self._locked():
            records = self._read_records()
            env_id = "AUTH-" + uuid.uuid4().hex[:16]
            rec = {
                "schema": SCHEMA,
                "envelope_id": env_id,
                "mandate_id": mid,
                "session_id": sid,
                "goal_id": gid,
                "goal_generation": gen,
                "capabilities": norm_caps,
                "capabilities_sha256": digest,
                "excludes": list(HARD_EXCLUDES),
                "reason": str(reason).strip()[:2000],
                "status": "requested",
                "approval": {},
                "uses": {},
                "expires_at_ts": exp_ts,
                "expires_at": _ts_iso(exp_ts),
                "created_at": _now_iso(),
                "updated_at": _now_iso(),
            }
            records.append(rec)
            self._write_records(records)
            return dict(rec)

    def _find(self, records: list[dict[str, Any]], envelope_id: str) -> dict[str, Any]:
        for rec in records:
            if rec.get("envelope_id") == envelope_id:
                return rec
        raise KeyError(f"unknown delivery authorization {envelope_id}")

    def approve(
        self,
        envelope_id: str,
        *,
        channel: str = "web",
        approved_by: str = "",
        canonical_sha256: str = "",
        now: float | None = None,
    ) -> dict[str, Any]:
        if channel not in ("web", "cli"):
            raise DeliveryAuthorizationError("批准渠道仅支持 web/cli")
        ts = float(now if now is not None else time.time())
        with self._locked():
            records = self._read_records()
            rec = self._find(records, envelope_id)
            if self.effective_state(rec, now=ts) != "requested":
                raise DeliveryAuthorizationError("仅 requested 且未过期的授权申请可批准")
            if not self._binding_is_active(rec, now=ts):
                raise DeliveryAuthorizationError("绑定的 mandate/Goal 已失效，不能批准授权包")
            if canonical_sha256 and canonical_sha256 != rec.get("capabilities_sha256"):
                raise DeliveryAuthorizationError("能力清单哈希不匹配（请求可能被篡改）")
            binding = (
                rec.get("session_id"),
                rec.get("goal_id"),
                rec.get("goal_generation"),
                rec.get("mandate_id"),
            )
            for other in records:
                if other.get("envelope_id") == envelope_id:
                    continue
                if (
                    other.get("session_id"),
                    other.get("goal_id"),
                    other.get("goal_generation"),
                    other.get("mandate_id"),
                ) == binding and self.effective_state(other, now=ts) == "active":
                    raise DeliveryAuthorizationError("同一绑定点已有活动授权包；先撤销再批准新申请")
            rec["status"] = "active"
            rec["approval"] = {
                "request_id": envelope_id,
                "channel": channel,
                "human": True,
                "approved_at": _now_iso(),
                "canonical_sha256": rec.get("capabilities_sha256", ""),
                "approved_by": str(approved_by or "")[:200],
            }
            rec["updated_at"] = _now_iso()
            self._write_records(records)
            return dict(rec)

    def deny(
        self,
        envelope_id: str,
        *,
        reason: str = "",
        channel: str = "web",
        approved_by: str = "",
    ) -> dict[str, Any]:
        if channel not in ("web", "cli"):
            raise DeliveryAuthorizationError("拒绝渠道仅支持 web/cli")
        with self._locked():
            records = self._read_records()
            rec = self._find(records, envelope_id)
            if self.effective_state(rec) not in ("requested",):
                raise DeliveryAuthorizationError("仅 requested 申请可拒绝")
            rec["status"] = "denied"
            rec["status_reason"] = str(reason or "denied")[:500]
            rec["approval"] = {
                "request_id": envelope_id,
                "channel": channel,
                "human": True,
                "decided_at": _now_iso(),
                "approved_by": str(approved_by or "")[:200],
                "denied": True,
            }
            rec["updated_at"] = _now_iso()
            self._write_records(records)
            return dict(rec)

    def revoke(self, envelope_id: str, *, reason: str = "", actor: str = "web") -> dict[str, Any]:
        with self._locked():
            records = self._read_records()
            rec = self._find(records, envelope_id)
            if rec.get("status") not in ("requested", "active"):
                raise DeliveryAuthorizationError("仅 requested/active 可撤销")
            rec["status"] = "revoked"
            rec["status_reason"] = str(reason or "user_revoked")[:500]
            rec["revoked_by"] = str(actor or "web")[:100]
            rec["updated_at"] = _now_iso()
            self._write_records(records)
            return dict(rec)

    def revoke_for_mandate(self, mandate_id: str, *, reason: str = "mandate_revoked") -> int:
        if not self._path.exists():
            return 0
        with self._locked():
            records = self._read_records()
            changed = 0
            for rec in records:
                if rec.get("mandate_id") != mandate_id:
                    continue
                if rec.get("status") in ("requested", "active"):
                    rec["status"] = "invalidated"
                    rec["status_reason"] = str(reason)[:500]
                    rec["updated_at"] = _now_iso()
                    changed += 1
            if changed:
                self._write_records(records)
            return changed

    # ── 读路径 ─────────────────────────────────────────────────────

    def _binding_is_active(self, record: dict[str, Any], *, now: float | None = None) -> bool:
        """Requested/active envelope 是否仍绑定活动 mandate 与当前 Goal 身份."""
        try:
            from llm_loop.core.autonomy_mandate import AutonomyMandateStore, effective_status
            from llm_loop.introspection.goal import GoalStore

            sid = str(record.get("session_id") or "")
            gid = str(record.get("goal_id") or "")
            gen = str(record.get("goal_generation") or "")
            mid = str(record.get("mandate_id") or "")
            if not sid or not gid or not gen or not mid:
                return False
            mandate = AutonomyMandateStore(str(self._dir)).latest(sid, gid, gen)
            if (
                not mandate
                or str(mandate.get("mandate_id") or "") != mid
                or effective_status(mandate, now=now) != "active"
            ):
                return False
            return GoalStore(str(self._dir)).active_identity(sid) == (gid, gen)
        except Exception:  # noqa: BLE001 - 不可读即失效（fail closed）
            return False

    def list_for_session(self, session_id: str) -> list[dict[str, Any]]:
        sid = str(session_id or "")
        if not sid or not self._path.exists():
            return []
        out: list[dict[str, Any]] = []
        now = time.time()
        for rec in self._read_records():
            if rec.get("session_id") != sid:
                continue
            item = dict(rec)
            state = self.effective_state(rec, now=now)
            if state in ("requested", "active") and not self._binding_is_active(rec, now=now):
                state = "invalidated"
            item["effective_state"] = state
            out.append(item)
        out.sort(key=lambda r: (str(r.get("created_at") or ""), str(r.get("envelope_id") or "")))
        return out

    @staticmethod
    def summary(record: dict[str, Any]) -> dict[str, Any]:
        return {
            "envelope_id": record.get("envelope_id", ""),
            "status": record.get("effective_state", DeliveryAuthorizationStore.effective_state(record)),
            "mandate_id": record.get("mandate_id", ""),
            "goal_id": record.get("goal_id", ""),
            "goal_generation": record.get("goal_generation", ""),
            "capabilities": record.get("capabilities", {}),
            "capabilities_sha256": record.get("capabilities_sha256", ""),
            "excludes": record.get("excludes", list(HARD_EXCLUDES)),
            "expires_at": record.get("expires_at", ""),
            "approval": record.get("approval", {}),
        }

    def resolve_active(
        self,
        *,
        session_id: str,
        goal_id: str = "",
        goal_generation: str = "",
        mandate_id: str = "",
        capability: str = "",
        now: float | None = None,
    ) -> dict[str, Any] | None:
        """返回当前有效授权包；过期/撤销/mandate 失效/Goal 不符一律 None。"""
        if not self._path.exists() or not session_id:
            return None
        ts = float(now if now is not None else time.time())
        try:
            records = self._read_records()
        except DeliveryAuthorizationError:
            return None
        candidates = [
            rec
            for rec in records
            if rec.get("session_id") == session_id
            and self.effective_state(rec, now=ts) == "active"
            and (not goal_id or rec.get("goal_id") == goal_id)
            and (not goal_generation or rec.get("goal_generation") == goal_generation)
            and (not mandate_id or rec.get("mandate_id") == mandate_id)
        ]
        if not candidates:
            return None
        rec = candidates[-1]
        if capability and not rec.get("capabilities", {}).get(capability):
            return None
        try:
            from llm_loop.core.autonomy_mandate import AutonomyMandateStore, effective_status
            from llm_loop.introspection.goal import GoalStore

            mandate = AutonomyMandateStore(str(self._dir)).latest(
                session_id,
                str(rec.get("goal_id") or ""),
                str(rec.get("goal_generation") or ""),
            )
            if (
                not mandate
                or str(mandate.get("mandate_id") or "") != str(rec.get("mandate_id") or "")
                or effective_status(mandate) != "active"
            ):
                return None
            ident = GoalStore(str(self._dir)).active_identity(session_id)
            if ident != (str(rec.get("goal_id") or ""), str(rec.get("goal_generation") or "")):
                return None
        except Exception:  # noqa: BLE001 - 任一绑定校验不可读即 fail-closed
            return None
        return dict(rec)

    def record_use(
        self,
        envelope_id: str,
        capability: str,
        action: str,
        *,
        detail: str = "",
        session_id: str = "",
    ) -> None:
        """逐动作审计（best-effort append；不授予任何权限）。"""
        try:
            self._dir.mkdir(parents=True, exist_ok=True)
            line = {
                "ts": _now_iso(),
                "envelope_id": str(envelope_id or ""),
                "capability": str(capability or ""),
                "action": str(action or "")[:200],
                "detail": str(detail or "")[:300],
                "session_id": str(session_id or ""),
            }
            with self._audit_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(line, ensure_ascii=False) + "\n")
        except OSError:
            pass


def resolve_session_envelope(
    audit_dir: str | Path, session_id: str, *, capability: str = ""
) -> dict[str, Any] | None:
    """按当前会话活动 Goal + 有效 mandate 解析有效 envelope（任一不符 None）。"""
    sid = str(session_id or "")
    if not sid:
        return None
    try:
        from llm_loop.core.autonomy_mandate import AutonomyMandateStore, effective_status
        from llm_loop.introspection.goal import GoalStore

        ident = GoalStore(str(audit_dir)).active_identity(sid)
        if not ident:
            return None
        gid, gen = ident
        mandate = AutonomyMandateStore(str(audit_dir)).latest(sid, gid, gen)
        if not mandate or effective_status(mandate) != "active":
            return None
        return DeliveryAuthorizationStore(str(audit_dir)).resolve_active(
            session_id=sid,
            goal_id=gid,
            goal_generation=gen,
            mandate_id=str(mandate.get("mandate_id") or ""),
            capability=capability,
        )
    except Exception:  # noqa: BLE001 - 不可读即无有效授权
        return None

