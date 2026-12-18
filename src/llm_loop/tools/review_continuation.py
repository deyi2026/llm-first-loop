"""Review-only continuation of an existing signed closing Lane."""
from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass

from llm_loop.core.run_context import current_session_id, current_task_execution
from llm_loop.core.task_capabilities import CapabilityResource
from llm_loop.introspection.lane import _normalize_paths
from llm_loop.introspection.merge_queue import (
    MergeQueueStore,
    check_verify_covers_base,
    load_receipts,
)
from llm_loop.tools.task_authority import TaskAuthorityError
from llm_loop.tools.task_execution import (
    TaskExecutionError,
    TrustedTaskExecution,
    _task_git_env,
)

_SHA = re.compile(r"[0-9a-f]{40}\Z")
_DELIVERY_TOOLS = frozenset({"lane_queue_submit", "lane_queue_confirm"})

# Zero-effect observation and knowledge settlement (Owner 2026-12-15). A signed
# Run that moved its own Lane back to ``active`` for rework must still be able
# to see where it is and to settle its own obligations; blocking those is a
# false denial, not a security gate. None of these can touch the project, the
# Lane, the queue, Git or the service. The signed identity, lease validity,
# Goal/Task state and Lane ownership checks still apply to every one of them.
_READONLY_OBSERVATION_TOOLS = frozenset({
    "get_tool_schema",
    "read_file",
    "search_files",
    "get_goal",
    "task_frontier",
    "task_get",
    "lane_queue_status",
    "lane_merge_advice",
    "lane_gate_check",
    "coordination_status",
    "help_inbox",
    "verify_path_scope",
    "list_evidence",
    "read_evidence",
    "search_evidence",
    "job_output",
    "settlement_pending",
    "search_records",
    "event_stream",
})
_TASK_STATE_READ_ACTIONS = frozenset({"read", "recent_tools", "read_message", "read_manifest"})
# The one knowledge-ledger write a signed Run needs to close its own obligations.
_SETTLEMENT_TOOLS = frozenset({"settlement_submit"})


def _is_observation(name: str, args: dict) -> bool:
    """True for zero-effect observation and knowledge-settlement calls only."""
    if name in _READONLY_OBSERVATION_TOOLS:
        return True
    if name == "task_state":
        return str(args.get("action") or "") in _TASK_STATE_READ_ACTIONS
    return name in _SETTLEMENT_TOOLS


def reworked_review_cas(
    execution: TrustedTaskExecution, lane: dict | None
) -> tuple[int, str] | None:
    """This Run's own rework of its frozen Lane, or ``None``.

    A signed review Run may move its own Lane back to ``active`` through the
    bounded recovery surface. After that single CAS transition the Run must not
    be locked out by its own stale cursor.

    The Lane ledger records no actor, so this is a state predicate and not a
    transition receipt. What it does prove: the Lane is still owned by this
    Run's session and Goal (``owner_session_id`` and ``goal_id`` are fixed at
    ``lane_open`` and are not updatable fields), it carries the very candidate
    head this Run was signed for, and it sits exactly at -- or one version
    ahead of -- the Run cursor. Anything else (another owner, a moved
    candidate, a larger jump, another status) stays a hard
    ``task_lane_cas_conflict`` in the callers.

    No actor receipt is needed for safety because the branch can only narrow
    the surface: an ``active`` Lane keeps every frozen-candidate operation
    (delivery, new review, receipt request, rework, terminal reclaim) and every
    shell or write denied, and it never adopts a different candidate head.
    """
    if not lane or lane.get("status") != "active":
        return None
    if (
        lane.get("goal_id") != execution.goal_id
        or lane.get("owner_session_id") != execution.owner_session_id
    ):
        return None
    version, head = lane.get("version"), lane.get("head_sha")
    cursor = execution.git_cas
    if (
        type(version) is not int
        or not isinstance(head, str)
        or not _SHA.fullmatch(head)
        or head != cursor[1]
        or version not in (cursor[0], cursor[0] + 1)
    ):
        return None
    return (version, head)


def _run_git(worktree: str, *args: str) -> subprocess.CompletedProcess[str]:
    env = _task_git_env()
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_NO_REPLACE_OBJECTS="1", GIT_OPTIONAL_LOCKS="0")
    try:
        return subprocess.run(
            ["git", "-C", worktree, *args], env=env, capture_output=True,
            text=True, timeout=10, check=False,
        )
    except (OSError, subprocess.SubprocessError, UnicodeError) as exc:
        raise TaskExecutionError("task_delivery_git_unavailable") from exc


def _observe_git(worktree: str, *args: str) -> str:
    result = _run_git(worktree, *args)
    if result.returncode:
        raise TaskExecutionError("task_delivery_git_unavailable")
    return result.stdout if "-z" in args else result.stdout.strip()


def _is_ancestor(worktree: str, ancestor: str, descendant: str) -> bool:
    """True only when Git proves ancestry; undecidable is False (fail-closed)."""
    return _run_git(
        worktree, "merge-base", "--is-ancestor", ancestor, descendant,
    ).returncode == 0


@dataclass(frozen=True)
class ReviewContinuationExecution(TrustedTaskExecution):
    """Preserve the signed identity and all existing effect checks."""

    def authorize_review_tool(self, name: str, args: dict) -> MergeQueueStore | None:
        """Resume review and exact Host-approved local delivery, never development."""
        if (
            current_task_execution.get() is not self
            or current_session_id.get() != self.owner_session_id
        ):
            raise TaskExecutionError("task_review_identity_invalid")
        self.task_state_validator()
        try:
            claims = self.authority.discover_for_session(self.owner_session_id)
        except TaskAuthorityError as exc:
            raise TaskExecutionError(exc.reason_code) from exc
        if (
            claims is None
            or claims.lease_id != self.lease_id
            or claims.revision != self.revision
            or claims.owner_session_id != self.owner_session_id
            or claims.agent_id != self.agent_id
            or claims.parent_lease_id is not None
            or claims.lane_id != self.lane_id
            or claims.goal_id != self.goal_id
            or claims.task_id != self.task_id
        ):
            raise TaskExecutionError("task_review_lease_changed")
        lane = self.lanes.get(self.lane_id)
        if not lane:
            raise TaskExecutionError("task_lane_cas_conflict")
        previous = self.git_cas
        if _is_observation(name, args):
            # Zero-effect observation and knowledge settlement. The closing-lane
            # status is deliberately NOT required: a signed Run that moved its own
            # Lane back to ``active`` for rework must still see where it is and
            # settle its obligations. Lane ownership stays a hard gate, and every
            # effectful call below keeps its existing denial.
            if (
                lane.get("goal_id") != self.goal_id
                or lane.get("owner_session_id") != self.owner_session_id
            ):
                raise TaskExecutionError("task_lane_cas_conflict")
            return None
        # A closing continuation never adopts a different candidate head: only a
        # same-owner forward version bump on the reviewed head re-binds the cursor.
        # After this Run's own provable rework the Lane is ``active``: the bounded
        # review surface continues on the re-bound cursor, while every
        # frozen-candidate operation stays closing-only.
        reworked = reworked_review_cas(self, lane)
        closing = reworked is None
        fenced = reworked or self._reconciled_lane_cas(
            lane, statuses=("verifying", "merging"), allow_head_advance=False,
        )
        if closing and name in _DELIVERY_TOOLS:
            if args.get("lane_id") != self.lane_id:
                raise TaskExecutionError("task_review_only")
            store = self._authorize_delivery(name, args, lane, claims.resources)
            self._adopt_git_cas(previous, fenced)
            return store
        if closing and name in ("merge_review_start", "verify_receipt_request"):
            if args.get("lane_id") == self.lane_id:
                self._adopt_git_cas(previous, fenced)
                return None
        elif name in ("subagent_result", "escalation_wait"):
            self._adopt_git_cas(previous, fenced)
            return None
        raise TaskExecutionError("task_review_only")

    def authorize_file(self, target: str, verb: str) -> str:
        """Read the frozen candidate; every mutation still requires an active Lane.

        The review surface already admits ``read_file`` for a frozen Lane, so the
        file layer must not contradict it with an active-only status gate. A read
        never adopts a different candidate head and still re-verifies the signed
        lease, the cross-lane roots, the protected roots and the physical HEAD.
        """
        if verb != "read":
            return super().authorize_file(target, verb)
        return self._authorize_file(
            target, verb, statuses=("active", "verifying", "merging"),
            allow_head_advance=False,
        )

    def _authorize_delivery(
        self, name: str, args: dict, lane: dict, resources: tuple[CapabilityResource, ...],
    ) -> MergeQueueStore:
        """Use the signed Lane's real repo and protected receipt/queue store.

        This grants only the existing queue operations, not Git writes. The
        handler repeats the check and uses this returned store, so model-supplied
        repository overrides cannot redirect an approved receipt.
        """
        worktree = str(lane.get("worktree") or "")
        base = str(lane.get("base_main_sha") or "")
        head = str(lane.get("head_sha") or "")
        branch = str(lane.get("branch") or "")
        paths = _normalize_paths(lane.get("paths"))
        if (
            not os.path.isabs(worktree) or os.path.realpath(worktree) != worktree
            or not any(r.kind == "project" and r.identity == worktree
                       and "write" in r.verbs for r in resources)
            or not _SHA.fullmatch(base) or not _SHA.fullmatch(head)
            or not branch or not paths
            or args.get("repo_root", worktree) != worktree
        ):
            raise TaskExecutionError("task_delivery_identity_invalid")
        store = MergeQueueStore(
            self.lanes._dir, repo_root=worktree, main_ref="refs/heads/main", create=False,
        )
        ref = f"{self.lane_id}:{base[:8]}"
        identity = {
            "lane_id": self.lane_id, "branch": branch, "base_main_sha": base,
            "head_sha": head, "paths": paths, "verify_ref": ref,
        }
        action = args.get("action")
        try:
            if name == "lane_queue_submit":
                if set(args) - (set(identity) | {"repo_root"}):
                    raise TaskExecutionError("task_delivery_identity_invalid")
                if args.get("verify_ref") != ref or any(
                    key in args and args[key] != value for key, value in identity.items()
                ):
                    raise TaskExecutionError("task_delivery_identity_invalid")
            else:
                if (
                    set(args) - {"lane_id", "action", "expected_version", "merge_commit", "repo_root"}
                    or action not in ("confirm", "done")
                    or type(args.get("expected_version")) is not int
                ):
                    raise TaskExecutionError("task_delivery_identity_invalid")
                entry = store.get(self.lane_id)
                expected_status = "ready_for_confirm" if action == "confirm" else "merging"
                if (
                    not entry or entry.get("status") != expected_status
                    or entry.get("version") != args["expected_version"]
                    or any(entry.get(key) != value for key, value in identity.items())
                ):
                    raise TaskExecutionError("task_delivery_queue_cas_conflict")
                if action == "done" and not _SHA.fullmatch(str(args.get("merge_commit") or "")):
                    raise TaskExecutionError("task_delivery_merge_unverified")
                if action == "confirm" and "merge_commit" in args:
                    raise TaskExecutionError("task_delivery_identity_invalid")
            receipts = load_receipts(store.receipts_path)
            receipt = receipts.get(ref, {})
            if (
                receipt.get("scope") != "local_merge"
                or receipt.get("head_sha") != head
                or not str(receipt.get("evidence") or "").startswith(
                    ("host-review:", "host-code-review-reuse:", "host-local-validation:")
                )
                or check_verify_covers_base(identity, receipts)["verdict"] != "pass"
            ):
                raise TaskExecutionError("task_delivery_receipt_invalid")
        except TaskExecutionError:
            raise
        except (OSError, ValueError, RuntimeError) as exc:
            raise TaskExecutionError("task_delivery_store_unavailable") from exc
        if (
            _observe_git(worktree, "status", "--porcelain")
            or _observe_git(worktree, "merge-base", base, head) != base
        ):
            raise TaskExecutionError("task_delivery_git_cas_conflict")
        if action == "done":
            # Non-fast-forward reconciliation (Owner 2026-12-15): the merge commit
            # need not equal the reviewed candidate. It must be a real commit that
            # contains the candidate and already sits in main; the worktree and the
            # lane branch must be exactly on the candidate or on that merge commit,
            # so no unmerged extra commit can ride along.
            merge = str(args.get("merge_commit") or "")
            tips = {head, merge}
            if (
                _observe_git(worktree, "rev-parse", "--verify", "HEAD") not in tips
                or _observe_git(worktree, "rev-parse", "--verify", f"refs/heads/{branch}") not in tips
                or not _is_ancestor(worktree, head, merge)
                or not _is_ancestor(worktree, merge, "refs/heads/main")
            ):
                raise TaskExecutionError("task_delivery_git_cas_conflict")
        elif (
            _observe_git(worktree, "rev-parse", "--verify", "HEAD") != head
            or _observe_git(worktree, "rev-parse", "--verify", f"refs/heads/{branch}") != head
            or _observe_git(worktree, "rev-parse", "--verify", "refs/heads/main") != base
        ):
            raise TaskExecutionError("task_delivery_git_cas_conflict")
        changed = _observe_git(worktree, "diff", "--name-only", "--no-renames", "-z", base, head)
        if not changed or not set(changed.split("\0")).difference({""}).issubset(paths):
            raise TaskExecutionError("task_delivery_paths_mismatch")
        return store

    def narrow_rereview_identity(self, *, policy_version: str) -> dict:
        """V13 candidate (default OFF): freeze the exact narrow re-review identity.

        Reads the real signed lease and the live Lane/HEAD/tree exactly the
        way authorize_review_tool does, then returns the identity an
        independent Reviewer must echo back verbatim (bind_narrow_rereview
        checks that echo). Grants no admission and mutates nothing; the
        reuse/rereview split itself stays plan_narrow_rereview's output.
        """
        if not V13_NARROW_REREVIEW_ENABLED:
            raise TaskExecutionError("task_narrow_rereview_disabled")
        if (
            current_task_execution.get() is not self
            or current_session_id.get() != self.owner_session_id
        ):
            raise TaskExecutionError("task_review_identity_invalid")
        self.task_state_validator()
        try:
            claims = self.authority.discover_for_session(self.owner_session_id)
        except TaskAuthorityError as exc:
            raise TaskExecutionError(exc.reason_code) from exc
        if (
            claims is None
            or claims.lease_id != self.lease_id
            or claims.revision != self.revision
            or claims.owner_session_id != self.owner_session_id
            or claims.agent_id != self.agent_id
            or claims.parent_lease_id is not None
            or claims.lane_id != self.lane_id
            or claims.goal_id != self.goal_id
            or claims.task_id != self.task_id
        ):
            raise TaskExecutionError("task_review_lease_changed")
        lane = self.lanes.get(self.lane_id)
        if not lane:
            raise TaskExecutionError("task_lane_cas_conflict")
        previous = self.git_cas
        fenced = self._reconciled_lane_cas(
            lane, statuses=("verifying", "merging"), allow_head_advance=False,
        )
        self._adopt_git_cas(previous, fenced)
        worktree = str(lane.get("worktree") or "")
        base = str(lane.get("base_main_sha") or "")
        head = str(lane.get("head_sha") or "")
        paths = _normalize_paths(lane.get("paths"))
        if (
            not os.path.isabs(worktree) or os.path.realpath(worktree) != worktree
            or not _SHA.fullmatch(base) or not _SHA.fullmatch(head) or not paths
        ):
            raise TaskExecutionError("task_narrow_rereview_identity_invalid")
        observed_head = _observe_git(worktree, "rev-parse", "--verify", "HEAD")
        observed_tree = _observe_git(worktree, "rev-parse", "--verify", "HEAD^{tree}")
        if observed_head != head or not _SHA.fullmatch(observed_tree):
            raise TaskExecutionError("task_narrow_rereview_git_cas_conflict")
        return {
            "lane_id": self.lane_id,
            "base_main_sha": base,
            "head_sha": head,
            "tree_sha256": observed_tree,
            "paths": paths,
            "policy_version": str(policy_version),
        }


# --- V13 P0-3: narrow re-review reuse contract (candidate, default OFF) ---

#: Default-OFF. Consuming this plan inside the live review admission requires
#: the trusted V13 Host installation; see DESIGN-20261206-LFL-V13 §13.1(3).
V13_NARROW_REREVIEW_ENABLED = False

_UNIT_VERDICTS = frozenset({"pass", "revise", "block"})


@dataclass(frozen=True)
class ReviewUnitEvidence:
    """One content-unit evidence row as recorded in the obligations ledger.

    Identity is exact: obligation_id + candidate head + material digest +
    policy version. Reuse is decided per unit, never per candidate.
    """

    obligation_id: str
    candidate_head_sha: str
    material_sha256: str
    policy_version: str
    verdict: str  # "pass" | "revise" | "block"
    p0_count: int = 0
    p1_count: int = 0
    evidence_ref: str = ""


@dataclass(frozen=True)
class NarrowRereviewPlan:
    """Reuse/rereview split for one frozen candidate; grants nothing.

    ``allowed`` only means the split itself was decidable; it is never a
    quality verdict and never an admission grant.
    """

    reuse_units: tuple[str, ...]
    rereview_units: tuple[str, ...]
    reason_codes: tuple[str, ...]
    allowed: bool


def plan_narrow_rereview(
    *,
    prior_units: tuple[ReviewUnitEvidence, ...],
    current_head_sha: str,
    current_tree_sha256: str,
    policy_version: str,
    base_advanced: bool,
    unit_paths_by_obligation: dict[str, tuple[str, ...]] | None = None,
    current_changed_paths: tuple[str, ...] = (),
) -> NarrowRereviewPlan:
    """Split prior unit evidence into reuse vs narrow re-review.

    DESIGN-20261206-LFL-V13 §6.4: identical candidate + identical obligation
    + identical policy and trusted source -> persistent reuse; a local fix or
    a non-conflicting base advance re-audits only provably affected units;
    any undecidable unit fails closed into re-review instead of being
    silently reused. Pure function: touches no ledger, reviewer or gate.
    """
    def _plan(
        reuse: list[str], rereview: list[str], reasons: list[str], allowed: bool = True,
    ) -> NarrowRereviewPlan:
        return NarrowRereviewPlan(
            reuse_units=tuple(reuse),
            rereview_units=tuple(rereview),
            reason_codes=tuple(reasons),
            allowed=allowed,
        )

    if not current_head_sha or not current_tree_sha256 or not policy_version:
        return _plan(
            [], [u.obligation_id for u in prior_units],
            ["candidate_identity_missing"], allowed=False,
        )
    if not prior_units:
        return _plan([], [], ["no_prior_evidence"], allowed=False)
    reuse: list[str] = []
    rereview: list[str] = []
    reasons: list[str] = []
    for unit in prior_units:
        oid = unit.obligation_id
        if (
            not oid
            or not unit.candidate_head_sha
            or not unit.material_sha256
            or not unit.policy_version
            or unit.verdict not in _UNIT_VERDICTS
        ):
            rereview.append(oid)
            reasons.append(f"{oid}:unit_identity_malformed")
            continue
        if unit.verdict != "pass" or unit.p0_count > 0 or unit.p1_count > 0:
            rereview.append(oid)
            reasons.append(f"{oid}:prior_verdict_not_pass")
            continue
        if unit.candidate_head_sha == current_head_sha:
            if unit.policy_version == policy_version:
                reuse.append(oid)
            else:
                rereview.append(oid)
                reasons.append(f"{oid}:policy_version_changed")
            continue
        # Candidate moved: only a provably disjoint base advance may reuse.
        if not base_advanced:
            rereview.append(oid)
            reasons.append(f"{oid}:candidate_changed_not_base_advance")
            continue
        if not current_changed_paths:
            # An advanced base with EMPTY change evidence is undecidable:
            # disjointness against nothing is vacuously true and would
            # silently reuse every unit. Fail closed into re-review (P2).
            rereview.append(oid)
            reasons.append(f"{oid}:current_changed_paths_missing_fail_closed")
            continue
        paths = (unit_paths_by_obligation or {}).get(oid)
        if not paths:
            rereview.append(oid)
            reasons.append(f"{oid}:unit_paths_unknown_fail_closed")
            continue
        if set(paths).isdisjoint(current_changed_paths):
            reuse.append(oid)
        else:
            rereview.append(oid)
            reasons.append(f"{oid}:affected_by_base_advance")
    return _plan(reuse, rereview, reasons)


@dataclass(frozen=True)
class NarrowRereviewerBinding:
    """What the independent Reviewer echoed back for this narrow re-review.

    The three identity keys must be byte-identical to the runtime identity
    returned by ``narrow_rereview_identity``; the unit scope must match the
    plan exactly. This object carries no admission by itself.
    """

    lane_id: str
    head_sha: str
    tree_sha256: str
    rereview_units: tuple[str, ...]
    policy_version: str


def bind_narrow_rereview(
    plan: NarrowRereviewPlan, identity: dict, binding: NarrowRereviewerBinding,
) -> tuple[bool, tuple[str, ...]]:
    """Fail-closed echo check across plan, runtime identity and Reviewer.

    Any identity, scope or policy mismatch yields specific reason codes and
    binds nothing. Pure check: no ledger write, no gate, no admission.
    """
    reasons: list[str] = []
    if not plan.allowed:
        reasons.append("plan_not_allowed")
    if not isinstance(identity, dict):
        reasons.append("identity_malformed")
        return False, tuple(reasons)
    for key in ("lane_id", "head_sha", "tree_sha256"):
        if str(identity.get(key) or "") != str(getattr(binding, key, "") or ""):
            reasons.append(f"{key}_mismatch")
    if set(binding.rereview_units) != set(plan.rereview_units):
        reasons.append("rereview_scope_mismatch")
    if str(binding.policy_version or "") != str(identity.get("policy_version") or ""):
        reasons.append("policy_version_mismatch")
    return (not reasons), tuple(reasons)


@dataclass(frozen=True)
class NarrowRereviewVerdict:
    """The independent Reviewer's recovered verdict for one bound re-review.

    Identity keys must echo the dispatch binding exactly and
    ``unit_verdicts`` must cover exactly the bound re-review scope. This
    object records a real verdict; it grants no admission by itself and the
    obligations-ledger write stays with the trusted admission path.
    """

    lane_id: str
    head_sha: str
    tree_sha256: str
    policy_version: str
    unit_verdicts: dict
    p0_count: int
    p1_count: int


def verify_narrow_rereview_verdict(
    binding: NarrowRereviewerBinding, verdict: NarrowRereviewVerdict,
) -> tuple[bool, tuple[str, ...]]:
    """Fail-closed recovery reconciliation: one recovered verdict vs binding.

    The recovered verdict must bind the exact lane/head/tree the re-review
    was dispatched against, cover exactly the bound units, carry only known
    per-unit outcomes and non-negative counts. Any drift yields specific
    reason codes and accepts nothing; nothing is written from here.
    """
    reasons: list[str] = []
    if not isinstance(verdict, NarrowRereviewVerdict):
        reasons.append("verdict_malformed")
        return False, tuple(reasons)
    if str(verdict.lane_id or "") != str(binding.lane_id or ""):
        reasons.append("lane_id_mismatch")
    if str(verdict.head_sha or "") != str(binding.head_sha or ""):
        reasons.append("head_sha_mismatch")
    if str(verdict.tree_sha256 or "") != str(binding.tree_sha256 or ""):
        reasons.append("tree_sha256_mismatch")
    if str(verdict.policy_version or "") != str(binding.policy_version or ""):
        reasons.append("policy_version_mismatch")
    if not isinstance(verdict.unit_verdicts, dict) or not verdict.unit_verdicts:
        reasons.append("verdict_units_missing")
    else:
        if set(verdict.unit_verdicts) != set(binding.rereview_units):
            reasons.append("verdict_scope_mismatch")
        for outcome in verdict.unit_verdicts.values():
            if outcome not in _UNIT_VERDICTS:
                reasons.append("unit_verdict_invalid")
    for name in ("p0_count", "p1_count"):
        value = getattr(verdict, name)
        if type(value) is not int or value < 0:
            reasons.append("verdict_counts_invalid")
    return (not reasons), tuple(reasons)


# --- D scenario (Owner 2026-12-15): reconciliation-only Run activation ---


@dataclass(frozen=True)
class TerminalReconciliationExecution(ReviewContinuationExecution):
    """One real same-tree non-ff terminal reconciliation, never development.

    Activated only when ``task_runtime`` proved the exact reviewed candidate,
    the exact queue entry, a valid Host receipt, the main parent chain and a
    clean branch. The single legal effect is closing the queue entry as
    ``merged`` with that exact merge commit; every other review, delivery and
    development call is refused here as well as at the dispatch surface, so a
    reconciliation Run can never write the candidate again.
    """

    def authorize_review_tool(self, name: str, args: dict) -> MergeQueueStore | None:
        if name == "lane_queue_confirm":
            if str(args.get("action") or "") != "done":
                raise TaskExecutionError("task_terminal_reconciliation_only")
        elif not _is_observation(name, args):
            raise TaskExecutionError("task_terminal_reconciliation_only")
        return super().authorize_review_tool(name, args)

    def preflight(self, command: str, workdir: str, mode: str):
        """No sandbox: a reconciliation Run never spawns a process."""
        raise TaskExecutionError("task_terminal_reconciliation_only")

    def authorize_file(self, target: str, verb: str) -> str:
        raise TaskExecutionError("task_terminal_reconciliation_only")

    def authorize_app(
        self,
        bundle_id: str,
        *,
        verb: str = "edit",
        os_permission_granted: bool,
        backend_supported: bool,
    ) -> None:
        raise TaskExecutionError("task_terminal_reconciliation_only")

    def authorize_service(
        self, service: str, *, os_permission_granted: bool, backend_supported: bool,
    ) -> None:
        raise TaskExecutionError("task_terminal_reconciliation_only")
