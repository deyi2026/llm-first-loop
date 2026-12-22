#!/usr/bin/env python3
"""Offline operator-only Ed25519 issuer for the read-only Host premerge gate.

Install this immutable script outside the repository under a separate OS UID.
No network listener, Web route, model tool, arbitrary payload-signing API, or
private key in the repository. Evidence receipts must be owned by the issuer.
"""
from __future__ import annotations

import argparse
import base64
import ctypes
import hashlib
import json
import os
import re
import secrets
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

_ISSUER_UID = 462  # Existing dedicated macOS _lfl_dual_witness account.
_WEB_UID = 501
_SHA = re.compile(r"^[0-9a-f]{40}$")
_HEX256 = re.compile(r"^[0-9a-f]{64}$")
_MODEL_LABEL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{1,127}$")
_BASE = Path("/Library/Application Support/LFL-HostIssuer")
_REPO = "deyi2026/llm-first-loop"
_TRUSTED_SITE = "/Library/Application Support/LFL-DualAgent/runtime/site"
_GIT_ANCHOR = "/usr/local/lfl-git-2.98/bin/git"


def _git_bin() -> str:
    """root-owned git 2.98 anchor（macOS）优先；无 anchor（如 Linux CI）回退 /usr/bin/git。"""
    p = Path(_GIT_ANCHOR)
    try:
        st = p.stat()
    except OSError:
        return "/usr/bin/git"
    if p.is_file() and st.st_uid == 0 and (st.st_mode & 0o022) == 0:
        return _GIT_ANCHOR
    return "/usr/bin/git"


class IssuerHoldError(Exception):
    pass


def require(condition: bool, reason: str) -> None:
    if not condition:
        raise IssuerHoldError(reason)


def write_all(fd: int, data: bytes) -> None:
    """Reject incomplete writes rather than publishing a truncated receipt/key."""
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        require(written > 0, "issuer_write_incomplete")
        view = view[written:]


def crypto() -> tuple[Any, Any]:
    # The deployed interpreter uses -I -S. Only the root-owned frozen runtime
    # site is added; never import executable code from the mutable worktree.
    site = Path(_TRUSTED_SITE)
    st = site.lstat()
    require(stat.S_ISDIR(st.st_mode) and st.st_uid == 0
            and st.st_mode & 0o022 == 0, "crypto_runtime_untrusted")
    if _TRUSTED_SITE not in sys.path:
        sys.path.insert(0, _TRUSTED_SITE)
    before = site.lstat()
    from Crypto.PublicKey import ECC
    from Crypto.Signature import eddsa
    after = site.lstat()
    require((before.st_dev, before.st_ino, before.st_uid) ==
            (after.st_dev, after.st_ino, after.st_uid),
            "crypto_runtime_changed")
    # The installed CLI MUST use Python -I -S; in that mode only this
    # root-owned site is on the additional import path. Revalidate the
    # imported module locations after import, not only the site directory.
    if sys.flags.isolated and sys.flags.no_site:
        root = site.resolve(strict=True)
        for module in (ECC, eddsa):
            require(module.__file__ is not None and Path(module.__file__).resolve(strict=True).is_relative_to(root),
                    "crypto_module_outside_trusted_site")
    return ECC, eddsa


def secure_bytes(path: Path, owner: int, *, max_bytes: int = 1024 * 1024) -> bytes:
    """Read a non-symlink, owner-only regular file via fixed descriptor."""
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    try:
        st = os.fstat(fd)
        require(stat.S_ISREG(st.st_mode) and st.st_uid == owner, "evidence_owner_invalid")
        require(st.st_mode & 0o077 == 0 and 0 < st.st_size <= max_bytes,
                "evidence_mode_or_size_invalid")
        data = os.read(fd, max_bytes + 1)
        require(len(data) == st.st_size, "evidence_read_incomplete")
        return data
    finally:
        os.close(fd)


def public_bytes(path: Path, owner: int, *, max_bytes: int = 4 * 1024 * 1024) -> bytes:
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    try:
        st = os.fstat(fd)
        require(stat.S_ISREG(st.st_mode) and st.st_uid == owner, "authority_file_owner_invalid")
        require(st.st_mode & 0o022 == 0 and st.st_size <= max_bytes,
                "authority_file_writable_or_large")
        data = os.read(fd, max_bytes + 1)
        require(len(data) == st.st_size, "authority_file_incomplete")
        return data
    finally:
        os.close(fd)


def read_json(data: bytes, label: str) -> dict[str, Any]:
    try:
        value = json.loads(data)
    except (ValueError, UnicodeDecodeError) as exc:
        raise IssuerHoldError(label + "_malformed") from exc
    require(isinstance(value, dict), label + "_invalid")
    return value


def read_rows(path: Path, owner: int) -> list[dict[str, Any]]:
    raw = public_bytes(path, owner)
    rows = []
    for line in raw.splitlines():
        if line.strip():
            rows.append(read_json(line, "audit_row"))
    return rows


def fetch_json(url: str) -> dict[str, Any]:
    require(url.startswith("https://api.github.com/repos/" + _REPO + "/")
            or url == "http://127.0.0.1:8903/api/v1/coordination/board",
            "url_not_allowlisted")
    request = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json", "User-Agent": "lfl-host-offline-issuer",
    })
    try:
        with urllib.request.urlopen(request, timeout=7) as response:
            require(response.geturl() == url, "redirect_forbidden")
            raw = response.read(1024 * 1024 + 1)
    except (OSError, TimeoutError, urllib.error.URLError) as exc:
        raise IssuerHoldError("authority_unavailable") from exc
    require(len(raw) <= 1024 * 1024, "authority_response_oversize")
    return read_json(raw, "authority_response")


def local_state(lane_id: str, main: str, candidate: str, *,
                audit_dir: Path, owner: int = _WEB_UID,
                board: dict[str, Any] | None = None) -> tuple[dict, dict]:
    audit_st = audit_dir.lstat()
    require(stat.S_ISDIR(audit_st.st_mode) and audit_st.st_uid == owner
            and audit_st.st_mode & 0o022 == 0, "audit_dir_untrusted")
    board = board if board is not None else fetch_json(
        "http://127.0.0.1:8903/api/v1/coordination/board")
    degraded = board.get("degraded")
    # The live coordination board reports a list, not a boolean. A nonempty
    # list, missing field, or unexpected type must fail closed.
    healthy = degraded is False or (type(degraded) is list and not degraded)
    require(board.get("main_head") == main and healthy, "board_main_untrusted")
    lane_rows = read_rows(audit_dir / "lanes.jsonl", owner)
    queue_rows = read_rows(audit_dir / "merge_queue.jsonl", owner)
    lane = next((x for x in reversed(lane_rows) if x.get("lane_id") == lane_id), None)
    queue = next((x for x in reversed(queue_rows) if x.get("lane_id") == lane_id), None)
    shown = next((x for x in board.get("lanes", []) if x.get("lane_id") == lane_id), None)
    require(isinstance(lane, dict) and isinstance(queue, dict) and isinstance(shown, dict),
            "lane_or_queue_missing")
    assert isinstance(lane, dict) and isinstance(queue, dict) and isinstance(shown, dict)
    require(lane.get("status") == shown.get("status") == "merging"
            and lane.get("head_sha") == shown.get("head_sha") == candidate
            and lane.get("base_main_sha") == shown.get("base_main_sha") == main
            and lane.get("version") == shown.get("version")
            and type(lane.get("version")) is int and lane["version"] > 0
            and bool(lane.get("verify_ref")) and lane.get("verify_ref") == shown.get("verify_ref"),
            "lane_snapshot_untrusted")
    # New read-only preflights do not own the merge slot. Legacy in-flight
    # preflights with a recorded acquisition remain blockers during upgrade.
    holder = [x for x in queue_rows if x.get("status") == "merging"
              or (x.get("status") == "preflight" and x.get("slot_acquired_at") != "")]
    require(len(holder) == 1 and holder[0].get("lane_id") == lane_id,
            "merge_slot_not_exclusive")
    preflight = queue.get("last_preflight") or {}
    require(queue.get("status") == "merging" and bool(queue.get("slot_acquired_at"))
            and bool(queue.get("slot_owner")) and queue.get("head_sha") == candidate
            and queue.get("base_main_sha") == main
            and type(queue.get("version")) is int and queue["version"] > 0
            and preflight.get("main_head") == main and preflight.get("verdict") == "pass"
            and queue.get("stale") is False,
            "queue_snapshot_untrusted")
    return (
        {"lane_id": lane_id, "version": lane["version"], "head_sha": candidate,
         "base_main_sha": main, "verify_ref": lane["verify_ref"], "status": "merging"},
        {"queue_id": queue["queue_id"], "version": queue["version"],
         "lane_id": lane_id, "status": "merging",
         "last_preflight_main_sha": main, "slot_held": True},
    )


def remote_state(pr: int, run_id: int) -> tuple[str, str]:
    prefix = "https://api.github.com/repos/" + _REPO
    branch = fetch_json(prefix + "/branches/main")
    pull = fetch_json(prefix + "/pulls/" + str(pr))
    run = fetch_json(prefix + "/actions/runs/" + str(run_id))
    main = (branch.get("commit") or {}).get("sha")
    candidate = (pull.get("head") or {}).get("sha")
    require(isinstance(main, str) and bool(_SHA.fullmatch(main))
            and isinstance(candidate, str) and bool(_SHA.fullmatch(candidate)),
            "remote_sha_invalid")
    assert isinstance(main, str) and isinstance(candidate, str)
    require(pull.get("state") == "open" and pull.get("draft") is False
            and (pull.get("base") or {}).get("ref") == "main"
            and (pull.get("base") or {}).get("sha") == main,
            "pr_base_changed")
    require(run.get("id") == run_id and run.get("event") == "pull_request"
            and run.get("status") == "completed" and run.get("conclusion") == "success"
            and run.get("head_sha") in (candidate, pull.get("merge_commit_sha")),
            "ci_run_not_verified")
    return main, candidate


def check_receipts(review: dict, r9: dict, integration: dict, *,
                   main: str, candidate: str) -> tuple[dict, dict, dict]:
    reviewer_model = review.get("reviewer_model")
    require(review.get("candidate_sha") == candidate
            and review.get("terminal") is True and review.get("verdict") == "PASS"
            and type(review.get("p0")) is int and type(review.get("p1")) is int
            and review.get("p0") == review.get("p1") == 0
            and isinstance(reviewer_model, str)
            and bool(_MODEL_LABEL.fullmatch(reviewer_model))
            and bool(review.get("reviewer_session_id")),
            "review_receipt_untrusted")
    require(r9.get("candidate_sha") == candidate and r9.get("full") is True
            and r9.get("exit_code") == 0 and bool(_HEX256.fullmatch(str(r9.get("log_sha256", "")))),
            "r9_receipt_untrusted")
    require(integration.get("candidate_sha") == candidate
            and integration.get("main_sha") == main
            and integration.get("contracts_verified") is True
            and integration.get("merge_tree_clean") is True,
            "integration_receipt_untrusted")
    return (
        {"terminal": True, "verdict": "PASS", "p0": 0, "p1": 0,
         "candidate_sha": candidate, "reviewer_model": review["reviewer_model"]},
        {"full": True, "exit_code": 0, "candidate_sha": candidate,
         "receipt": r9["log_sha256"]},
        {"clean": True, "contracts_verified": True, "merge_tree_clean": True},
    )


def sign_payload(payload: dict, private_pem: bytes) -> dict:
    ecc, eddsa = crypto()
    key = ecc.import_key(private_pem)
    require(key.curve == "Ed25519" and key.has_private(), "private_key_invalid")
    public = key.public_key().export_key(format="PEM")
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"),
                           ensure_ascii=False).encode()
    signature = eddsa.new(key, "rfc8032").sign(canonical)
    return {"payload": payload,
            "key_id": hashlib.sha256(public.encode()).hexdigest()[:16],
            "signature_ed25519": base64.b64encode(signature).decode()}


def keygen(private_dir: Path, *, expected_uid: int = _ISSUER_UID) -> dict:
    require(os.geteuid() == expected_uid, "issuer_uid_invalid")
    st = private_dir.lstat()
    require(stat.S_ISDIR(st.st_mode) and st.st_uid == expected_uid
            and st.st_mode & 0o077 == 0, "private_dir_not_isolated")
    ecc, _ = crypto()
    private = ecc.generate(curve="Ed25519")
    key_file = private_dir / "host-ed25519.pem"
    fd = os.open(key_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL |
                 getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        write_all(fd, private.export_key(format="PEM").encode())
        os.fsync(fd)
    finally:
        os.close(fd)
    public = private.public_key().export_key(format="PEM")
    pub_file = private_dir / "host-ed25519.pub.pem"
    fd = os.open(pub_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        write_all(fd, public.encode())
        os.fsync(fd)
    finally:
        os.close(fd)
    return {"key_id": hashlib.sha256(public.encode()).hexdigest()[:16],
            "public_path": str(pub_file), "private_path": str(key_file)}


def issue(*, pr: int, run_id: int, lane_id: str, worktree: Path,
          review_path: Path, r9_path: Path, integration_path: Path,
          private_dir: Path, output_dir: Path, audit_dir: Path,
          expected_main: str = "", expected_candidate: str = "",
          expected_uid: int = _ISSUER_UID, web_uid: int = _WEB_UID,
          web_group_gid: int = 20) -> dict:
    require(os.geteuid() == expected_uid and expected_uid != web_uid
            and expected_uid != 0, "issuer_uid_invalid")
    st = output_dir.lstat()
    require(stat.S_ISDIR(st.st_mode) and st.st_uid == expected_uid
            and st.st_gid == web_group_gid and st.st_mode & 0o027 == 0,
            "output_dir_not_isolated")
    require(bool(_SHA.fullmatch(expected_main))
            and bool(_SHA.fullmatch(expected_candidate)), "operator_sha_missing")
    main, candidate = remote_state(pr, run_id)
    require(main == expected_main and candidate == expected_candidate,
            "operator_sha_mismatch")
    lane, queue = local_state(lane_id, main, candidate,
                              audit_dir=audit_dir, owner=web_uid)
    review = read_json(secure_bytes(review_path, expected_uid), "review_receipt")
    r9 = read_json(secure_bytes(r9_path, expected_uid), "r9_receipt")
    integration = read_json(secure_bytes(integration_path, expected_uid),
                            "integration_receipt")
    review_fact, r9_fact, integration_fact = check_receipts(
        review, r9, integration, main=main, candidate=candidate)
    log_path = Path(str(r9.get("log_path") or ""))
    require(log_path.is_absolute(), "r9_log_path_invalid")
    raw_log = public_bytes(log_path, web_uid, max_bytes=32 * 1024 * 1024)
    require(hashlib.sha256(raw_log).hexdigest() == r9["log_sha256"]
            and b"ci_gate " in raw_log and b"PASS" in raw_log,
            "r9_log_digest_mismatch")
    root = worktree.resolve(strict=True)
    require(root.is_dir() and root.stat().st_uid == web_uid, "worktree_owner_invalid")
    def git(*args: str) -> str:
        proc = subprocess.run([_git_bin(), "-c", f"safe.directory={root}",
                               "-C", str(root), *args],
                              capture_output=True, text=True, timeout=15,
                              check=False, env={"PATH": "/usr/bin:/bin",
                                                "HOME": "/var/empty",
                                                "GIT_CONFIG_NOSYSTEM": "1",
                                                "GIT_CONFIG_GLOBAL": "/dev/null",
                                                "LC_ALL": "C"})
        require(proc.returncode == 0, "integration_git_unavailable")
        return proc.stdout.strip()
    require(git("rev-parse", "HEAD") == candidate
            and git("status", "--porcelain") == ""
            and git("merge-base", main, candidate) == main,
            "integration_worktree_untrusted")
    payload = {"checked_at": time.time(), "repo": _REPO, "pr_number": pr,
               "run_id": run_id, "main_sha": main, "candidate_sha": candidate,
               "lane": lane, "queue": queue, "review": review_fact,
               "r9": r9_fact, "integration": integration_fact}
    # Fresh read immediately before signing; stale Queue/PR transitions HOLD.
    require(remote_state(pr, run_id) == (main, candidate), "remote_changed")
    require(local_state(lane_id, main, candidate, audit_dir=audit_dir,
                        owner=web_uid) == (lane, queue), "local_state_changed")
    private_pem = secure_bytes(private_dir / "host-ed25519.pem", expected_uid)
    envelope = sign_payload(payload, private_pem)
    filename = f"host-snapshot-pr{pr}-{candidate[:12]}-{run_id}.json"
    target = output_dir / filename
    # Write into issuer-private space first. A failed audit must never leave
    # an unrecorded signed envelope readable by the Web process.
    staging = private_dir / (".snapshot-pending-" + secrets.token_hex(12))
    fd = os.open(staging, os.O_WRONLY | os.O_CREAT | os.O_EXCL |
                 getattr(os, "O_NOFOLLOW", 0), 0o640)
    try:
        os.fchmod(fd, 0o640)  # explicit final mode: survive umask (077 in ci_gate isolated HOME)
        write_all(fd, (json.dumps(envelope, ensure_ascii=False, sort_keys=True) + "\n").encode())
        os.fsync(fd)
    finally:
        os.close(fd)
    audit = {"ts": payload["checked_at"], "event": "host_snapshot_publish_intent",
             "repo": _REPO, "pr": pr, "run_id": run_id,
             "candidate_sha": candidate, "key_id": envelope["key_id"],
             "snapshot_name": filename}
    try:
        audit_fd = os.open(private_dir / "issuer-audit.jsonl",
                           os.O_WRONLY | os.O_CREAT | os.O_APPEND |
                           getattr(os, "O_NOFOLLOW", 0), 0o600)
        try:
            write_all(audit_fd, (json.dumps(audit, sort_keys=True) + "\n").encode())
            os.fsync(audit_fd)
        finally:
            os.close(audit_fd)
        # Atomic no-overwrite publish on the same filesystem. The staging
        # path is inside 0700 private dir, unreadable to the Web UID.
        os.link(staging, target, follow_symlinks=False)
    finally:
        staging.unlink(missing_ok=True)
    return {"decision": "SIGNED", "key_id": envelope["key_id"],
            "candidate_sha": candidate, "snapshot_path": str(target)}


# Recovery facts are a different signed domain from post-CI merge snapshots.
# They never carry a queue slot, shell permit or authorization to skip R9.
_RECOVERY_TYPE = "lfl-review-r9-recovery-v1"
_RECOVERY_TTL = 24 * 3600
_REVIEW_FACT_KEYS = ("source_child_id", "candidate_sha256", "base_sha", "head_sha",
                     "worktree", "content_fingerprint", "reviewer_model",
                     "reviewer_observed_model", "policy_digest", "scope", "created_at")


def check_recovery_receipts(review: dict, r9: dict, *, main: str,
                            candidate: str, now: float) -> tuple[dict, dict]:
    """Validate operator-inspected original facts, not model-written grants."""
    require(bool(_SHA.fullmatch(main)) and bool(_SHA.fullmatch(candidate)),
            "operator_sha_missing")
    require(review.get("base_sha") == main and review.get("head_sha") == candidate
            and review.get("review_type") == "git_push" and review.get("scope") == "tree"
            and review.get("consumed") is True and review.get("terminal") is True
            and review.get("verdict") == "PASS"
            and type(review.get("p0")) is int and type(review.get("p1")) is int
            and review["p0"] == review["p1"] == 0,
            "recovery_review_not_exact_consumed_pass")
    require(all(isinstance(review.get(k), str) and _HEX256.fullmatch(review[k])
                for k in ("candidate_sha256", "content_fingerprint", "policy_digest")),
            "recovery_review_digest_invalid")
    require(all(isinstance(review.get(k), str) and _MODEL_LABEL.fullmatch(review[k])
                for k in ("reviewer_model", "reviewer_observed_model")),
            "recovery_reviewer_invalid")
    child = review.get("source_child_id")
    worktree = review.get("worktree")
    stamp = review.get("created_at")
    require(isinstance(child, str) and bool(re.fullmatch(r"[A-Za-z0-9_-]{1,128}", child))
            and isinstance(worktree, str) and Path(worktree).is_absolute()
            and isinstance(stamp, (int, float)) and not isinstance(stamp, bool)
            and now - _RECOVERY_TTL <= stamp <= now, "recovery_review_identity_or_age_invalid")
    require(r9.get("candidate_sha") == candidate and r9.get("base_sha") == main
            and r9.get("full") is True and r9.get("gate_finished") is True
            and all(type(r9.get(k)) is int and r9[k] == 0 for k in
                    ("gate_exit_code", "log_exit_code", "wrapper_exit_code"))
            and isinstance(r9.get("candidate_tree"), str) and bool(_SHA.fullmatch(r9["candidate_tree"]))
            and all(isinstance(r9.get(k), str) and _HEX256.fullmatch(r9[k])
                    for k in ("log_sha256", "environment_sha256")), "recovery_r9_untrusted")
    return ({k: review[k] for k in _REVIEW_FACT_KEYS},
            {k: r9[k] for k in ("candidate_sha", "base_sha", "candidate_tree", "full",
                                "gate_finished", "gate_exit_code", "log_exit_code",
                                "wrapper_exit_code", "log_sha256", "environment_sha256")})


def issue_recovery(*, review_path: Path, r9_path: Path, private_dir: Path,
                   output_dir: Path, expected_main: str, expected_candidate: str,
                   expected_uid: int = _ISSUER_UID, web_uid: int = _WEB_UID,
                   web_group_gid: int = 20) -> dict:
    """Operator-only re-attestation after inspecting the original review/R9.

    No remote mutation, no arbitrary payload signing, no old grant recovery.
    A new recovery envelope may be issued after restart without a new model call.
    The consumer still rechecks current policy, exact candidate and fresh approval.
    """
    require(os.geteuid() == expected_uid and expected_uid not in (0, web_uid),
            "issuer_uid_invalid")
    st = output_dir.lstat()
    require(stat.S_ISDIR(st.st_mode) and st.st_uid == expected_uid
            and st.st_gid == web_group_gid and st.st_mode & 0o027 == 0,
            "output_dir_not_isolated")
    private_st = private_dir.lstat()
    require(stat.S_ISDIR(private_st.st_mode) and private_st.st_uid == expected_uid
            and private_st.st_mode & 0o077 == 0, "private_dir_not_isolated")
    for path in (review_path, r9_path):
        require(path.resolve().is_relative_to(private_dir.resolve()), "receipt_outside_operator_dir")
    review = read_json(secure_bytes(review_path, expected_uid), "recovery_review")
    r9 = read_json(secure_bytes(r9_path, expected_uid), "recovery_r9")
    now = time.time()
    review_fact, r9_fact = check_recovery_receipts(review, r9, main=expected_main,
                                                  candidate=expected_candidate, now=now)
    log_path = Path(str(r9.get("log_path") or ""))
    require(log_path.is_absolute(), "r9_log_path_invalid")
    raw_log = public_bytes(log_path, web_uid, max_bytes=64 * 1024 * 1024)
    require(hashlib.sha256(raw_log).hexdigest() == r9_fact["log_sha256"],
            "r9_log_digest_mismatch")
    # Only CLEAN is eligible; FLAKY-PASS and pyright=UNKNOWN are explicitly
    # not release/merge PASS even if the wrapper exited zero.
    require(any(line.startswith("✅ ci_gate 全链路通过（".encode())
                for line in raw_log.splitlines()), "r9_clean_verdict_missing")
    payload = {"type": _RECOVERY_TYPE, "checked_at": now, "repo": _REPO,
               "review": review_fact, "r9": r9_fact}
    envelope = sign_payload(payload, secure_bytes(private_dir / "host-ed25519.pem", expected_uid))
    filename = f"review-r9-recovery-{expected_main}-{expected_candidate}-{secrets.token_hex(8)}.json"
    target = output_dir / filename
    staging = private_dir / (".recovery-pending-" + secrets.token_hex(12))
    fd = os.open(staging, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o640)
    try:
        os.fchmod(fd, 0o640)  # explicit final mode: survive umask (077 in ci_gate isolated HOME)
        write_all(fd, (json.dumps(envelope, sort_keys=True, ensure_ascii=False) + "\n").encode())
        os.fsync(fd)
    finally:
        os.close(fd)
    try:
        audit = {"ts": now, "event": "review_r9_recovery_publish_intent", "name": filename,
                 "base_sha": expected_main, "candidate_sha": expected_candidate,
                 "key_id": envelope["key_id"], "source_child_id": review_fact["source_child_id"]}
        afd = os.open(private_dir / "issuer-audit.jsonl", os.O_WRONLY | os.O_CREAT | os.O_APPEND
                      | getattr(os, "O_NOFOLLOW", 0), 0o600)
        try:
            write_all(afd, (json.dumps(audit, sort_keys=True) + "\n").encode())
            os.fsync(afd)
        finally:
            os.close(afd)
        os.link(staging, target, follow_symlinks=False)
    finally:
        staging.unlink(missing_ok=True)
    return {"decision": "SIGNED_RECOVERY_FACTS", "receipt_path": str(target),
            "key_id": envelope["key_id"], "candidate_sha": expected_candidate,
            "execution_authorized": False, "r9_skip_authorized": False}


_RESUME_TYPE = "lfl-review-execution-resume-v1"
_RESUME_KEYS = ("parent_id", "review_type", "target_sha256", "candidate_sha256", "policy_digest")


def check_review_resume(review: dict, request: dict, *, now: float) -> dict:
    """Only an operator-inspected exact whole-tree independent PASS may be re-attested."""
    require(request.get("review_type") in {"full_test", "git_push"}
            and all(isinstance(request.get(k), str) and request[k] == review.get(k)
                    for k in _RESUME_KEYS), "resume_identity_mismatch")
    require(all(_HEX256.fullmatch(request[k]) for k in _RESUME_KEYS[2:])
            and bool(re.fullmatch(r"[A-Za-z0-9_-]{1,128}", request["parent_id"]))
            and isinstance(request.get("process_nonce"), str)
            and bool(re.fullmatch(r"[0-9a-f]{32}", request["process_nonce"])), "resume_request_invalid")
    require(review.get("review_qualification_verified") is True
            and review.get("review_verdict") == "PASS" and review.get("scope") == "tree"
            and review.get("batch_plan_id") == "" and review.get("scope_paths") == []
            and all(type(review.get(k)) is int and review[k] == 0 for k in ("p0", "p1")),
            "resume_review_not_exact_tree_pass")
    stamp = review.get("created_at")
    require(isinstance(stamp, (int, float)) and not isinstance(stamp, bool)
            and now - _RECOVERY_TTL <= stamp <= now, "resume_review_age_invalid")
    require(all(isinstance(review.get(k), str) and _MODEL_LABEL.fullmatch(review[k])
                for k in ("reviewer_model", "reviewer_observed_model"))
            and isinstance(review.get("child_id"), str)
            and bool(re.fullmatch(r"[A-Za-z0-9_-]{1,128}", review["child_id"]))
            and isinstance(review.get("review_text_sha256"), str)
            and bool(_HEX256.fullmatch(review["review_text_sha256"])), "resume_review_evidence_invalid")
    return {"type": _RESUME_TYPE, "repo": _REPO, "checked_at": now, "expires_at": now + 900,
            **{k: request[k] for k in _RESUME_KEYS}, "process_nonce": request["process_nonce"],
            "source_child_id": review["child_id"], "review_text_sha256": review["review_text_sha256"],
            "reviewer_model": review["reviewer_model"], "reviewer_observed_model": review["reviewer_observed_model"],
            "scope": "tree", "operator_reauthorized": True}


def issue_review_resume(*, review_path: Path, request_path: Path, private_dir: Path,
                        output_dir: Path, expected_uid: int = _ISSUER_UID,
                        web_uid: int = _WEB_UID, web_group_gid: int = 20) -> dict:
    """Explicit offline operator reauthorization, not automatic resurrection of old grants."""
    require(os.geteuid() == expected_uid and expected_uid not in (0, web_uid), "issuer_uid_invalid")
    st, private_st = output_dir.lstat(), private_dir.lstat()
    require(stat.S_ISDIR(st.st_mode) and st.st_uid == expected_uid and st.st_gid == web_group_gid
            and st.st_mode & 0o027 == 0, "output_dir_not_isolated")
    require(stat.S_ISDIR(private_st.st_mode) and private_st.st_uid == expected_uid
            and private_st.st_mode & 0o077 == 0, "private_dir_not_isolated")
    for path in (review_path, request_path):
        require(path.resolve().is_relative_to(private_dir.resolve()), "receipt_outside_operator_dir")
    review = read_json(secure_bytes(review_path, expected_uid), "resume_review")
    request = read_json(secure_bytes(request_path, expected_uid), "resume_request")
    payload = check_review_resume(review, request, now=time.time())
    envelope = sign_payload(payload, secure_bytes(private_dir / "host-ed25519.pem", expected_uid))
    name = (f"review-execution-resume-{payload['candidate_sha256']}-"
            f"{payload['target_sha256'][:16]}-{payload['process_nonce']}.json")
    target = output_dir / name
    staging = private_dir / (".resume-pending-" + secrets.token_hex(12))
    fd = os.open(staging, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o640)
    try:
        os.fchmod(fd, 0o640)  # explicit final mode: survive umask (077 in ci_gate isolated HOME)
        write_all(fd, (json.dumps(envelope, sort_keys=True) + "\n").encode())
        os.fsync(fd)
    finally:
        os.close(fd)
    try:
        audit = {"ts": payload["checked_at"], "event": "review_execution_resume_publish_intent",
                 "name": name, "source_child_id": payload["source_child_id"], "key_id": envelope["key_id"]}
        afd = os.open(private_dir / "issuer-audit.jsonl", os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
        try:
            write_all(afd, (json.dumps(audit, sort_keys=True) + "\n").encode())
            os.fsync(afd)
        finally:
            os.close(afd)
        os.link(staging, target, follow_symlinks=False)
    finally:
        staging.unlink(missing_ok=True)
    return {"decision": "SIGNED_REVIEW_RESUME", "receipt_path": str(target),
            "candidate_sha256": payload["candidate_sha256"], "expires_at": payload["expires_at"]}


# ── 跨进程 verify-receipt 审批见证（候选模式；与 R9 恢复同一信任根，不同的签名域）─────────
# 审批记录的签名密钥每进程随机：CLI 进程发起的 verify_receipt 申请在 Web 审批进程恒为「他进程
# 签名」。本模式让运营者离线核对**精确候选**后签发一份短时信封；Web 审批进程据此只发起一张
# **待审**新卡，人工批准与凭证签发仍只在 Web 宿主内经 HostVerifyAuthority 完成。信封不含任何
# 执行授权：不跳过审查、人工批准或 R9，失败一律 HOLD 且零签名。
_WITNESS_TYPE = "lfl-verify-receipt-resume-v1"
_WITNESS_TTL_MAX_S = 900
_WITNESS_TTL_MIN_S = 60
_WITNESS_REQUEST_MAX_BYTES = 64 * 1024
_WITNESS_DIFF_MAX_BYTES = 8 * 1024 * 1024
_WITNESS_NONCE_RE = re.compile(r"[0-9a-f]{32}\Z")
_WITNESS_ID_RE = re.compile(r"[A-Za-z0-9_.:-]{1,128}\Z")
_WITNESS_BRANCH_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,199}\Z")
_WITNESS_BINDINGS = (
    "lane_id", "base_sha", "head_sha", "branch", "worktree", "child_id", "review_sha256",
    "reviewer_model", "owner_session_id", "goal_id", "scope", "source_request_id",
    "source_record_sha256", "frozen_diff_sha256",
)
_WITNESS_BLOCKING_STATES = ("revise_or_fail", "in_flight", "unknown_after_restart", "unavailable")


def check_witness_request(request: dict[str, Any]) -> None:
    """The unsigned request is operator input only: exact shape, never authority."""
    require(isinstance(request, dict) and set(request) == {
        "type", "repo", "note", "target_process_nonce", "envelope_name", *_WITNESS_BINDINGS,
    } and all(isinstance(request[key], str) for key in request), "witness_request_invalid")
    require(request["type"] == _WITNESS_TYPE and request["repo"] == _REPO
            and request["scope"] == "local_merge", "witness_request_invalid")
    require(all(_SHA.fullmatch(request[key]) for key in ("base_sha", "head_sha"))
            and all(_HEX256.fullmatch(request[key]) for key in (
                "review_sha256", "source_record_sha256", "frozen_diff_sha256")),
            "witness_request_invalid")
    require(all(_WITNESS_ID_RE.fullmatch(request[key]) for key in (
                "lane_id", "child_id", "owner_session_id", "goal_id", "source_request_id"))
            and _MODEL_LABEL.fullmatch(request["reviewer_model"]) is not None
            and _WITNESS_BRANCH_RE.fullmatch(request["branch"]) is not None
            and ".." not in request["branch"], "witness_request_invalid")
    worktree = request["worktree"]
    require(worktree.startswith("/") and worktree != "/"
            and str(Path(worktree).resolve()) == worktree, "witness_request_invalid")
    nonce, name = request["target_process_nonce"], request["envelope_name"]
    require(_WITNESS_NONCE_RE.fullmatch(nonce) is not None and name == (
        f"verify-receipt-resume-{request['source_record_sha256'][:16]}-{nonce}.json"),
        "witness_request_invalid")


def _unique_object_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        require(key not in result, "review_duplicate_json_key")
        result[key] = value
    return result


def parse_merge_review_pass(text: str, *, lane_id: str, base: str, head: str) -> None:
    """Same verbatim criteria as the merge gate's non-batched review parsing.

    One JSON object (raw, or a single ```json fence without prose) echoing the exact
    candidate identity, verdict PASS, integer p0=p1=0 and no findings.
    """
    raw = text.strip()
    fence, marker = "```", "```json\n"
    try:
        payload = json.loads(raw, object_pairs_hook=_unique_object_pairs)
    except (ValueError, TypeError):
        require(raw.startswith(marker) and raw.count(fence) == 2 and raw.endswith("\n" + fence),
                "review_not_structured")
        try:
            payload = json.loads(raw[len(marker):-len(fence) - 1].strip(),
                                 object_pairs_hook=_unique_object_pairs)
        except (ValueError, TypeError) as inner:
            raise IssuerHoldError("review_not_structured") from inner
    require(isinstance(payload, dict) and all(
        payload.get(key) == value for key, value in (
            ("gate", "merge"), ("verdict", "PASS"), ("lane_id", lane_id),
            ("base_sha", base), ("head_sha", head),
        )), "review_identity_or_verdict_invalid")
    require(type(payload.get("p0")) is int and type(payload.get("p1")) is int, "review_p0_p1_invalid")
    require(payload["p0"] == 0 and payload["p1"] == 0, "review_p0_p1_blocked")
    findings = payload.get("findings", [])
    require(isinstance(findings, list) and not findings, "review_pass_with_findings")


def _witness_git(cwd: Path, *args: str) -> str:
    try:
        root = cwd.resolve(strict=True)
        proc = subprocess.run(
            [_git_bin(), "-c", f"safe.directory={root}", "-C", str(root), *args],
            capture_output=True, timeout=15, check=False,
            env={"PATH": "/usr/bin:/bin", "HOME": "/var/empty", "LC_ALL": "C",
                 "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
                 "GIT_OPTIONAL_LOCKS": "0", "GIT_NO_REPLACE_OBJECTS": "1"})
    except (OSError, subprocess.SubprocessError) as exc:
        raise IssuerHoldError("witness_git_unavailable") from exc
    require(proc.returncode == 0 and len(proc.stdout) <= _WITNESS_DIFF_MAX_BYTES,
            "witness_git_unavailable")
    try:
        return proc.stdout.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise IssuerHoldError("witness_git_unavailable") from exc


def witness_candidate(request: dict[str, Any], *, repo_root: str = "") -> str:
    """Live Git facts of the exact candidate; returns the frozen diff digest (host formula)."""
    worktree = Path(request["worktree"])
    base, head, branch = request["base_sha"], request["head_sha"], request["branch"]

    def git(*args: str, cwd: Path = worktree) -> str:
        return _witness_git(cwd, *args).strip()

    require(git("rev-parse", "--verify", "HEAD") == head
            and git("rev-parse", "--verify", f"refs/heads/{branch}") == head
            and git("rev-parse", "--verify", "refs/heads/main") == base
            and git("status", "--porcelain") == ""
            and git("merge-base", base, head) == base, "witness_candidate_drift")
    if repo_root:
        main_common = (Path(repo_root) / git("rev-parse", "--git-common-dir", cwd=Path(repo_root))).resolve()
        lane_common = (worktree / git("rev-parse", "--git-common-dir")).resolve()
        require(main_common == lane_common, "witness_candidate_foreign_repo")
    diff = git("diff", "--no-ext-diff", "--no-color", base, head)
    require(bool(diff), "witness_candidate_drift")
    return hashlib.sha256(diff.encode("utf-8")).hexdigest()


def witness_state(request: dict[str, Any], audit_dir: Path, *, owner: int,
                  repo_root: str = "") -> dict[str, Any]:
    """Re-derive every binding from the Web-owned ledgers and live Git; the request proves nothing."""
    lane = next((x for x in reversed(read_rows(audit_dir / "lanes.jsonl", owner))
                 if x.get("lane_id") == request["lane_id"]), None)
    if not isinstance(lane, dict):
        raise IssuerHoldError("witness_lane_untrusted")
    require(lane.get("status") in ("verifying", "merging")
            and type(lane.get("version")) is int and lane["version"] > 0
            and all(lane.get(key) == request[value] for key, value in (
                ("base_main_sha", "base_sha"), ("head_sha", "head_sha"), ("branch", "branch"),
                ("worktree", "worktree"), ("owner_session_id", "owner_session_id"),
                ("goal_id", "goal_id"),
            )), "witness_lane_untrusted")
    try:
        rows = json.loads(public_bytes(audit_dir / "escalation_requests.json", owner))
    except (ValueError, UnicodeDecodeError) as exc:
        raise IssuerHoldError("witness_source_untrusted") from exc
    source = next((x for x in reversed(rows) if isinstance(x, dict)
                   and x.get("id") == request["source_request_id"]), None) if isinstance(rows, list) else None
    if not isinstance(source, dict):
        raise IssuerHoldError("witness_source_untrusted")
    canonical = json.dumps(source, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    host = source.get("host_request")
    require(hashlib.sha256(canonical).hexdigest() == request["source_record_sha256"]
            and source.get("request_kind") == "verify_receipt"
            and source.get("status") == "pending"
            and source.get("session_id") == request["owner_session_id"]
            and source.get("origin_goal_id") == request["goal_id"]
            and isinstance(host, dict)
            and all(host.get(key) == request[value] for key, value in (
                ("host_lane_id", "lane_id"), ("host_base_sha", "base_sha"),
                ("host_head_sha", "head_sha"), ("host_child_id", "child_id"),
                ("host_review_sha256", "review_sha256"),
                ("host_reviewer_model", "reviewer_model"), ("host_scope", "scope"),
            )), "witness_source_untrusted")
    latest: dict[str, dict[str, Any]] = {}
    ledger = audit_dir / "review_obligations.jsonl"
    for row in (read_rows(ledger, owner) if ledger.exists() else []):
        if isinstance(row, dict) and row.get("child_id"):
            latest[str(row["child_id"])] = row
    key = (request["lane_id"], request["base_sha"], request["head_sha"])
    candidate = {child: row for child, row in latest.items()
                 if (row.get("lane_id"), row.get("base"), row.get("head")) == key}
    own = candidate.get(request["child_id"])
    if not isinstance(own, dict):
        raise IssuerHoldError("witness_review_obligation_missing")
    require(own.get("parent") == request["owner_session_id"]
            and own.get("model") == request["reviewer_model"] and own.get("state") == "pass",
            "witness_review_obligation_missing")
    diff_sha = witness_candidate(request, repo_root=repo_root)
    require(own.get("diff_sha256") == diff_sha == request["frozen_diff_sha256"], "witness_candidate_drift")
    require(not [child for child, row in candidate.items()
                 if str(row.get("state") or "") in _WITNESS_BLOCKING_STATES],
            "witness_review_obligation_blocked")
    return {"lane_version": lane["version"], "source": hashlib.sha256(canonical).hexdigest(),
            "obligations": {child: str(row.get("state")) for child, row in sorted(candidate.items())},
            "frozen_diff_sha256": diff_sha}


def operator_confirm(request_sha256: str, facts: dict[str, Any]) -> None:
    """Human approval on the controlling terminal; stdin carries the request itself."""
    try:
        # A controlling terminal is not seekable. Keep stdin for the request.
        with (
            open("/dev/tty", encoding="utf-8") as reader,
            open("/dev/tty", "w", encoding="utf-8") as tty,
        ):
            tty.write(json.dumps(facts, ensure_ascii=False, sort_keys=True, indent=1) + "\n")
            tty.write(f"Type APPROVE {request_sha256[:12]} to issue the witness envelope; "
                      "anything else HOLDs: \n")
            tty.flush()
            reply = reader.readline().strip()
    except OSError as exc:
        raise IssuerHoldError("operator_confirmation_unavailable") from exc
    require(reply == f"APPROVE {request_sha256[:12]}", "operator_confirmation_mismatch")


def issue_verify_receipt_resume(*, request_bytes: bytes, request_sha256: str,
                                review_path: Path, audit_dir: Path, private_dir: Path,
                                output_dir: Path, repo_root: str = "",
                                ttl_seconds: int = _WITNESS_TTL_MAX_S,
                                expected_uid: int = _ISSUER_UID, web_uid: int = _WEB_UID,
                                web_group_gid: int = 20, confirm: Any = None) -> dict:
    """Operator-witnessed re-origination of one cross-process verify-receipt approval.

    Signs only a <=900 s envelope bound to the exact source record, candidate and the
    target approval process. No approval, execution or R9 skip is granted here: the Web
    host re-derives every fact, requires a fresh human browser approval and lets only
    HostVerifyAuthority issue the receipt.
    """
    require(os.geteuid() == expected_uid and expected_uid not in (0, web_uid), "issuer_uid_invalid")
    st, private_st = output_dir.lstat(), private_dir.lstat()
    require(stat.S_ISDIR(st.st_mode) and st.st_uid == expected_uid and st.st_gid == web_group_gid
            and st.st_mode & 0o027 == 0, "output_dir_not_isolated")
    require(stat.S_ISDIR(private_st.st_mode) and private_st.st_uid == expected_uid
            and private_st.st_mode & 0o077 == 0, "private_dir_not_isolated")
    require(review_path.resolve().is_relative_to(private_dir.resolve()), "receipt_outside_operator_dir")
    require(isinstance(request_sha256, str) and bool(_HEX256.fullmatch(request_sha256))
            and 0 < len(request_bytes) <= _WITNESS_REQUEST_MAX_BYTES
            and hashlib.sha256(request_bytes).hexdigest() == request_sha256, "request_digest_mismatch")
    request = read_json(request_bytes, "witness_request")
    check_witness_request(request)
    require(_WITNESS_TTL_MIN_S <= ttl_seconds <= _WITNESS_TTL_MAX_S, "witness_ttl_invalid")
    review = read_json(secure_bytes(review_path, expected_uid), "witness_review")
    answer = review.get("final_answer")
    if not isinstance(answer, str):
        raise IssuerHoldError("witness_review_receipt_invalid")
    require(bool(answer) and review.get("child_id") == request["child_id"],
            "witness_review_receipt_invalid")
    state = witness_state(request, audit_dir, owner=web_uid, repo_root=repo_root)
    parse_merge_review_pass(answer, lane_id=request["lane_id"], base=request["base_sha"],
                            head=request["head_sha"])
    require(hashlib.sha256(answer.encode("utf-8")).hexdigest() == request["review_sha256"],
            "witness_review_digest_mismatch")
    (confirm or operator_confirm)(request_sha256, {
        **{key: request[key] for key in _WITNESS_BINDINGS},
        "target_process_nonce": request["target_process_nonce"],
        "ttl_seconds": ttl_seconds, **state,
    })
    # Fresh read immediately before signing; stale lane/source/obligation/Git transitions HOLD.
    require(witness_state(request, audit_dir, owner=web_uid, repo_root=repo_root) == state,
            "witness_state_changed")
    now = time.time()
    payload = {"type": _WITNESS_TYPE, "repo": _REPO, **{key: request[key] for key in _WITNESS_BINDINGS},
               "target_process_nonce": request["target_process_nonce"],
               "checked_at": now, "expires_at": now + ttl_seconds}
    envelope = sign_payload(payload, secure_bytes(private_dir / "host-ed25519.pem", expected_uid))
    target = output_dir / request["envelope_name"]
    staging = private_dir / (".witness-pending-" + secrets.token_hex(12))
    fd = os.open(staging, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o640)
    try:
        os.fchmod(fd, 0o640)  # explicit final mode: survive umask (077 in ci_gate isolated HOME)
        write_all(fd, (json.dumps(envelope, sort_keys=True, ensure_ascii=False) + "\n").encode())
        os.fsync(fd)
    finally:
        os.close(fd)
    try:
        audit = {"ts": now, "event": "verify_receipt_witness_publish_intent",
                 "name": request["envelope_name"], "lane_id": request["lane_id"],
                 "head_sha": request["head_sha"], "source_request_id": request["source_request_id"],
                 "child_id": request["child_id"],
                 "target_process_nonce": request["target_process_nonce"], "key_id": envelope["key_id"]}
        afd = os.open(private_dir / "issuer-audit.jsonl", os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
        try:
            write_all(afd, (json.dumps(audit, sort_keys=True) + "\n").encode())
            os.fsync(afd)
        finally:
            os.close(afd)
        os.link(staging, target, follow_symlinks=False)  # no overwrite: one envelope per name
    finally:
        staging.unlink(missing_ok=True)
    return {"decision": "SIGNED_VERIFY_RECEIPT_WITNESS", "receipt_path": str(target),
            "key_id": envelope["key_id"], "lane_id": request["lane_id"], "head_sha": request["head_sha"],
            "expires_at": payload["expires_at"], "approval_authorized": False,
            "execution_authorized": False, "r9_skip_authorized": False}


# ── 扩展见证：CLI 普通提权申请（command / host_grant）跨进程验签（Host 见证扩展）────────
# 与 verify-receipt 见证共用同一信任根/密钥与 ≤900 秒时效，但使用独立签名域（type）。
# 只签「精确来源卡 + 命令绑定」的短时信封：不批准、不授权执行；Web 审批进程复核后另发
# 本进程待审卡，人工批准与令牌/持久 grant 仍只在 Web 进程内产生。
_ESCALATION_WITNESS_TYPE = "lfl-escalation-witness-v1"
_ESCALATION_WITNESS_SCOPE = "pending_escalation"
_ESCALATION_WITNESS_KINDS = ("command", "host_grant")
_ESCALATION_WITNESS_BINDINGS = (
    "request_kind", "tool_name", "source_request_id", "source_record_sha256",
    "command_sha256", "command_len", "session_id",
    "origin_goal_id", "origin_goal_generation", "origin_workspace", "host_request_sha256",
)


def check_escalation_witness_request(request: dict[str, Any]) -> None:
    """The unsigned request is operator input only: exact shape, never authority."""
    require(isinstance(request, dict) and set(request) == {
        "type", "repo", "scope", "note", "target_process_nonce", "envelope_name",
        *_ESCALATION_WITNESS_BINDINGS,
    }, "escalation_witness_request_invalid")
    require(all(isinstance(request[key], str) for key in set(request) - {"command_len"})
            and type(request.get("command_len")) is int
            and 0 < request["command_len"] <= 1_000_000,
            "escalation_witness_request_invalid")
    require(request["type"] == _ESCALATION_WITNESS_TYPE and request["repo"] == _REPO
            and request["scope"] == _ESCALATION_WITNESS_SCOPE
            and request["request_kind"] in _ESCALATION_WITNESS_KINDS,
            "escalation_witness_request_invalid")
    require(_HEX256.fullmatch(request["source_record_sha256"]) is not None
            and _HEX256.fullmatch(request["command_sha256"]) is not None
            and (request["host_request_sha256"] == ""
                 or _HEX256.fullmatch(request["host_request_sha256"]) is not None)
            and _WITNESS_ID_RE.fullmatch(request["source_request_id"]) is not None
            and _WITNESS_ID_RE.fullmatch(request["session_id"]) is not None
            and _WITNESS_ID_RE.fullmatch(request["tool_name"]) is not None,
            "escalation_witness_request_invalid")
    require(all(request[key] == "" or _WITNESS_ID_RE.fullmatch(request[key])
                for key in ("origin_goal_id", "origin_goal_generation"))
            and (request["origin_workspace"] == "" or request["origin_workspace"].startswith("/")),
            "escalation_witness_request_invalid")
    require(_WITNESS_NONCE_RE.fullmatch(request["target_process_nonce"]) is not None
            and request["envelope_name"] == (
                f"escalation-witness-{request['source_record_sha256'][:16]}-"
                f"{request['target_process_nonce']}.json"),
            "escalation_witness_request_invalid")


def peer_uid(conn: socket.socket) -> int:
    """Authenticate a connected local peer using the kernel, never a supplied uid."""
    if sys.platform == "darwin":
        getpeereid = ctypes.CDLL(None, use_errno=True).getpeereid
        uid, gid = ctypes.c_uint(), ctypes.c_uint()
        require(getpeereid(conn.fileno(), ctypes.byref(uid), ctypes.byref(gid)) == 0,
                "reader_peer_unavailable")
        return uid.value
    if sys.platform.startswith("linux"):
        raw = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
        return struct.unpack("3i", raw)[1]
    raise IssuerHoldError("reader_peer_unavailable")


def check_reader_peer(conn: socket.socket, expected: int) -> None:
    require(peer_uid(conn) == expected, "reader_peer_invalid")


def _reader_binding(request: dict, audit_dir: Path, phase: int) -> bytes:
    data = json.dumps([request, str(audit_dir.resolve(strict=True)), phase],
                      sort_keys=True, ensure_ascii=False).encode()
    return hashlib.sha256(data).digest()


def _read_frame(conn: socket.socket, limit: int) -> bytes:
    data = bytearray()
    while len(data) <= limit:
        block = conn.recv(min(65536, limit + 1 - len(data)))
        if not block:
            break
        data.extend(block)
    require(0 < len(data) <= limit, "reader_frame_invalid")
    return bytes(data)


def serve_escalation_row(request: dict, audit_dir: Path, owner: int, witness: int,
                         ready: Any, timeout: int = 180) -> None:
    """Operator's unprivileged half. One fixed request, two fresh reads, no key access."""
    require(os.geteuid() == owner, "reader_uid_invalid")
    check_escalation_witness_request(request)
    with tempfile.TemporaryDirectory(prefix="lfl-row-", dir="/tmp") as folder, \
            socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
        path = str(Path(folder) / "source.sock")
        # macOS /tmp inherits wheel. Only the ephemeral endpoints use the
        # operator group. Both peers must independently pass kernel uid checks.
        os.chown(folder, -1, os.getegid())
        server.bind(path)
        if os.stat(path).st_gid != os.getegid():
            os.chown(path, -1, os.getegid())
        os.chmod(path, 0o620)
        os.chmod(folder, 0o710)
        server.listen(1)
        server.settimeout(timeout)
        ready(path)
        for phase in (1, 2):
            conn, _ = server.accept()
            with conn:
                conn.settimeout(5)
                check_reader_peer(conn, witness)
                require(_read_frame(conn, 32) == _reader_binding(request, audit_dir, phase),
                        "reader_binding_invalid")
                row = _ledger_source(request, audit_dir, owner)
                _validated_source_state(request, row)
                conn.sendall(json.dumps(row, ensure_ascii=False).encode())


def read_escalation_row(request: dict, audit_dir: Path, path: str, owner: int,
                        phase: int) -> dict:
    require(bool(re.fullmatch(r"/tmp/lfl-row-[a-z0-9_]{8}/source[.]sock", path)),
            "reader_path_invalid")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(5)
        conn.connect(path)
        check_reader_peer(conn, owner)
        conn.sendall(_reader_binding(request, audit_dir, phase))
        conn.shutdown(socket.SHUT_WR)
        return read_json(_read_frame(conn, 4 * 1024 * 1024), "witness_row")


def escalation_witness_state(request: dict[str, Any], audit_dir: Path, *, owner: int,
                             reader: str = "", phase: int = 1) -> dict[str, Any]:
    source = (read_escalation_row(request, audit_dir, reader, owner, phase)
              if reader else _ledger_source(request, audit_dir, owner))
    return _validated_source_state(request, source)


def _ledger_source(request: dict, audit_dir: Path, owner: int) -> dict:
    try:
        rows = json.loads(public_bytes(audit_dir / "escalation_requests.json", owner))
    except (ValueError, UnicodeDecodeError) as exc:
        raise IssuerHoldError("escalation_source_untrusted") from exc
    source = (next((x for x in reversed(rows) if isinstance(x, dict)
                    and x.get("id") == request["source_request_id"]), None)
              if isinstance(rows, list) else None)
    if not isinstance(source, dict):
        raise IssuerHoldError("escalation_source_untrusted")
    return source


def _validated_source_state(request: dict, source: dict) -> dict[str, Any]:
    require(source.get("id") == request["source_request_id"] and not source.get("token")
            and not source.get("decided_at") and not source.get("consumed_at"),
            "escalation_source_untrusted")
    canonical = json.dumps(source, sort_keys=True, ensure_ascii=False,
                           separators=(",", ":")).encode()
    command, host = source.get("command"), source.get("host_request")
    if not isinstance(command, str):
        raise IssuerHoldError("escalation_source_untrusted")
    require(hashlib.sha256(canonical).hexdigest() == request["source_record_sha256"]
            and source.get("status") == "pending"
            and source.get("request_kind") == request["request_kind"]
            and source.get("tool_name") == request["tool_name"]
            and hashlib.sha256(command.encode("utf-8")).hexdigest() == request["command_sha256"]
            and len(command) == request["command_len"]
            and source.get("command_sha256") == request["command_sha256"]
            and source.get("command_len") == request["command_len"]
            and source.get("session_id") == request["session_id"]
            and str(source.get("origin_goal_id") or "") == request["origin_goal_id"]
            and str(source.get("origin_goal_generation") or "") == request["origin_goal_generation"]
            and str(source.get("origin_workspace") or "") == request["origin_workspace"],
            "escalation_source_untrusted")
    if request["request_kind"] == "host_grant":
        if not isinstance(host, dict):
            raise IssuerHoldError("escalation_source_untrusted")
        raw_command = host.get("host_command_text")
        require(bool(host)
                and all(isinstance(k, str) and k.startswith("host_") for k in host)
                and host.get("host_session_id") == request["session_id"]
                and host.get("host_operation") in ("read", "write")
                and isinstance(host.get("host_canonical_path"), str)
                and host["host_canonical_path"].startswith("/")
                and isinstance(host.get("host_cwd"), str) and host["host_cwd"].startswith("/")
                and isinstance(host.get("host_file_sha256"), str)
                and _HEX256.fullmatch(host["host_file_sha256"]) is not None
                and isinstance(host.get("host_command_sha256"), str)
                and _HEX256.fullmatch(host["host_command_sha256"]) is not None
                and isinstance(raw_command, str) and bool(raw_command)
                and hashlib.sha256(raw_command.encode("utf-8")).hexdigest()
                == host["host_command_sha256"]
                and type(host.get("host_ttl_s")) is int and 1 <= host["host_ttl_s"] <= 600,
                "escalation_source_untrusted")
        host_sha = hashlib.sha256(json.dumps(
            host, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
    else:
        require(host is None, "escalation_source_untrusted")
        host_sha = ""
    require(host_sha == request["host_request_sha256"], "escalation_source_untrusted")
    return {"source_kind": request["request_kind"], "command_sha256": request["command_sha256"],
            "command_preview": command[:2000],
            "justification_preview": str(source.get("justification") or "")[:2000]}


def issue_escalation_witness(*, request_bytes: bytes, request_sha256: str,
                             audit_dir: Path, private_dir: Path, output_dir: Path,
                             ttl_seconds: int = _WITNESS_TTL_MAX_S,
                             expected_uid: int = _ISSUER_UID, web_uid: int = _WEB_UID,
                             web_group_gid: int = 20, confirm: Any = None, reader: str = "") -> dict:
    """Operator-witnessed adoption of one cross-process command/host_grant escalation.

    Signs only a <=900 s envelope bound to the exact source record and its command
    binding. No approval/execution/grant is issued here; the Web host re-derives every
    fact, requires fresh human approval and mints the token/persistent grant itself.
    """
    require(os.geteuid() == expected_uid and expected_uid not in (0, web_uid), "issuer_uid_invalid")
    st, private_st = output_dir.lstat(), private_dir.lstat()
    require(stat.S_ISDIR(st.st_mode) and st.st_uid == expected_uid and st.st_gid == web_group_gid
            and st.st_mode & 0o027 == 0, "output_dir_not_isolated")
    require(stat.S_ISDIR(private_st.st_mode) and private_st.st_uid == expected_uid
            and private_st.st_mode & 0o077 == 0, "private_dir_not_isolated")
    require(isinstance(request_sha256, str) and bool(_HEX256.fullmatch(request_sha256))
            and 0 < len(request_bytes) <= _WITNESS_REQUEST_MAX_BYTES
            and hashlib.sha256(request_bytes).hexdigest() == request_sha256,
            "request_digest_mismatch")
    request = read_json(request_bytes, "escalation_witness_request")
    check_escalation_witness_request(request)
    require(_WITNESS_TTL_MIN_S <= ttl_seconds <= _WITNESS_TTL_MAX_S, "witness_ttl_invalid")
    state = escalation_witness_state(request, audit_dir, owner=web_uid, reader=reader)
    (confirm or operator_confirm)(request_sha256, {
        **{key: request[key] for key in _ESCALATION_WITNESS_BINDINGS},
        "target_process_nonce": request["target_process_nonce"],
        "ttl_seconds": ttl_seconds, **state,
    })
    # Fresh read immediately before signing; any source/state drift HOLDs.
    require(escalation_witness_state(request, audit_dir, owner=web_uid, reader=reader, phase=2) == state,
            "witness_state_changed")
    now = time.time()
    payload = {"type": _ESCALATION_WITNESS_TYPE, "repo": _REPO,
               "scope": _ESCALATION_WITNESS_SCOPE,
               **{key: request[key] for key in _ESCALATION_WITNESS_BINDINGS},
               "target_process_nonce": request["target_process_nonce"],
               "checked_at": now, "expires_at": now + ttl_seconds}
    envelope = sign_payload(payload, secure_bytes(private_dir / "host-ed25519.pem", expected_uid))
    target = output_dir / request["envelope_name"]
    staging = private_dir / (".witness-pending-" + secrets.token_hex(12))
    fd = os.open(staging, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o640)
    try:
        os.fchmod(fd, 0o640)  # explicit final mode: survive umask (077 in ci_gate isolated HOME)
        write_all(fd, (json.dumps(envelope, sort_keys=True, ensure_ascii=False) + "\n").encode())
        os.fsync(fd)
    finally:
        os.close(fd)
    try:
        audit = {"ts": now, "event": "escalation_witness_publish_intent",
                 "name": request["envelope_name"], "request_kind": request["request_kind"],
                 "source_request_id": request["source_request_id"],
                 "command_sha256": request["command_sha256"],
                 "target_process_nonce": request["target_process_nonce"],
                 "key_id": envelope["key_id"]}
        afd = os.open(private_dir / "issuer-audit.jsonl", os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
        try:
            write_all(afd, (json.dumps(audit, sort_keys=True) + "\n").encode())
            os.fsync(afd)
        finally:
            os.close(afd)
        os.link(staging, target, follow_symlinks=False)  # no overwrite: one envelope per name
    finally:
        staging.unlink(missing_ok=True)
    return {"decision": "SIGNED_ESCALATION_WITNESS", "receipt_path": str(target),
            "key_id": envelope["key_id"], "request_kind": request["request_kind"],
            "source_request_id": request["source_request_id"],
            "command_sha256": request["command_sha256"],
            "expires_at": payload["expires_at"], "approval_authorized": False,
            "execution_authorized": False, "r9_skip_authorized": False}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("keygen", "issue", "issue-recovery", "issue-review-resume",
                                           "issue-verify-receipt-resume",
                                           "issue-escalation-witness", "read-escalation-row"), required=True)
    parser.add_argument("--source-socket", default="")
    parser.add_argument("--pr", type=int)
    parser.add_argument("--run-id", type=int)
    parser.add_argument("--lane-id")
    parser.add_argument("--expected-main-sha")
    parser.add_argument("--expected-candidate-sha")
    parser.add_argument("--worktree")
    parser.add_argument("--audit-dir")
    parser.add_argument("--review-receipt")
    parser.add_argument("--resume-request")
    parser.add_argument("--r9-receipt")
    parser.add_argument("--integration-receipt")
    parser.add_argument("--request-sha256")
    parser.add_argument("--ttl-seconds", type=int, default=_WITNESS_TTL_MAX_S)
    parser.add_argument("--repo-root")
    args = parser.parse_args(argv)
    try:
        # A same-UID model tool or non-isolated Python invocation cannot
        # silently become the production issuer.
        if os.geteuid() == _ISSUER_UID:
            require(bool(sys.flags.isolated and sys.flags.no_site),
                    "issuer_python_not_isolated")
        require(not args.source_socket or args.mode == "issue-escalation-witness",
                "reader_mode_invalid")
        if args.mode == "read-escalation-row":
            require(os.geteuid() == _WEB_UID and bool(sys.flags.isolated and sys.flags.no_site)
                    and sys.stdout.isatty(), "reader_operator_required")
            require(bool(args.request_sha256 and args.audit_dir), "required_argument_missing")
            data = sys.stdin.buffer.read(_WITNESS_REQUEST_MAX_BYTES + 1)
            require(0 < len(data) <= _WITNESS_REQUEST_MAX_BYTES
                    and hashlib.sha256(data).hexdigest() == args.request_sha256,
                    "request_digest_mismatch")
            serve_escalation_row(read_json(data, "escalation_witness_request"),
                                 Path(args.audit_dir), _WEB_UID, _ISSUER_UID,
                                 lambda path: print("--source-socket", path, flush=True))
            print("ROW_READ_COMPLETE (no approval or signing by reader)")
            return 0
        if args.mode == "keygen":
            result = keygen(_BASE / "private")
        elif args.mode == "issue-verify-receipt-resume":
            # The unsigned request arrives on stdin; approval is typed on /dev/tty.
            require(bool(args.request_sha256 and args.review_receipt and args.audit_dir),
                    "required_argument_missing")
            result = issue_verify_receipt_resume(
                request_bytes=sys.stdin.buffer.read(_WITNESS_REQUEST_MAX_BYTES + 1),
                request_sha256=str(args.request_sha256), review_path=Path(args.review_receipt),
                audit_dir=Path(args.audit_dir), private_dir=_BASE / "private",
                output_dir=_BASE / "receipts", repo_root=args.repo_root or "",
                ttl_seconds=int(args.ttl_seconds))
        elif args.mode == "issue-escalation-witness":
            # Same stdin request / tty approval posture; no lane/review material.
            require(bool(args.request_sha256 and args.audit_dir), "required_argument_missing")
            result = issue_escalation_witness(
                request_bytes=sys.stdin.buffer.read(_WITNESS_REQUEST_MAX_BYTES + 1),
                request_sha256=str(args.request_sha256), audit_dir=Path(args.audit_dir),
                private_dir=_BASE / "private", output_dir=_BASE / "receipts",
                ttl_seconds=int(args.ttl_seconds), reader=args.source_socket)
        elif args.mode == "issue-review-resume":
            require(bool(args.review_receipt and args.resume_request), "required_argument_missing")
            result = issue_review_resume(review_path=Path(args.review_receipt), request_path=Path(args.resume_request),
                                         private_dir=_BASE / "private", output_dir=_BASE / "receipts")
        elif args.mode == "issue-recovery":
            require(all((args.expected_main_sha, args.expected_candidate_sha,
                         args.review_receipt, args.r9_receipt)), "required_argument_missing")
            result = issue_recovery(review_path=Path(args.review_receipt),
                                    r9_path=Path(args.r9_receipt), private_dir=_BASE / "private",
                                    output_dir=_BASE / "receipts", expected_main=args.expected_main_sha,
                                    expected_candidate=args.expected_candidate_sha)
        else:
            require(all((args.pr, args.run_id, args.lane_id,
                         args.expected_main_sha, args.expected_candidate_sha,
                         args.worktree, args.audit_dir,
                         args.review_receipt, args.r9_receipt,
                         args.integration_receipt)), "required_argument_missing")
            for p in (args.review_receipt, args.r9_receipt, args.integration_receipt):
                require(Path(p).resolve().is_relative_to((_BASE / "private").resolve()),
                        "receipt_outside_operator_dir")
            result = issue(pr=args.pr, run_id=args.run_id, lane_id=args.lane_id,
                           worktree=Path(args.worktree), review_path=Path(args.review_receipt),
                           r9_path=Path(args.r9_receipt),
                           integration_path=Path(args.integration_receipt),
                           private_dir=_BASE / "private", output_dir=_BASE / "receipts",
                           audit_dir=Path(args.audit_dir),
                           expected_main=args.expected_main_sha,
                           expected_candidate=args.expected_candidate_sha)
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
        return 0
    except (IssuerHoldError, OSError, ValueError, subprocess.TimeoutExpired) as exc:
        print(json.dumps({"decision": "HOLD", "reason": str(exc),
                          "signed": False, "private_key_exposed": False}),
              file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
