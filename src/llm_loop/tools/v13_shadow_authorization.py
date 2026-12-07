"""V13 P0-1/2 candidate: shadow goal-authorization contract (NOT ENFORCED).

Candidate implementation of DESIGN-20261206-LFL-V13 §4: three delivery
presets, a Goal-level root authorization, short-lived task-lease
derivation/renewal/revocation and unified path matching against the worktree
base. This is shadow code on an isolated lane: it imports no issuer, mints no
real credential and grants no permission. Nothing here is enabled until a
trusted host installs and verifies the real contract.
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import re
import stat
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from enum import StrEnum
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any, Protocol

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

# Reuse the existing V12 verifier primitives (Ed25519 document verification).
# This is a pure-function import: no issuer, no file loading, no enforcement.
from llm_loop.tools.task_authority import TaskAuthorityError, _verify_document

SHADOW_NOTICE = "v13-shadow-authorization-candidate: not installed, not enforced, grants nothing."
SCHEMA = "lfl.goal-authorization/v1"
_HEX64 = re.compile(r"[0-9a-f]{64}\Z")

# REQ-A03/F01: short leases default 4h and are hard-capped at 8h regardless of
# the requested duration; the root window caps everything further.
LEASE_DEFAULT_S = 4 * 3600.0
LEASE_MAX_S = 8 * 3600.0

# Protected categories are a non-negotiable minimum (fail closed, RULE-AI-30):
# a contract object that drops any of them cannot be constructed at all.
MIN_PROTECTED_CATEGORIES = ("host-authority", "secrets", "production-data")

# Baseline protected paths applied for EVERY authority, independent of the
# categories a contract object carries. Prevents the empty-categories + '**'
# domain bypass for audit ledgers, keys and the installed issuer script.
BASELINE_PROTECTED_RULES = (
    "data/audit/**",
    "data/keys/**",
    "data/prod/**",
    "data/prod-data/**",
    "**/lanes.jsonl",
    "**/.env*",
    "**/*.pem",
    "**/*.key",
    "scripts/host_task_lease_issuer.py",
    ".git/**",
)

_APPROVAL_DOMAIN = b"lfl.goal-approval-shadow.v1\x00"


class AuthorizationRejectedError(Exception):
    """Deterministic candidate rejection. Not a production gate verdict."""

    def __init__(self, reason_code: str, detail: str = "") -> None:
        super().__init__(f"{reason_code}: {detail}" if detail else reason_code)
        self.reason_code = reason_code
        self.detail = detail


class DeliveryPreset(StrEnum):
    """REQ-A01 presets. Actions follow the approved design table verbatim."""

    LOCAL_DEV = "local_dev"
    LOCAL_DELIVERY = "local_delivery"
    FULL_DELIVERY = "full_delivery"


_PRESET_ACTIONS: dict[DeliveryPreset, frozenset[str]] = {
    DeliveryPreset.LOCAL_DEV: frozenset(
        {"develop", "test", "review", "commit", "realign", "readonly_manage"}
    ),
    DeliveryPreset.LOCAL_DELIVERY: frozenset(
        {
            "develop",
            "test",
            "review",
            "commit",
            "realign",
            "readonly_manage",
            "merge_local",
            "deploy",
            "rollback",
            "acceptance",
        }
    ),
    DeliveryPreset.FULL_DELIVERY: frozenset(
        {
            "develop",
            "test",
            "review",
            "commit",
            "realign",
            "readonly_manage",
            "merge_local",
            "deploy",
            "rollback",
            "acceptance",
            "push",
            "pr",
        }
    ),
}

KNOWN_ACTIONS = frozenset().union(*_PRESET_ACTIONS.values())

# protected category -> repo-relative path globs (checked before allow domains;
# fail closed). Candidate mapping; a real host policy may extend it.
_PROTECTED_PATH_RULES: dict[str, tuple[str, ...]] = {
    "host-authority": ("scripts/host_task_lease_issuer.py", "data/audit/**", "data/keys/**"),
    "secrets": ("**/.env*", "**/*secret*", "**/*credential*", "**/*.pem", "**/*.key"),
    "production-data": ("data/audit/**", "data/prod/**", "data/prod-data/**"),
}


def preset_actions(preset: DeliveryPreset | str) -> frozenset[str]:
    try:
        key = DeliveryPreset(preset)
    except ValueError:
        raise AuthorizationRejectedError("unknown_preset", f"preset={preset!r}") from None
    return _PRESET_ACTIONS[key]


def authority_identity_digest(root: GoalAuthorization) -> str:
    """Digest of the FULL normalized authorization scope, not just identity.

    Binds goal/repo/owner, preset, workspace roots, path domains, protected
    categories, actions, remote/deploy targets, limits, the validity window
    and the revocation epoch. Any scope change therefore changes the identity,
    so leases pinned to the old digest can never be renewed or refreshed
    against a different authorization.
    """
    payload = json.dumps(
        root.to_dict(),
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _require_root_live(root: GoalAuthorization, now: float) -> None:
    if root.revocation_epoch > 0:
        raise AuthorizationRejectedError("root_revoked", f"epoch={root.revocation_epoch}")
    if now < root.issued_at:
        raise AuthorizationRejectedError("root_not_yet_valid", f"issued_at={root.issued_at} now={now}")
    if now >= root.not_after:
        raise AuthorizationRejectedError("root_authorization_expired", f"now={now}")


def _lease_id(
    *,
    goal_id: str,
    task_id: str,
    session_id: str,
    worktree: str,
    lane_id: str,
    generation: int,
    actions: frozenset[str],
    expiry: float,
    epoch: int,
) -> str:
    payload = "|".join(
        [
            goal_id,
            task_id,
            session_id,
            worktree,
            lane_id,
            str(generation),
            ",".join(sorted(actions)),
            repr(expiry),
            str(epoch),
        ]
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True)
class GoalAuthorization:
    """Owner-approved root authorization (lfl.goal-authorization/v1).

    Shadow contract object: carries no signature and no validity beyond this
    candidate lane.
    """

    goal_id: str
    repo_id: str
    owner_id: str
    preset: DeliveryPreset
    allowed_workspace_roots: tuple[str, ...]
    allowed_path_domains: tuple[str, ...]
    protected_categories: tuple[str, ...]
    actions: frozenset[str]
    remote_targets: tuple[Mapping[str, Any], ...]
    deploy_targets: tuple[str, ...]
    issued_at: float
    not_after: float
    limits: Mapping[str, Any]
    policy_digest: str
    approval_id: str
    revocation_epoch: int = 0
    revoked_at: float | None = None

    def __post_init__(self) -> None:
        missing = [c for c in MIN_PROTECTED_CATEGORIES if c not in self.protected_categories]
        if missing:
            raise AuthorizationRejectedError("protected_categories_not_negotiable", ",".join(missing))
        for name, value in (("issued_at", self.issued_at), ("not_after", self.not_after)):
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(float(value))
            ):
                raise AuthorizationRejectedError("invalid_validity_window", name)
        if self.issued_at < 0 or self.not_after <= self.issued_at:
            raise AuthorizationRejectedError("invalid_validity_window", f"not_after={self.not_after}")
        if not self.allowed_path_domains:
            raise AuthorizationRejectedError("missing_field", "allowed_path_domains")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": SCHEMA,
            "goal_id": self.goal_id,
            "repo_id": self.repo_id,
            "owner_id": self.owner_id,
            "preset": self.preset.value,
            "allowed_workspace_roots": list(self.allowed_workspace_roots),
            "allowed_path_domains": list(self.allowed_path_domains),
            "protected_categories": list(self.protected_categories),
            "actions": sorted(self.actions),
            "remote_targets": [dict(t) for t in self.remote_targets],
            "deploy_targets": list(self.deploy_targets),
            "issued_at": self.issued_at,
            "not_after": self.not_after,
            "limits": dict(self.limits),
            "policy_digest": self.policy_digest,
            "approval_id": self.approval_id,
            "revocation_epoch": self.revocation_epoch,
            "revoked_at": self.revoked_at,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> GoalAuthorization:
        if payload.get("schema") != SCHEMA:
            raise AuthorizationRejectedError("schema_mismatch", str(payload.get("schema")))
        for key in ("goal_id", "repo_id", "owner_id", "policy_digest", "approval_id"):
            if not payload.get(key):
                raise AuthorizationRejectedError("missing_field", key)
        def _finite_window(value: Any, field: str) -> float:
            """Narrow one validity field to a finite float or fail closed."""
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(float(value))
            ):
                raise AuthorizationRejectedError("invalid_validity_window", f"non-finite {field}")
            return float(value)

        issued_at = _finite_window(payload.get("issued_at"), "issued_at")
        not_after = _finite_window(payload.get("not_after"), "not_after")
        if not_after <= issued_at:
            raise AuthorizationRejectedError("invalid_validity_window", f"not_after={not_after}")
        try:
            preset = DeliveryPreset(payload.get("preset"))
        except ValueError:
            raise AuthorizationRejectedError("unknown_preset", str(payload.get("preset"))) from None
        actions = tuple(payload.get("actions") or ())
        unknown = [a for a in actions if a not in KNOWN_ACTIONS]
        if unknown:
            raise AuthorizationRejectedError("unknown_action", ",".join(sorted(unknown)))
        allowed = preset_actions(preset)
        beyond = [a for a in actions if a not in allowed]
        if beyond:
            raise AuthorizationRejectedError("action_beyond_preset", ",".join(sorted(beyond)))
        for name, value in (
            ("policy_digest", payload["policy_digest"]),
            ("approval_id", payload["approval_id"]),
        ):
            if not _HEX64.match(str(value)):
                raise AuthorizationRejectedError("invalid_digest_format", name)
        raw_roots = payload.get("allowed_workspace_roots")
        roots = tuple(raw_roots) if isinstance(raw_roots, (list, tuple)) else ()
        if not roots:
            raise AuthorizationRejectedError("missing_field", "allowed_workspace_roots")
        for r in roots:
            if not Path(str(r)).is_absolute():
                raise AuthorizationRejectedError("relative_workspace_root", str(r))
        return cls(
            goal_id=str(payload["goal_id"]),
            repo_id=str(payload["repo_id"]),
            owner_id=str(payload["owner_id"]),
            preset=preset,
            allowed_workspace_roots=tuple(str(r) for r in roots),
            allowed_path_domains=tuple(str(d) for d in (payload.get("allowed_path_domains") or ())),
            protected_categories=tuple(str(c) for c in (payload.get("protected_categories") or ())),
            actions=frozenset(actions),
            remote_targets=tuple(dict(t) for t in (payload.get("remote_targets") or ())),
            deploy_targets=tuple(str(t) for t in (payload.get("deploy_targets") or ())),
            issued_at=issued_at,
            not_after=not_after,
            limits=dict(payload.get("limits") or {}),
            policy_digest=str(payload["policy_digest"]),
            approval_id=str(payload["approval_id"]),
            revocation_epoch=int(payload.get("revocation_epoch") or 0),
            revoked_at=payload.get("revoked_at"),
        )


@dataclass(frozen=True)
class ApprovalCredential:
    """Owner-approval reference that only verifies with a Host signature.

    ``host_issued`` only checks digest formats and does NOT make the credential
    trusted: ``verify_against`` rejects anything without an Ed25519-signed
    document verified against an explicit trusted anchor key. A model-declared
    approval text can never construct one (see ``model_declared``); a plain
    in-memory nonce ``set`` is likewise not a trusted replay guard — callers
    must supply a ``ReplayGuard``, and ``MemoryNonceGuard`` is for tests only.
    """

    approval_id: str
    approval_digest: str
    owner_id: str
    goal_id: str
    nonce: str
    signed_document: bytes | None = None

    @classmethod
    def host_issued(
        cls,
        *,
        approval_id: str,
        approval_digest: str,
        owner_id: str,
        goal_id: str,
        nonce: str,
    ) -> ApprovalCredential:
        for name, value in (("approval_id", approval_id), ("approval_digest", approval_digest)):
            if not _HEX64.match(str(value or "")):
                raise AuthorizationRejectedError("invalid_digest_format", name)
        if not nonce:
            raise AuthorizationRejectedError("missing_nonce", "nonce")
        return cls(
            approval_id=str(approval_id),
            approval_digest=str(approval_digest),
            owner_id=str(owner_id),
            goal_id=str(goal_id),
            nonce=str(nonce),
        )

    def signed_by(self, private_key_pem: bytes) -> ApprovalCredential:
        """Attach an Ed25519-signed approval document.

        Test/Host-simulation helper only: the real issuance path is a separate
        trusted Host. Verification always requires the anchor public key.
        """
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        try:
            key = serialization.load_pem_private_key(private_key_pem, password=None)
        except (ValueError, TypeError) as exc:
            raise AuthorizationRejectedError("invalid_signing_key", "unparseable PEM") from exc
        if not isinstance(key, Ed25519PrivateKey):
            raise AuthorizationRejectedError("invalid_signing_key", "not ed25519")
        payload = {
            "approval_id": self.approval_id,
            "approval_digest": self.approval_digest,
            "owner_id": self.owner_id,
            "goal_id": self.goal_id,
            "nonce": self.nonce,
        }
        canonical = json.dumps(
            payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
        signature = base64.b64encode(key.sign(_APPROVAL_DOMAIN + canonical)).decode("ascii")
        key_id = hashlib.sha256(
            key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        ).hexdigest()[:16]
        document = json.dumps(
            {"key_id": key_id, "payload": payload, "signature": signature},
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        return replace(self, signed_document=document)

    @classmethod
    def model_declared(cls, text: str) -> ApprovalCredential:
        raise AuthorizationRejectedError("model_declared_approval_not_accepted", str(text)[:80])

    def verify_against(
        self,
        root: GoalAuthorization,
        *,
        public_key_pem: bytes | None,
        replay_guard: ReplayGuard | None,
    ) -> bool:
        if public_key_pem is None:
            raise AuthorizationRejectedError("trust_anchor_required", "no trusted host anchor key")
        if replay_guard is None:
            raise AuthorizationRejectedError("replay_guard_required", "nonce guard is mandatory")
        if self.signed_document is None:
            raise AuthorizationRejectedError("approval_credential_unsigned", self.approval_id)
        try:
            key = serialization.load_pem_public_key(public_key_pem)
        except (ValueError, TypeError) as exc:
            raise AuthorizationRejectedError("trust_anchor_required", "unparseable anchor PEM") from exc
        if not isinstance(key, Ed25519PublicKey):
            raise AuthorizationRejectedError("trust_anchor_required", "anchor key not ed25519")
        key_id = hashlib.sha256(
            key.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        ).hexdigest()[:16]
        try:
            payload = _verify_document(
                self.signed_document, public_key=key, key_id=key_id, domain=_APPROVAL_DOMAIN
            )
        except TaskAuthorityError as exc:
            raise AuthorizationRejectedError(exc.reason_code, "approval document") from None
        if (
            payload.get("approval_id") != self.approval_id
            or payload.get("approval_digest") != self.approval_digest
            or payload.get("owner_id") != self.owner_id
            or payload.get("goal_id") != self.goal_id
            or payload.get("nonce") != self.nonce
        ):
            raise AuthorizationRejectedError("approval_document_mismatch", self.approval_id)
        if (
            self.approval_id != root.approval_id
            or self.approval_digest != root.policy_digest
            or self.owner_id != root.owner_id
            or self.goal_id != root.goal_id
        ):
            raise AuthorizationRejectedError("approval_digest_mismatch", self.approval_id)
        if not replay_guard.claim_nonce(self.nonce):
            raise AuthorizationRejectedError("replay_detected", self.nonce)
        return True


class ReplayGuard(Protocol):
    """Replay-guard contract: claim a nonce exactly once, durably."""

    def claim_nonce(self, nonce: str) -> bool:
        """Return True iff the nonce was fresh; False means replay."""
        ...  # pragma: no cover - protocol definition


class MemoryNonceGuard:
    """In-memory nonce set. NOT FOR PRODUCTION: no persistence and no
    cross-process atomicity. The real guard must be ledger/host backed."""

    def __init__(self) -> None:
        self._seen: set[str] = set()

    def claim_nonce(self, nonce: str) -> bool:
        if nonce in self._seen:
            return False
        self._seen.add(nonce)
        return True


@dataclass(frozen=True)
class TaskLease:
    """Short-lived derived lease: strict subset of the root authorization."""

    lease_id: str
    goal_id: str
    task_id: str
    session_id: str
    worktree: str
    lane_id: str
    generation: int
    actions: frozenset[str]
    path_domains: tuple[str, ...]
    protected_categories: tuple[str, ...]
    issued_at: float
    not_after: float
    root_revocation_epoch: int
    root_authority_digest: str


def derive_task_lease(
    root: GoalAuthorization,
    *,
    task_id: str,
    session_id: str,
    worktree: str,
    lane_id: str,
    generation: int,
    duration_s: float,
    now: float,
    requested_actions: Iterable[str] | None = None,
    active_leases: int | None = None,
) -> TaskLease:
    """Derive a minimal short-term lease bound to task/session/worktree/lane."""
    _require_root_live(root, now)
    if not task_id or not session_id or not lane_id:
        raise AuthorizationRejectedError("missing_field", "lease identity fields")
    if (
        isinstance(duration_s, bool)
        or not isinstance(duration_s, (int, float))
        or not math.isfinite(float(duration_s))
        or float(duration_s) <= 0
    ):
        raise AuthorizationRejectedError("invalid_duration", repr(duration_s))
    max_concurrency = root.limits.get("max_concurrency") if isinstance(root.limits, Mapping) else None
    if max_concurrency is not None:
        if (
            isinstance(max_concurrency, bool)
            or not isinstance(max_concurrency, (int, float))
            or not math.isfinite(float(max_concurrency))
            or int(max_concurrency) < 1
        ):
            raise AuthorizationRejectedError("invalid_limit", "max_concurrency")
        if active_leases is not None and int(active_leases) >= int(max_concurrency):
            raise AuthorizationRejectedError(
                "concurrency_limit_reached", f"active={active_leases} max={int(max_concurrency)}"
            )
    wt_real = str(Path(os.path.realpath(worktree)))
    allowed_roots = {str(Path(os.path.realpath(r))) for r in root.allowed_workspace_roots}
    if wt_real not in allowed_roots:
        raise AuthorizationRejectedError("worktree_outside_root", worktree)
    if requested_actions is None:
        actions = frozenset(root.actions)
    else:
        actions = frozenset(requested_actions) & frozenset(root.actions)
    if not actions:
        raise AuthorizationRejectedError("lease_action_intersection_empty", "derive")
    expiry = min(float(now) + float(duration_s), float(now) + LEASE_MAX_S, root.not_after)
    root_digest = authority_identity_digest(root)
    return TaskLease(
        lease_id=_lease_id(
            goal_id=root.goal_id,
            task_id=task_id,
            session_id=session_id,
            worktree=wt_real,
            lane_id=lane_id,
            generation=int(generation),
            actions=actions,
            expiry=expiry,
            epoch=root.revocation_epoch,
        ),
        goal_id=root.goal_id,
        task_id=task_id,
        session_id=session_id,
        worktree=wt_real,
        lane_id=lane_id,
        generation=int(generation),
        actions=actions,
        path_domains=tuple(root.allowed_path_domains),
        protected_categories=tuple(root.protected_categories),
        issued_at=float(now),
        not_after=expiry,
        root_revocation_epoch=root.revocation_epoch,
        root_authority_digest=root_digest,
    )


def renew_lease(
    lease: TaskLease,
    root: GoalAuthorization,
    *,
    now: float,
    duration_s: float,
    generation: int | None = None,
    task_id: str | None = None,
    session_id: str | None = None,
    lane_id: str | None = None,
    worktree: str | None = None,
) -> TaskLease:
    """Renew within the root window; identity fields are pinned to the lease.

    The root must be the SAME full normalized authorization the lease was
    derived from (full-scope identity digest), and lease grants are
    re-intersected with the current root scope — never inherited blindly.
    Protected categories only ever grow.
    """
    _require_root_live(root, now)
    if authority_identity_digest(root) != lease.root_authority_digest:
        raise AuthorizationRejectedError("different_root_authorization", lease.lease_id)
    for name, given, pinned in (
        ("task_id", task_id, lease.task_id),
        ("session_id", session_id, lease.session_id),
        ("lane_id", lane_id, lease.lane_id),
    ):
        if given is not None and given != pinned:
            raise AuthorizationRejectedError("lease_identity_mismatch", f"{name}={given}")
    if worktree is not None and str(Path(os.path.realpath(worktree))) != lease.worktree:
        raise AuthorizationRejectedError("lease_identity_mismatch", f"worktree={worktree}")
    if (
        isinstance(duration_s, bool)
        or not isinstance(duration_s, (int, float))
        or not math.isfinite(float(duration_s))
        or float(duration_s) <= 0
    ):
        raise AuthorizationRejectedError("invalid_duration", repr(duration_s))
    gen = int(generation) if generation is not None else lease.generation
    actions = frozenset(lease.actions) & frozenset(root.actions)
    if not actions:
        raise AuthorizationRejectedError("lease_action_intersection_empty", "renew")
    domains = tuple(d for d in lease.path_domains if d in set(root.allowed_path_domains))
    if not domains:
        raise AuthorizationRejectedError("lease_domain_intersection_empty", "renew")
    categories = tuple(
        dict.fromkeys(
            [*MIN_PROTECTED_CATEGORIES, *root.protected_categories, *lease.protected_categories]
        )
    )
    expiry = min(float(now) + float(duration_s), float(now) + LEASE_MAX_S, root.not_after)
    return TaskLease(
        lease_id=_lease_id(
            goal_id=lease.goal_id,
            task_id=lease.task_id,
            session_id=lease.session_id,
            worktree=lease.worktree,
            lane_id=lease.lane_id,
            generation=gen,
            actions=actions,
            expiry=expiry,
            epoch=root.revocation_epoch,
        ),
        goal_id=lease.goal_id,
        task_id=lease.task_id,
        session_id=lease.session_id,
        worktree=lease.worktree,
        lane_id=lease.lane_id,
        generation=gen,
        actions=actions,
        path_domains=domains,
        protected_categories=categories,
        issued_at=float(now),
        not_after=expiry,
        root_revocation_epoch=root.revocation_epoch,
        root_authority_digest=lease.root_authority_digest,
    )


def revoke_root(root: GoalAuthorization, *, now: float) -> GoalAuthorization:
    """Bump the revocation epoch; future derive/renew calls must then reject."""
    return replace(root, revocation_epoch=root.revocation_epoch + 1, revoked_at=float(now))


def _glob_match(pattern: str, rel: str) -> bool:
    """Segment glob where ``**`` spans zero or more segments."""

    def match(pat: list[str], seg: list[str], i: int, j: int) -> bool:
        while i < len(pat):
            part = pat[i]
            if part == "**":
                if i + 1 == len(pat):
                    return True
                return any(match(pat, seg, i + 1, k) for k in range(j, len(seg) + 1))
            if j >= len(seg) or not fnmatchcase(seg[j], part):
                return False
            i += 1
            j += 1
        return j == len(seg)

    return match(pattern.split("/"), rel.split("/"), 0, 0)


def resolve_under_worktree(path: str, worktree_base: str) -> str:
    """Unified normalization: realpath, parent/symlink escape check, rel path."""
    base_real = Path(os.path.realpath(worktree_base))
    candidate = Path(path)
    if not candidate.is_absolute():
        candidate = base_real / candidate
    resolved = Path(os.path.realpath(str(candidate)))
    try:
        rel = resolved.relative_to(base_real)
    except ValueError:
        raise AuthorizationRejectedError("path_escape", path) from None
    rel_posix = rel.as_posix()
    if not rel_posix or rel_posix == ".":
        raise AuthorizationRejectedError("path_escape", path)
    return rel_posix


def _check_protected(rel: str, categories: tuple[str, ...]) -> None:
    """Baseline protected paths first (always), then per-category rules."""
    for pattern in BASELINE_PROTECTED_RULES:
        if _glob_match(pattern, rel):
            raise AuthorizationRejectedError("protected_baseline", f"baseline:{rel}")
    for category in categories:
        for pattern in _PROTECTED_PATH_RULES.get(category, ()):
            if _glob_match(pattern, rel):
                raise AuthorizationRejectedError("protected_category", f"{category}:{rel}")


def _reject_hardlink_aliases(abs_candidate: str) -> None:
    """Fail closed when an existing regular file has multiple hard links.

    realpath resolves symlinks but NOT hardlinks: a second link to a protected
    ledger placed inside an allowed domain would otherwise pass the domain
    check while writing the protected inode. Full inode verification belongs to
    the managed host; the shadow layer conservatively refuses.
    """
    try:
        info = os.lstat(abs_candidate)
    except OSError:
        return
    if stat.S_ISREG(info.st_mode) and info.st_nlink > 1:
        raise AuthorizationRejectedError("hardlink_ambiguous", abs_candidate)


def check_write_path(
    authority: TaskLease | GoalAuthorization, *, path: str, worktree_base: str
) -> str:
    """Return the normalized repo-relative path iff the write is in scope.

    The worktree is bound to the authority: a lease is valid only inside the
    exact worktree it was derived for; a root authorization only inside its
    approved workspace roots.
    """
    if isinstance(authority, TaskLease):
        domains = authority.path_domains
        categories = authority.protected_categories
        bound = authority.worktree
        base_real = str(Path(os.path.realpath(worktree_base)))
        if base_real != bound:
            raise AuthorizationRejectedError("worktree_mismatch", f"{worktree_base} != {bound}")
    else:
        domains = tuple(authority.allowed_path_domains)
        categories = tuple(authority.protected_categories)
        allowed_roots = {str(Path(os.path.realpath(r))) for r in authority.allowed_workspace_roots}
        base_real = str(Path(os.path.realpath(worktree_base)))
        if base_real not in allowed_roots:
            raise AuthorizationRejectedError("worktree_outside_root", worktree_base)
    rel = resolve_under_worktree(path, base_real)
    _check_protected(rel, categories)
    _reject_hardlink_aliases(str(Path(base_real) / rel))
    for pattern in domains:
        if _glob_match(pattern, rel):
            return rel
    raise AuthorizationRejectedError("path_outside_approved_domain", rel)


def expand_scope_same_domain(
    lease: TaskLease,
    root: GoalAuthorization,
    new_paths: Iterable[str],
    *,
    worktree_base: str,
    now: float,
) -> tuple[str, ...]:
    """Same-domain path additions need no owner; cross-domain additions do.

    Uses the ROOT as the layer boundary (the lease alone is not the authority
    for what counts as cross-domain) and validates the whole trust chain:
    same full-scope root identity, root currently live, lease currently valid,
    and the exact bound worktree.
    """
    if authority_identity_digest(root) != lease.root_authority_digest:
        raise AuthorizationRejectedError("different_root_authorization", lease.lease_id)
    _require_root_live(root, now)
    if now >= lease.not_after:
        raise AuthorizationRejectedError("lease_expired", lease.lease_id)
    if now < lease.issued_at:
        raise AuthorizationRejectedError("lease_not_yet_valid", lease.lease_id)
    base_real = str(Path(os.path.realpath(worktree_base)))
    if base_real != lease.worktree:
        raise AuthorizationRejectedError("worktree_mismatch", f"{worktree_base} != {lease.worktree}")
    results: list[str] = []
    for raw in new_paths:
        rel = resolve_under_worktree(raw, base_real)
        _check_protected(rel, lease.protected_categories)
        _reject_hardlink_aliases(str(Path(base_real) / rel))
        if any(_glob_match(pattern, rel) for pattern in lease.path_domains):
            results.append(rel)
            continue
        if any(_glob_match(pattern, rel) for pattern in root.allowed_path_domains):
            raise AuthorizationRejectedError("cross_domain_scope_increase_requires_owner", raw)
        raise AuthorizationRejectedError("path_outside_root_domain", rel)
    return tuple(sorted(results))
