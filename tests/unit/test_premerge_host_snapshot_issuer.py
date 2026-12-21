"""Independent operator Host issuer: key isolation, live state and signature tests."""
from __future__ import annotations

import hashlib
import io
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from premerge_host import _verified_snapshot
from premerge_host_snapshot_issuer import (
    IssuerHoldError,
    check_receipts,
    crypto,
    fetch_json,
    keygen,
    local_state,
    public_bytes,
    read_rows,
    remote_state,
    secure_bytes,
    sign_payload,
    write_all,
)

MAIN = "a" * 40
CANDIDATE = "b" * 40
LANE = "lane-test"


@pytest.fixture
def crypto_for_unit_tests(monkeypatch):
    """Exercise real Ed25519 without depending on macOS-only installed site.

    Production crypto() still enforces the root-owned site; that security
    boundary is independently covered by the negative test below.
    """
    from Crypto.PublicKey import ECC
    from Crypto.Signature import eddsa

    monkeypatch.setattr("premerge_host_snapshot_issuer.crypto",
                        lambda: (ECC, eddsa))
    return ECC, eddsa


def test_crypto_rejects_missing_or_untrusted_runtime(tmp_path, monkeypatch):
    missing = tmp_path / "missing-site"
    monkeypatch.setattr("premerge_host_snapshot_issuer._TRUSTED_SITE", str(missing))
    with pytest.raises(FileNotFoundError):
        crypto()
    untrusted = tmp_path / "user-owned-site"
    untrusted.mkdir()
    monkeypatch.setattr("premerge_host_snapshot_issuer._TRUSTED_SITE", str(untrusted))
    with pytest.raises(IssuerHoldError, match="crypto_runtime_untrusted"):
        crypto()


def test_ed25519_signature_is_accepted_by_real_host_verifier(crypto_for_unit_tests):
    ecc, _ = crypto_for_unit_tests
    key = ecc.generate(curve="Ed25519")
    payload = {"checked_at": time.time(), "main_sha": MAIN,
               "candidate_sha": CANDIDATE, "repo": "deyi2026/llm-first-loop"}
    envelope = sign_payload(payload, key.export_key(format="PEM").encode())
    assert _verified_snapshot(envelope, key.public_key().export_key(format="PEM"),
                              time.time()) == payload
    envelope["payload"]["main_sha"] = CANDIDATE
    with pytest.raises(Exception, match="host_snapshot_signature_invalid"):
        _verified_snapshot(envelope, key.public_key().export_key(format="PEM"),
                           time.time())


def test_keygen_requires_separate_owner_and_refuses_reuse(tmp_path, crypto_for_unit_tests):
    directory = tmp_path / "private"
    directory.mkdir(mode=0o700)
    with pytest.raises(IssuerHoldError, match="issuer_uid_invalid"):
        keygen(directory, expected_uid=os.geteuid() + 1)
    result = keygen(directory, expected_uid=os.geteuid())
    assert result["key_id"] and Path(result["private_path"]).stat().st_mode & 0o077 == 0
    assert b"PRIVATE KEY" in secure_bytes(Path(result["private_path"]), os.geteuid())
    with pytest.raises(FileExistsError):
        keygen(directory, expected_uid=os.geteuid())


def test_private_key_rejects_symlink_and_permissive_mode(tmp_path):
    private = tmp_path / "key.pem"
    private.write_text("secret")
    private.chmod(0o644)
    with pytest.raises(IssuerHoldError, match="evidence_mode_or_size_invalid"):
        secure_bytes(private, os.geteuid())
    private.chmod(0o600)
    assert secure_bytes(private, os.geteuid()) == b"secret"
    link = tmp_path / "link.pem"
    link.symlink_to(private)
    with pytest.raises(OSError):
        secure_bytes(link, os.geteuid())


def test_public_authority_file_refuses_world_writable(tmp_path):
    file = tmp_path / "queue.jsonl"
    file.write_text('{}\n')
    file.chmod(0o666)
    with pytest.raises(IssuerHoldError, match="authority_file_writable_or_large"):
        public_bytes(file, os.geteuid())
    file.chmod(0o644)
    assert read_rows(file, os.geteuid()) == [{}]


def test_write_all_handles_short_writes_and_rejects_zero_progress(monkeypatch):
    read_fd, write_fd = os.pipe()
    original_write = os.write
    try:
        monkeypatch.setattr("premerge_host_snapshot_issuer.os.write",
                            lambda fd, data: original_write(fd, bytes(data)[:2]))
        write_all(write_fd, b"abcdefg")
        assert os.read(read_fd, 7) == b"abcdefg"
        monkeypatch.setattr("premerge_host_snapshot_issuer.os.write",
                            lambda fd, data: 0)
        with pytest.raises(IssuerHoldError, match="issuer_write_incomplete"):
            write_all(write_fd, b"x")
    finally:
        os.close(write_fd)
        os.close(read_fd)


def receipts():
    return (
        {"candidate_sha": CANDIDATE, "terminal": True, "verdict": "PASS",
         "p0": 0, "p1": 0, "reviewer_model": "glm/glm-5.3-flash",
         "reviewer_session_id": "review-session"},
        {"candidate_sha": CANDIDATE, "full": True, "exit_code": 0,
         "log_sha256": "a" * 64},
        {"candidate_sha": CANDIDATE, "main_sha": MAIN,
         "contracts_verified": True, "merge_tree_clean": True},
    )


def test_operator_owned_receipts_required_for_review_r9_integration():
    review, r9, integration = receipts()
    a, b, c = check_receipts(review, r9, integration,
                             main=MAIN, candidate=CANDIDATE)
    assert a["terminal"] and b["exit_code"] == 0 and c["clean"]
    for model in ("deepseek/deepseek-v4-flash", "glm-5.3-flash"):
        independent = dict(review, reviewer_model=model)
        accepted, _, _ = check_receipts(independent, r9, integration,
                                        main=MAIN, candidate=CANDIDATE)
        assert accepted["reviewer_model"] == model
    for which, field, value in (
        (0, "verdict", "REVISE"), (0, "p1", 1),
        (0, "p0", False), (0, "p1", False),
        (0, "reviewer_model", ""), (0, "reviewer_model", "bad\nmodel"),
        (0, "reviewer_model", "a" * 129), (0, "reviewer_model", 42),
        (1, "exit_code", 1), (1, "log_sha256", "0"),
        (2, "contracts_verified", False), (2, "main_sha", CANDIDATE),
    ):
        copies = [dict(x) for x in receipts()]
        copies[which][field] = value
        with pytest.raises(IssuerHoldError):
            check_receipts(*copies, main=MAIN, candidate=CANDIDATE)


def state_fixture(tmp_path):
    audit = tmp_path / "audit"
    audit.mkdir()
    lane = {"lane_id": LANE, "status": "merging", "head_sha": CANDIDATE,
            "base_main_sha": MAIN, "version": 4, "verify_ref": "review-1"}
    queue = {"queue_id": "q-1", "lane_id": LANE, "status": "merging",
             "head_sha": CANDIDATE, "base_main_sha": MAIN,
             "slot_acquired_at": "2026-11-17T01:00:00+08:00", "slot_owner": "operator",
             "version": 3, "last_preflight": {"main_head": MAIN, "verdict": "pass"},
             "stale": False}
    board = {"main_head": MAIN, "degraded": False, "lanes": [dict(lane)]}
    def write(name, rows):
        (audit / name).write_text("".join(json.dumps(x) + "\n" for x in rows))
    write("lanes.jsonl", [lane])
    write("merge_queue.jsonl", [queue])
    return audit, lane, queue, board, write


def test_real_queue_merging_and_exclusive_slot_is_required(tmp_path):
    audit, lane, queue, board, write = state_fixture(tmp_path)
    a, b = local_state(LANE, MAIN, CANDIDATE, audit_dir=audit,
                       owner=os.geteuid(), board=board)
    assert a["status"] == b["status"] == "merging" and b["slot_held"]
    for status, slot in (("ready_for_confirm", ""),
                         ("ready_for_confirm", "2026-11-17T01:00:00+08:00"),
                         ("merging", ""), ("preflight", "2026-11-17T01:00:00+08:00")):
        bad = dict(queue, status=status, slot_acquired_at=slot)
        write("merge_queue.jsonl", [bad])
        with pytest.raises(IssuerHoldError):
            local_state(LANE, MAIN, CANDIDATE, audit_dir=audit,
                        owner=os.geteuid(), board=board)
    write("merge_queue.jsonl", [queue, dict(queue, lane_id="other")])
    with pytest.raises(IssuerHoldError, match="merge_slot_not_exclusive"):
        local_state(LANE, MAIN, CANDIDATE, audit_dir=audit,
                    owner=os.geteuid(), board=board)


@pytest.mark.parametrize("degraded", [True, ["audit_state_incomplete"],
                                       {"reason": "missing"}, None, 0, ""])
def test_board_degraded_fails_closed(tmp_path, degraded):
    audit, _, _, board, _ = state_fixture(tmp_path)
    board["degraded"] = degraded
    with pytest.raises(IssuerHoldError, match="board_main_untrusted"):
        local_state(LANE, MAIN, CANDIDATE, audit_dir=audit,
                    owner=os.geteuid(), board=board)


def test_board_missing_degraded_fails_closed(tmp_path):
    audit, _, _, board, _ = state_fixture(tmp_path)
    del board["degraded"]
    with pytest.raises(IssuerHoldError, match="board_main_untrusted"):
        local_state(LANE, MAIN, CANDIDATE, audit_dir=audit,
                    owner=os.geteuid(), board=board)


def test_board_empty_degraded_list_is_healthy(tmp_path):
    audit, _, _, board, _ = state_fixture(tmp_path)
    board["degraded"] = []
    lane, queue = local_state(LANE, MAIN, CANDIDATE, audit_dir=audit,
                              owner=os.geteuid(), board=board)
    assert lane["status"] == queue["status"] == "merging"


def test_lane_board_version_drift_and_preflight_failure_hold(tmp_path):
    audit, lane, queue, board, write = state_fixture(tmp_path)
    board["lanes"][0]["version"] += 1
    with pytest.raises(IssuerHoldError, match="lane_snapshot_untrusted"):
        local_state(LANE, MAIN, CANDIDATE, audit_dir=audit,
                    owner=os.geteuid(), board=board)
    board["lanes"][0]["version"] -= 1
    write("merge_queue.jsonl", [dict(queue, last_preflight={"main_head": MAIN, "verdict": "fail"})])
    with pytest.raises(IssuerHoldError, match="queue_snapshot_untrusted"):
        local_state(LANE, MAIN, CANDIDATE, audit_dir=audit,
                    owner=os.geteuid(), board=board)


def test_remote_run_identity_must_be_green(monkeypatch):
    from premerge_host_snapshot_issuer import _REPO
    prefix = "https://api.github.com/repos/" + _REPO
    data = {
        prefix + "/branches/main": {"commit": {"sha": MAIN}},
        prefix + "/pulls/52": {"state": "open", "draft": False,
                                "head": {"sha": CANDIDATE},
                                "base": {"sha": MAIN, "ref": "main"},
                                "merge_commit_sha": "c" * 40},
        prefix + "/actions/runs/123": {"id": 123, "event": "pull_request",
                                      "status": "completed", "conclusion": "success",
                                      "head_sha": CANDIDATE},
    }
    monkeypatch.setattr("premerge_host_snapshot_issuer.fetch_json", lambda url: data[url])
    assert remote_state(52, 123) == (MAIN, CANDIDATE)
    data[prefix + "/actions/runs/123"]["conclusion"] = "failure"
    with pytest.raises(IssuerHoldError, match="ci_run_not_verified"):
        remote_state(52, 123)


def test_no_arbitrary_url_or_signer_web_route():
    with pytest.raises(IssuerHoldError, match="url_not_allowlisted"):
        fetch_json("https://attacker.invalid/sign")


def test_operator_issuer_atomic_publish_and_no_overwrite(tmp_path, monkeypatch, crypto_for_unit_tests):
    """Synthetic end-to-end issue path; live source checks are tested separately."""
    import hashlib
    from types import SimpleNamespace

    from premerge_host_snapshot_issuer import issue

    private_dir = tmp_path / "private"
    private_dir.mkdir(mode=0o700)
    output_dir = tmp_path / "receipts"
    output_dir.mkdir(mode=0o750)
    web_group_gid = output_dir.lstat().st_gid
    keygen(private_dir, expected_uid=os.geteuid())
    review, r9, integration = receipts()
    raw_log = b"pytest summary\nci_gate all tests PASS\n"
    r9["log_sha256"] = hashlib.sha256(raw_log).hexdigest()
    r9["log_path"] = str(tmp_path / "r9.log")
    (tmp_path / "r9.log").write_bytes(raw_log)
    paths = []
    for name, data in (("review", review), ("r9", r9), ("integration", integration)):
        path = private_dir / (name + ".json")
        path.write_text(json.dumps(data))
        path.chmod(0o600)
        paths.append(path)
    worktree = tmp_path / "candidate"
    worktree.mkdir()
    monkeypatch.setattr("premerge_host_snapshot_issuer.remote_state",
                        lambda pr, run_id: (MAIN, CANDIDATE))
    lane = {"lane_id": LANE, "status": "merging", "version": 3,
            "head_sha": CANDIDATE, "base_main_sha": MAIN, "verify_ref": "v"}
    queue = {"queue_id": "q", "lane_id": LANE, "status": "merging",
             "version": 2, "slot_held": True, "last_preflight_main_sha": MAIN}
    monkeypatch.setattr("premerge_host_snapshot_issuer.local_state",
                        lambda *args, **kwargs: (lane, queue))
    monkeypatch.setattr("premerge_host_snapshot_issuer.public_bytes",
                        lambda *args, **kwargs: raw_log)
    orig_stat = Path.stat

    def owner_stat(self, *args, **kwargs):
        st = orig_stat(self, *args, **kwargs)
        if self == worktree:
            return SimpleNamespace(st_uid=os.geteuid() + 1, st_mode=st.st_mode)
        return st

    monkeypatch.setattr(Path, "stat", owner_stat)

    def fake_git(cmd, **kwargs):
        if "rev-parse" in cmd:
            return SimpleNamespace(returncode=0, stdout=CANDIDATE)
        if "merge-base" in cmd:
            return SimpleNamespace(returncode=0, stdout=MAIN)
        return SimpleNamespace(returncode=0, stdout="")

    monkeypatch.setattr("premerge_host_snapshot_issuer.subprocess.run", fake_git)
    params = dict(pr=53, run_id=123, lane_id=LANE, worktree=worktree,
                  review_path=paths[0], r9_path=paths[1], integration_path=paths[2],
                  private_dir=private_dir, output_dir=output_dir,
                  audit_dir=tmp_path, expected_main=MAIN, expected_candidate=CANDIDATE,
                  expected_uid=os.geteuid(), web_uid=os.geteuid() + 1,
                  web_group_gid=web_group_gid)
    result = issue(**params)
    assert result["decision"] == "SIGNED"
    output = Path(result["snapshot_path"])
    assert output.is_file() and output.stat().st_mode & 0o007 == 0
    envelope = json.loads(output.read_text())
    ecc, _ = crypto_for_unit_tests
    public = ecc.import_key(secure_bytes(private_dir / "host-ed25519.pem", os.geteuid()))
    assert _verified_snapshot(envelope, public.public_key().export_key(format="PEM"),
                              time.time())["queue"]["status"] == "merging"
    assert "host_snapshot_publish_intent" in (private_dir / "issuer-audit.jsonl").read_text()
    with pytest.raises(FileExistsError):
        issue(**params)
    assert len(list(private_dir.glob(".snapshot-pending-*"))) == 0


def test_operator_issuer_rejects_wrong_output_dir_group(tmp_path):
    """output_dir st_gid must match the claimed web group; mismatch is fail-closed."""
    from premerge_host_snapshot_issuer import IssuerHoldError, issue

    output_dir = tmp_path / "receipts"
    output_dir.mkdir(mode=0o750)
    actual_gid = output_dir.lstat().st_gid
    params = dict(pr=53, run_id=123, lane_id=LANE,
                  worktree=tmp_path / "candidate",
                  review_path=tmp_path / "review.json",
                  r9_path=tmp_path / "r9.json",
                  integration_path=tmp_path / "integration.json",
                  private_dir=tmp_path / "private", output_dir=output_dir,
                  audit_dir=tmp_path, expected_main=MAIN, expected_candidate=CANDIDATE,
                  expected_uid=os.geteuid(), web_uid=os.geteuid() + 1,
                  web_group_gid=actual_gid + 1)
    with pytest.raises(IssuerHoldError, match="output_dir_not_isolated"):
        issue(**params)


def test_operator_issuer_rejects_permissive_output_dir(tmp_path):
    """Group-writable or other-readable output_dir must be rejected regardless of gid."""
    from premerge_host_snapshot_issuer import IssuerHoldError, issue

    for mode in (0o770, 0o755, 0o757):
        output_dir = tmp_path / f"receipts_{oct(mode)}"
        output_dir.mkdir()
        output_dir.chmod(mode)
        actual_gid = output_dir.lstat().st_gid
        params = dict(pr=53, run_id=123, lane_id=LANE,
                      worktree=tmp_path / "candidate",
                      review_path=tmp_path / "review.json",
                      r9_path=tmp_path / "r9.json",
                      integration_path=tmp_path / "integration.json",
                      private_dir=tmp_path / "private", output_dir=output_dir,
                      audit_dir=tmp_path, expected_main=MAIN, expected_candidate=CANDIDATE,
                      expected_uid=os.geteuid(), web_uid=os.geteuid() + 1,
                      web_group_gid=actual_gid)
        with pytest.raises(IssuerHoldError, match="output_dir_not_isolated"):
            issue(**params)



def recovery_inputs(now):
    review = {"source_child_id": "child-review-1", "candidate_sha256": "c" * 64,
              "base_sha": MAIN, "head_sha": CANDIDATE, "worktree": "/tmp/repo",
              "content_fingerprint": "d" * 64, "policy_digest": "e" * 64,
              "reviewer_model": "glm/glm-5.3-flash", "reviewer_observed_model": "glm-5.3-flash",
              "scope": "tree", "created_at": now - 1, "review_type": "git_push",
              "consumed": True, "terminal": True, "verdict": "PASS", "p0": 0, "p1": 0}
    r9 = {"candidate_sha": CANDIDATE, "base_sha": MAIN, "candidate_tree": "f" * 40,
          "full": True, "gate_finished": True, "gate_exit_code": 0, "log_exit_code": 0,
          "wrapper_exit_code": 0, "log_sha256": "1" * 64, "environment_sha256": "2" * 64}
    return review, r9


def test_recovery_facts_require_exact_consumed_review_and_full_r9():
    from premerge_host_snapshot_issuer import check_recovery_receipts
    now = time.time()
    review, r9 = recovery_inputs(now)
    a, b = check_recovery_receipts(review, r9, main=MAIN, candidate=CANDIDATE, now=now)
    assert a["source_child_id"] == "child-review-1" and b["full"] is True
    for which, key, value in (
        (0, "consumed", False), (0, "scope", "patch"), (0, "verdict", "REVISE"),
        (0, "p1", 1), (0, "p0", False), (0, "created_at", now + 1),
        (0, "created_at", now - 86401), (0, "policy_digest", ""),
        (0, "reviewer_observed_model", ""), (1, "candidate_sha", MAIN),
        (1, "full", False), (1, "gate_exit_code", False), (1, "log_exit_code", 1),
        (1, "environment_sha256", ""), (1, "candidate_tree", "bad"),
    ):
        inputs = [dict(review), dict(r9)]
        inputs[which][key] = value
        with pytest.raises(IssuerHoldError):
            check_recovery_receipts(*inputs, main=MAIN, candidate=CANDIDATE, now=now)


def test_recovery_issuer_keeps_operator_boundary_and_signature(tmp_path, crypto_for_unit_tests, monkeypatch):
    import hashlib

    import premerge_host_snapshot_issuer as issuer
    uid = os.geteuid()
    if uid == 0:
        pytest.skip("operator UID must be non-root")
    private = tmp_path / "private"
    private.mkdir(mode=0o700)
    output = tmp_path / "receipts"
    output.mkdir(mode=0o750)
    keygen(private, expected_uid=uid)
    review, r9 = recovery_inputs(time.time())
    log = tmp_path / "gate.log"
    log.write_bytes("✅ ci_gate 全链路通过（clean）\n".encode())
    r9.update(log_path=str(log), log_sha256=hashlib.sha256(log.read_bytes()).hexdigest())
    rp, gp = private / "review.json", private / "r9.json"
    for path, row in ((rp, review), (gp, r9)):
        path.write_text(json.dumps(row))
        path.chmod(0o600)
    args = dict(review_path=rp, r9_path=gp, private_dir=private, output_dir=output,
                expected_main=MAIN, expected_candidate=CANDIDATE, expected_uid=uid,
                web_uid=uid + 1, web_group_gid=output.stat().st_gid)
    with pytest.raises(IssuerHoldError, match="issuer_uid_invalid"):
        issuer.issue_recovery(**{**args, "web_uid": uid})
    # Production reads a Web-owned log. Emulate that owner check only here.
    original = issuer.public_bytes
    monkeypatch.setattr(issuer, "public_bytes", lambda p, owner, **kw: original(p, uid, **kw))
    result = issuer.issue_recovery(**args)
    assert result["decision"] == "SIGNED_RECOVERY_FACTS"
    assert not result["execution_authorized"] and not result["r9_skip_authorized"]
    envelope = json.loads(Path(result["receipt_path"]).read_text())
    ecc, eddsa = crypto_for_unit_tests
    key = ecc.import_key((private / "host-ed25519.pem").read_bytes()).public_key()
    import base64
    eddsa.new(key, "rfc8032").verify(json.dumps(envelope["payload"], sort_keys=True,
        separators=(",", ":"), ensure_ascii=False).encode(), base64.b64decode(envelope["signature_ed25519"]))
    assert envelope["payload"]["type"] == "lfl-review-r9-recovery-v1"
    assert "review_r9_recovery_publish_intent" in (private / "issuer-audit.jsonl").read_text()
    log.write_bytes(b"tampered")
    with pytest.raises(IssuerHoldError, match="r9_log_digest_mismatch"):
        issuer.issue_recovery(**args)
    log.write_bytes("⚠️ ci_gate 全链路完成：FLAKY-PASS\n".encode())
    r9["log_sha256"] = hashlib.sha256(log.read_bytes()).hexdigest()
    gp.write_text(json.dumps(r9))
    with pytest.raises(IssuerHoldError, match="r9_clean_verdict_missing"):
        issuer.issue_recovery(**args)


def test_review_resume_issuer_requires_exact_tree_pass_and_separate_operator(tmp_path, crypto_for_unit_tests):
    import premerge_host_snapshot_issuer as issuer
    uid = os.geteuid()
    if uid == 0:
        pytest.skip("operator UID must be non-root")
    private, output = tmp_path / "private", tmp_path / "receipts"
    private.mkdir(mode=0o700)
    output.mkdir(mode=0o750)
    keygen(private, expected_uid=uid)
    request = {"parent_id": "author-1", "review_type": "full_test", "target_sha256": "a" * 64,
               "candidate_sha256": "b" * 64, "policy_digest": "c" * 64, "process_nonce": "d" * 32}
    review = {**request, "review_qualification_verified": True, "review_verdict": "PASS", "scope": "tree",
              "scope_paths": [], "batch_plan_id": "", "p0": 0, "p1": 0, "created_at": time.time() - 5,
              "reviewer_model": "glm/glm-5.3-flash", "reviewer_observed_model": "glm-5.3-flash",
              "child_id": "original-child", "review_text_sha256": "e" * 64}
    for invalid in ({**review, "scope": "patch"}, {**review, "batch_plan_id": "batch"},
                    {**review, "p1": 1}, {**review, "candidate_sha256": "f" * 64}):
        with pytest.raises(IssuerHoldError):
            issuer.check_review_resume(invalid, request, now=time.time())
    rp, qp = private / "review.json", private / "request.json"
    for path, row in ((rp, review), (qp, request)):
        path.write_text(json.dumps(row))
        path.chmod(0o600)
    args = dict(review_path=rp, request_path=qp, private_dir=private, output_dir=output,
                expected_uid=uid, web_uid=uid + 1, web_group_gid=output.stat().st_gid)
    with pytest.raises(IssuerHoldError, match="issuer_uid_invalid"):
        issuer.issue_review_resume(**{**args, "web_uid": uid})
    result = issuer.issue_review_resume(**args)
    assert result["decision"] == "SIGNED_REVIEW_RESUME"
    envelope = json.loads(Path(result["receipt_path"]).read_text())
    assert envelope["payload"]["process_nonce"] == request["process_nonce"]
    assert envelope["payload"]["operator_reauthorized"] is True
    with pytest.raises(FileExistsError):
        issuer.issue_review_resume(**args)


def test_parallel_read_only_preflight_does_not_block_host_but_legacy_slot_does(tmp_path):
    audit, lane, queue, board, write = state_fixture(tmp_path)
    other = dict(queue, lane_id="other", status="preflight", slot_acquired_at="")
    write("merge_queue.jsonl", [queue, other])
    _, signed_queue = local_state(LANE, MAIN, CANDIDATE, audit_dir=audit,
                                  owner=os.geteuid(), board=board)
    assert signed_queue["slot_held"]
    for legacy in (dict(other, slot_acquired_at=queue["slot_acquired_at"]),
                   {k: v for k, v in other.items() if k != "slot_acquired_at"}):
        write("merge_queue.jsonl", [queue, legacy])
        with pytest.raises(IssuerHoldError, match="merge_slot_not_exclusive"):
            local_state(LANE, MAIN, CANDIDATE, audit_dir=audit, owner=os.geteuid(), board=board)


# ── 跨进程 verify-receipt 审批见证签发端（候选模式）：只签短时信封，不授予审批/执行资格 ──────

_W_OWNER = "session-cli-owner-00000001"
_W_GOAL = "GOAL-test-witness-issuer"
_W_MODEL = "glm/glm-5.3-flash"
_W_BRANCH = "fix/witness-issuer-candidate"
_W_CHILD = "subagent_22428ddb602f"
_W_ORIGINATOR = '''
import hashlib, json, sys
from pathlib import Path
from llm_loop.tools.escalation import EscalationStore, witness_record_digest

audit, lane_id, base, head, child, review_sha, owner, goal = sys.argv[1:9]
store = EscalationStore(Path(audit) / "escalation_requests.json")
command = (f"[host-verify-receipt] lane={lane_id} base={base} head={head} child={child} "
           f"review_sha256={review_sha} scope=local_merge")
rec = store.create(
    tool_name="verify_receipt_issue", command=command, justification="独立只读 merge Reviewer 已 PASS。",
    session_id=owner, kind="verify_receipt", origin_goal_id=goal,
    extra={"host_lane_id": lane_id, "host_base_sha": base, "host_head_sha": head,
           "host_child_id": child, "host_review_sha256": review_sha, "host_scope": "local_merge",
           "host_reviewer_model": "glm/glm-5.3-flash", "host_review_expires_at": "",
           "host_approval_created_at": "", "host_approval_expires_at": "",
           "host_plan_id": "", "host_plan_mode": ""},
)
disk = next(r for r in json.loads((Path(audit) / "escalation_requests.json").read_text(encoding="utf-8"))
            if r["id"] == rec["id"])
print(json.dumps({"id": rec["id"], "source_sha": witness_record_digest(disk)}))
'''


def _write_obligations(world: dict, *rows: dict) -> None:
    (world["audit"] / "review_obligations.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def _witness_world(tmp_path: Path) -> dict:
    """真实仓库 + 真实 Lane 账本 + 另一真实进程写入的外进程来源卡 + 持久 PASS 义务行。"""
    from llm_loop.introspection.lane import LaneStore
    from llm_loop.tools.escalation import EscalationStore

    uid = os.geteuid()
    if uid == 0:
        pytest.skip("operator UID must be non-root")
    repo = (tmp_path / "repo").resolve()
    repo.mkdir()
    git = lambda *args: subprocess.check_output(  # noqa: E731
        ["git", "-C", str(repo), *args], text=True).strip()
    git("init", "-b", "main")
    git("config", "user.name", "Test")
    git("config", "user.email", "test@example.invalid")
    (repo / "a.py").write_text("VALUE = 1\n", encoding="utf-8")
    git("add", "a.py")
    git("commit", "-qm", "base")
    base = git("rev-parse", "HEAD")
    git("checkout", "-qb", _W_BRANCH)
    (repo / "a.py").write_text("VALUE = 2\n", encoding="utf-8")
    git("commit", "-qam", "candidate")
    head = git("rev-parse", "HEAD")
    audit = tmp_path / "data" / "audit"
    lanes = LaneStore(audit)
    lane = lanes.create(branch=_W_BRANCH, worktree=str(repo), base_main_sha=base,
                        goal_id=_W_GOAL, owner_session_id=_W_OWNER, paths=["a.py"])
    row = lanes.update(lane.lane_id, expected_version=1, status="active")
    lanes.update(lane.lane_id, expected_version=row["version"], status="verifying", head_sha=head)
    answer = json.dumps({"gate": "merge", "verdict": "PASS", "p0": 0, "p1": 0,
                         "lane_id": lane.lane_id, "base_sha": base, "head_sha": head})
    script = tmp_path / "originator.py"
    script.write_text(_W_ORIGINATOR, encoding="utf-8")
    source_root = Path(__file__).resolve().parents[2] / "src"
    done = subprocess.run(
        [sys.executable, str(script), str(audit), lane.lane_id, base, head, _W_CHILD,
         hashlib.sha256(answer.encode()).hexdigest(), _W_OWNER, _W_GOAL],
        env={**os.environ, "PYTHONPATH": str(source_root), "PYTHONDONTWRITEBYTECODE": "1"},
        capture_output=True, text=True, timeout=120, check=True)
    diff = subprocess.check_output(
        ["git", "-C", str(repo), "diff", "--no-ext-diff", "--no-color", base, head]).decode().strip()
    world = {"uid": uid, "repo": repo, "audit": audit, "base": base, "head": head,
             "lane_id": lane.lane_id, "source": json.loads(done.stdout.strip().splitlines()[-1]),
             "answer": answer}
    world["obligation"] = {
        "child_id": _W_CHILD, "lane_id": lane.lane_id, "base": base, "head": head,
        "branch": _W_BRANCH, "worktree": str(repo), "parent": _W_OWNER, "model": _W_MODEL,
        "diff_sha256": hashlib.sha256(diff.encode()).hexdigest(), "expires_at": "",
        "reused_from": "", "state": "pass", "receipt_ref": "", "detail": "",
        "recorded_at": "2026-12-07T15:22:30+08:00"}
    _write_obligations(world, world["obligation"])
    request = EscalationStore(audit / "escalation_requests.json").witness_resume_request(
        world["source"]["id"])
    world["request"] = request
    world["request_bytes"] = json.dumps(request, ensure_ascii=False, sort_keys=True, indent=1).encode("utf-8")
    # 见证用户：私钥目录（0700）、对外收据目录（0750）、信任根公钥、运营者核对过的审查回执（0600）。
    home, private = tmp_path / "issuer", tmp_path / "issuer" / "private"
    private.mkdir(parents=True, mode=0o700)
    (home / "receipts").mkdir(mode=0o750)
    keygen(private, expected_uid=uid)
    (home / "trust").mkdir()
    (home / "trust" / "host-ed25519.pub.pem").write_bytes((private / "host-ed25519.pub.pem").read_bytes())
    review = private / "witness-review.json"
    review.write_text(json.dumps({"child_id": _W_CHILD, "final_answer": answer}))
    review.chmod(0o600)
    world.update(home=home, private=private, receipts=home / "receipts", review_path=review)
    return world


@pytest.fixture
def web_owned(monkeypatch):
    """Production reads Web-owned ledgers; emulate that owner check only here."""
    import premerge_host_snapshot_issuer as issuer

    original, uid = issuer.public_bytes, os.geteuid()
    monkeypatch.setattr(issuer, "public_bytes", lambda path, owner, **kw: original(path, uid, **kw))


def _issue(world: dict, **changes) -> dict:
    import premerge_host_snapshot_issuer as issuer

    args = dict(request_bytes=world["request_bytes"],
                request_sha256=hashlib.sha256(world["request_bytes"]).hexdigest(),
                review_path=world["review_path"], audit_dir=world["audit"], private_dir=world["private"],
                output_dir=world["receipts"], repo_root=str(world["repo"]), expected_uid=world["uid"],
                web_uid=world["uid"] + 1, web_group_gid=world["receipts"].stat().st_gid,
                confirm=lambda sha, facts: None)
    args.update(changes)
    return issuer.issue_verify_receipt_resume(**args)


def test_witness_issuer_signs_short_lived_envelope_accepted_by_web_host(
    tmp_path, crypto_for_unit_tests, web_owned, monkeypatch,
):
    import premerge_host_snapshot_issuer as issuer

    from llm_loop.tools import escalation as module
    from llm_loop.tools.escalation import WITNESS_KIND, EscalationStore

    world = _witness_world(tmp_path)
    seen = []
    result = _issue(world, confirm=lambda sha, facts: seen.append((sha, facts)) or None)
    assert result["decision"] == "SIGNED_VERIFY_RECEIPT_WITNESS"
    assert not result["approval_authorized"] and not result["execution_authorized"]
    assert not result["r9_skip_authorized"]
    sha, facts = seen[0]  # 人工确认界面上展示的正是将签发的精确绑定
    assert sha == hashlib.sha256(world["request_bytes"]).hexdigest()
    assert facts["head_sha"] == world["head"] and facts["child_id"] == _W_CHILD
    assert facts["obligations"] == {_W_CHILD: "pass"}
    path = Path(result["receipt_path"])
    assert path.name == world["request"]["envelope_name"]
    assert path.stat().st_mode & 0o777 == 0o640
    payload = json.loads(path.read_text(encoding="utf-8"))["payload"]
    assert set(payload) == {"type", "repo", "target_process_nonce", "checked_at", "expires_at",
                            *issuer._WITNESS_BINDINGS}
    assert payload["type"] == "lfl-verify-receipt-resume-v1" and payload["repo"] == "deyi2026/llm-first-loop"
    assert 0 < payload["expires_at"] - payload["checked_at"] <= 900
    assert "verify_receipt_witness_publish_intent" in (world["private"] / "issuer-audit.jsonl").read_text()
    assert not (world["private"] / "host-ed25519.pem").stat().st_mode & 0o077  # 私钥仍仅见证用户可读
    # 同名信封不可覆盖（每份信封至多一次见证）：同一请求再签失败，收据目录没有第二份。
    with pytest.raises(FileExistsError):
        _issue(world)
    assert [p.name for p in world["receipts"].iterdir()] == [path.name]
    # 互操作：真实 Web 宿主（本进程；来源卡来自另一真实进程）接受该信封，且只发起一张待审卡。
    monkeypatch.setattr(module, "WITNESS_TRUST_ROOT", world["home"])
    monkeypatch.setattr(module, "WITNESS_RECEIPTS_UID", world["uid"])
    monkeypatch.setattr(module, "WITNESS_TRUST_UID", world["uid"])
    store = EscalationStore(world["audit"] / "escalation_requests.json")
    summary = store.scan_witness_requests()
    assert len(summary["originated"]) == 1 and summary["held"] == [] and summary["published"] == []
    card = store.get(summary["originated"][0])
    assert card["request_kind"] == WITNESS_KIND and card["status"] == "pending" and card["token"] == ""
    assert store.get(world["source"]["id"])["_sig_unverified"] is True  # 旧卡原样被拒
    assert not (world["audit"] / "verify_receipts.jsonl").exists()  # 签发端与发起端都不产生凭证


@pytest.mark.parametrize("umask_bits", [0o077, 0o022])
def test_witness_envelope_final_mode_is_exact_0640_under_umask(
    tmp_path, crypto_for_unit_tests, web_owned, umask_bits,
):
    """回归（lane-1615da59，gw2 三连红根因）：os.open 的 mode 受进程 umask 掩蔽，
    xdist gw 隔离 HOME（umask 077）曾把 0o640 envelope 实际建成 0o600，serial 环境
    （umask 022）却通过——环境敏感 flaky。签发侧必须 fchmod 固定最终权限：
    0o077/0o022 两种 umask 下 envelope 都精确 0o640；私钥/审计 0o600 路径与 umask
    无交集，不放宽任何私钥权限。"""
    import os as _os

    old = _os.umask(umask_bits)
    try:
        world = _witness_world(tmp_path)
        result = _issue(world)
    finally:
        _os.umask(old)
    assert result["decision"] == "SIGNED_VERIFY_RECEIPT_WITNESS"
    path = Path(result["receipt_path"])
    actual = path.stat().st_mode & 0o777
    assert actual == 0o640, f"envelope mode drifted under umask {oct(umask_bits)}: {oct(actual)}"


def test_witness_issuer_holds_on_every_untrusted_input(tmp_path, crypto_for_unit_tests, web_owned):
    from llm_loop.introspection.lane import LaneStore

    world = _witness_world(tmp_path)

    def hold(reason: str, **changes) -> None:
        with pytest.raises(IssuerHoldError, match=reason):
            _issue(world, **changes)
        assert list(world["receipts"].iterdir()) == []  # 失败一律 HOLD 且零签名

    def git(*args: str) -> None:
        subprocess.run(["git", "-C", str(world["repo"]), *args], check=True, capture_output=True)

    def rewritten(**changes) -> dict:
        raw = json.dumps({**world["request"], **changes}).encode()
        return {"request_bytes": raw, "request_sha256": hashlib.sha256(raw).hexdigest()}

    hold("request_digest_mismatch", request_sha256="f" * 64)
    hold("issuer_uid_invalid", web_uid=world["uid"])  # 不得以 Web 用户身份签发
    hold("issuer_uid_invalid", expected_uid=world["uid"] + 1)
    hold("witness_ttl_invalid", ttl_seconds=901)
    hold("witness_ttl_invalid", ttl_seconds=59)
    hold("witness_lane_untrusted", **rewritten(head_sha="0" * 40))  # 改绑别的候选
    hold("witness_lane_untrusted", **rewritten(owner_session_id="session-non-owner"))  # 非 owner 冒用
    for bad in ({"scope": "merge"}, {"extra": "x"}, {"target_process_nonce": "0" * 32}, {"note": 1}):
        hold("witness_request_invalid", **rewritten(**bad))
    # 原审查结论按 merge review 同一逐字判据：REVISE/带 findings/身份回显不符/散文/重复键一律 HOLD；
    # 字节与来源卡摘要不符（身份一致但格式不同）同样 HOLD。
    review, base_answer = world["review_path"], json.loads(world["answer"])
    for answer, reason in (
        (json.dumps({**base_answer, "verdict": "REVISE", "p1": 1}), "review_identity_or_verdict_invalid"),
        (json.dumps({**base_answer, "p1": 1}), "review_p0_p1_blocked"),
        (json.dumps({**base_answer, "findings": [{"severity": "P1"}]}), "review_pass_with_findings"),
        (json.dumps({**base_answer, "head_sha": "0" * 40}), "review_identity_or_verdict_invalid"),
        (json.dumps(base_answer, indent=1), "witness_review_digest_mismatch"),
        ("PASS", "review_not_structured"),
        (world["answer"][:-1] + ', "verdict": "PASS"}', "review_duplicate_json_key"),
    ):
        review.write_text(json.dumps({"child_id": _W_CHILD, "final_answer": answer}))
        review.chmod(0o600)
        hold(reason)
    review.write_text(json.dumps({"child_id": "subagent_other", "final_answer": world["answer"]}))
    review.chmod(0o600)
    hold("witness_review_receipt_invalid")
    review.write_text(json.dumps({"child_id": _W_CHILD, "final_answer": world["answer"]}))
    review.chmod(0o600)
    # 审查义务：本人义务行缺失/未结清，或同精确候选存在旧 BLOCK → HOLD（后续 PASS 不覆盖旧义务）。
    earlier = {**world["obligation"], "child_id": "subagent_earlier"}
    _write_obligations(world)
    hold("witness_review_obligation_missing")
    _write_obligations(world, {**world["obligation"], "state": "in_flight"})
    hold("witness_review_obligation_missing")
    for state in ("revise_or_fail", "in_flight", "unknown_after_restart", "unavailable"):
        _write_obligations(world, world["obligation"], {**earlier, "state": state})
        hold("witness_review_obligation_blocked")
    _write_obligations(world, world["obligation"])
    # 实时候选漂移：工作树脏 / main 已前进 / Lane 离开 verifying。
    (world["repo"] / "a.py").write_text("VALUE = 3\n", encoding="utf-8")
    hold("witness_candidate_drift")
    git("checkout", "--", "a.py")
    git("checkout", "-q", "main")
    (world["repo"] / "a.py").write_text("VALUE = 9\n", encoding="utf-8")
    git("commit", "-qam", "main advanced")
    git("checkout", "-q", _W_BRANCH)
    hold("witness_candidate_drift")
    git("branch", "-f", "main", world["base"])
    lanes = LaneStore(world["audit"])
    version = int(lanes.get(world["lane_id"])["version"])
    row = lanes.update(world["lane_id"], expected_version=version, status="active")
    hold("witness_lane_untrusted")
    lanes.update(world["lane_id"], expected_version=row["version"], status="verifying")
    # 候选必须属于同一仓库：--repo-root 不是仓库 → HOLD；指向另一个仓库 → HOLD。
    hold("witness_git_unavailable", repo_root=str(tmp_path / "missing-root"))
    subprocess.run(["git", "init", "-q", str(tmp_path / "other-repo")], check=True)
    hold("witness_candidate_foreign_repo", repo_root=str((tmp_path / "other-repo").resolve()))
    # 人工确认：不匹配 → HOLD；确认之后、签发之前账本变化 → HOLD（签发前重读）。
    def refuse(sha, facts):
        raise IssuerHoldError("operator_confirmation_mismatch")

    def mutate_after_confirm(sha, facts):
        _write_obligations(world, world["obligation"],
                           {**world["obligation"], "child_id": "subagent_later_pass"})

    hold("operator_confirmation_mismatch", confirm=refuse)
    hold("witness_state_changed", confirm=mutate_after_confirm)
    _write_obligations(world, world["obligation"])
    # 审查回执必须位于见证用户私有目录内（运营者亲自核对过的文件）。
    outside = tmp_path / "outside-review.json"
    outside.write_text(json.dumps({"child_id": _W_CHILD, "final_answer": world["answer"]}))
    outside.chmod(0o600)
    hold("receipt_outside_operator_dir", review_path=outside)
    assert not (world["private"] / "issuer-audit.jsonl").exists()  # HOLD 全程零签名意图
    assert _issue(world)["decision"] == "SIGNED_VERIFY_RECEIPT_WITNESS"  # 全部恢复后可签


def test_operator_confirm_reads_matching_approval_from_controlling_tty(
    tmp_path, crypto_for_unit_tests, web_owned, monkeypatch,
):
    import builtins

    import premerge_host_snapshot_issuer as issuer

    class _Tty:
        def __init__(self, reply: str) -> None:
            self.reply, self.written = reply, []

        def write(self, text: str) -> None:
            self.written.append(text)

        def flush(self) -> None:
            return None

        def readline(self) -> str:
            return self.reply

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    world = _witness_world(tmp_path)
    digest = hashlib.sha256(world["request_bytes"]).hexdigest()
    shown: list[_Tty] = []

    replies = iter(("APPROVE 000000000000", f"APPROVE {digest[:12]}"))

    def fake_open(path, mode="r", *, encoding):
        assert path == "/dev/tty" and encoding == "utf-8"
        if mode == "r":
            return _Tty(next(replies))
        assert mode == "w"  # CPython buffered r+ requires a seekable stream.
        shown.append(_Tty(""))
        return shown[-1]

    def no_tty(path, *args, **kwargs):
        raise OSError("no controlling terminal")

    monkeypatch.setattr(builtins, "open", fake_open)
    with pytest.raises(IssuerHoldError, match="operator_confirmation_mismatch"):
        issuer.operator_confirm(digest, {"head_sha": world["head"], "child_id": _W_CHILD})
    prompt = "".join(shown[-1].written)
    assert world["head"] in prompt and _W_CHILD in prompt and f"APPROVE {digest[:12]}" in prompt
    issuer.operator_confirm(digest, {"head_sha": world["head"]})
    monkeypatch.setattr(builtins, "open", no_tty)
    with pytest.raises(IssuerHoldError, match="operator_confirmation_unavailable"):
        issuer.operator_confirm(digest, {})
    assert list(world["receipts"].iterdir()) == []


def test_witness_issuer_cli_reads_request_from_stdin_and_holds_closed(
    tmp_path, crypto_for_unit_tests, web_owned, monkeypatch, capsys,
):
    import premerge_host_snapshot_issuer as issuer

    world = _witness_world(tmp_path)
    original = issuer.issue_verify_receipt_resume
    monkeypatch.setattr(issuer, "_BASE", world["home"])
    monkeypatch.setattr(issuer, "operator_confirm", lambda sha, facts: None)
    # main() 的生产缺省 UID 是固定常量（见证用户 462 / Web 用户 501）；测试进程以当前用户充当见证用户。
    monkeypatch.setattr(issuer, "issue_verify_receipt_resume", lambda **kw: original(**{
        **kw, "expected_uid": world["uid"], "web_uid": world["uid"] + 1,
        "web_group_gid": world["receipts"].stat().st_gid}))
    digest = hashlib.sha256(world["request_bytes"]).hexdigest()
    argv = ["--mode", "issue-verify-receipt-resume", "--request-sha256", digest,
            "--review-receipt", str(world["review_path"]), "--audit-dir", str(world["audit"]),
            "--repo-root", str(world["repo"])]

    def run(payload: bytes) -> int:
        monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=io.BytesIO(payload)))
        return issuer.main(argv)

    assert run(b"{}") == 3  # 请求与 --request-sha256 不符 → HOLD
    held = json.loads(capsys.readouterr().err)
    assert held["decision"] == "HOLD" and held["signed"] is False and held["private_key_exposed"] is False
    assert run(world["request_bytes"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["decision"] == "SIGNED_VERIFY_RECEIPT_WITNESS" and out["approval_authorized"] is False
    assert run(world["request_bytes"]) == 3  # 同名信封已存在：不覆盖
    assert len(list(world["receipts"].iterdir())) == 1


# ── 扩展见证（P0-1 第二步 / Host 见证扩展）：command / host_grant 来源卡 ────────────

_ESC_ORIGINATOR = '''
import hashlib, json, sys
from pathlib import Path
from llm_loop.core.run_context import current_session_id, current_workspace_root
from llm_loop.tools.escalation import EscalationStore, witness_record_digest

audit, owner, goal, generation, workspace, kind, command = sys.argv[1:8]
store = EscalationStore(
    Path(audit) / "escalation_requests.json",
    goal_identity_getter=lambda sid: (goal, generation) if sid == owner else None,
)
sid_token = current_session_id.set(owner)
ws_token = current_workspace_root.set(workspace)
try:
    if kind == "command":
        rec = store.create(
            tool_name="execute_command", command=command,
            justification="共享文件需要人工批准后执行；无更安全等价做法。",
            session_id=owner, kind="command", requested_by="ai", origin_goal_id=goal,
        )
    else:
        display = (
            f"[host-grant:read] {workspace}/secret.txt\\nfile_sha256=" + "a" * 64
            + f"\\ncwd={workspace}\\ncommand={command}"
        )
        rec = store.create(
            tool_name="execute_command", command=display,
            justification="沙盒外读取单个原文文件以核对任务。",
            session_id=owner, kind="host_grant", requested_by="ai", origin_goal_id=goal,
            extra={
                "host_operation": "read",
                "host_canonical_path": workspace + "/secret.txt",
                "host_file_sha256": "a" * 64,
                "host_command_sha256": hashlib.sha256(command.encode("utf-8")).hexdigest(),
                "host_cwd": workspace, "host_session_id": owner,
                "host_ttl_s": 600, "host_command_text": command,
            },
        )
finally:
    current_workspace_root.reset(ws_token)
    current_session_id.reset(sid_token)
disk = next(r for r in json.loads((Path(audit) / "escalation_requests.json").read_text(encoding="utf-8"))
            if r["id"] == rec["id"])
print(json.dumps({"id": rec["id"], "source_sha": witness_record_digest(disk)}))
'''


def _escalation_witness_world(tmp_path: Path, *, kind: str = "command") -> dict:
    """另一真实进程写入的外进程来源卡 + 该来源卡的未签名待见证请求 + 见证用户目录。"""
    from llm_loop.tools.escalation import EscalationStore

    uid = os.geteuid()
    if uid == 0:
        pytest.skip("operator UID must be non-root")
    workspace = (tmp_path / "workspace").resolve()
    workspace.mkdir()
    (workspace / "secret.txt").write_text("secret\n", encoding="utf-8")
    audit = tmp_path / "data" / "audit"
    script = tmp_path / "esc_originator.py"
    script.write_text(_ESC_ORIGINATOR, encoding="utf-8")
    source_root = Path(__file__).resolve().parents[2] / "src"
    done = subprocess.run(
        [sys.executable, str(script), str(audit), "session-owner-0001", "GOAL-issuer-test",
         "gen-issuer-1", str(workspace), kind, "rm -rf /tmp/example --no-preserve-root"],
        env={**os.environ, "PYTHONPATH": str(source_root), "PYTHONDONTWRITEBYTECODE": "1"},
        capture_output=True, text=True, timeout=120, check=True)
    source = json.loads(done.stdout.strip().splitlines()[-1])
    request = EscalationStore(audit / "escalation_requests.json").escalation_witness_request(
        source["id"])
    request_bytes = json.dumps(request, ensure_ascii=False, sort_keys=True, indent=1).encode("utf-8")
    home, private = tmp_path / "issuer_esc", tmp_path / "issuer_esc" / "private"
    private.mkdir(parents=True, mode=0o700)
    (home / "receipts").mkdir(mode=0o750)
    keygen(private, expected_uid=uid)
    (home / "trust").mkdir()
    (home / "trust" / "host-ed25519.pub.pem").write_bytes(
        (private / "host-ed25519.pub.pem").read_bytes())
    return {"uid": uid, "workspace": workspace, "audit": audit, "source": source,
            "request": request, "request_bytes": request_bytes, "home": home,
            "private": private, "receipts": home / "receipts", "kind": kind}


def _issue_esc(world: dict, **changes) -> dict:
    import premerge_host_snapshot_issuer as issuer

    args = dict(request_bytes=world["request_bytes"],
                request_sha256=hashlib.sha256(world["request_bytes"]).hexdigest(),
                audit_dir=world["audit"], private_dir=world["private"],
                output_dir=world["receipts"], expected_uid=world["uid"],
                web_uid=world["uid"] + 1, web_group_gid=world["receipts"].stat().st_gid,
                confirm=lambda sha, facts: None)
    args.update(changes)
    return issuer.issue_escalation_witness(**args)


def test_escalation_witness_issuer_signs_and_web_adopts_command_card(
    tmp_path, crypto_for_unit_tests, web_owned, monkeypatch,
):
    import premerge_host_snapshot_issuer as issuer

    from llm_loop.tools import escalation as module
    from llm_loop.tools.escalation import EscalationStore

    world = _escalation_witness_world(tmp_path)
    seen = []
    result = _issue_esc(world, confirm=lambda sha, facts: seen.append((sha, facts)) or None)
    assert result["decision"] == "SIGNED_ESCALATION_WITNESS"
    assert not result["approval_authorized"] and not result["execution_authorized"]
    assert not result["r9_skip_authorized"]
    sha, facts = seen[0]
    assert sha == hashlib.sha256(world["request_bytes"]).hexdigest()
    assert facts["source_kind"] == "command" and facts["command_preview"].startswith("rm -rf")
    path = Path(result["receipt_path"])
    assert path.name == world["request"]["envelope_name"]
    assert path.stat().st_mode & 0o777 == 0o640
    payload = json.loads(path.read_text(encoding="utf-8"))["payload"]
    assert set(payload) == {"type", "repo", "scope", "target_process_nonce", "checked_at",
                            "expires_at", *issuer._ESCALATION_WITNESS_BINDINGS}
    assert payload["type"] == "lfl-escalation-witness-v1" and payload["repo"] == "deyi2026/llm-first-loop"
    assert payload["scope"] == "pending_escalation"
    assert 0 < payload["expires_at"] - payload["checked_at"] <= 900
    assert "escalation_witness_publish_intent" in (
        world["private"] / "issuer-audit.jsonl").read_text()
    assert not (world["private"] / "host-ed25519.pem").stat().st_mode & 0o077
    with pytest.raises(FileExistsError):
        _issue_esc(world)
    assert [p.name for p in world["receipts"].iterdir()] == [path.name]
    # 互操作：真实 Web 宿主（本进程）接受该信封，只发起一张同 kind 待审卡
    monkeypatch.setattr(module, "WITNESS_TRUST_ROOT", world["home"])
    monkeypatch.setattr(module, "WITNESS_RECEIPTS_UID", world["uid"])
    monkeypatch.setattr(module, "WITNESS_TRUST_UID", world["uid"])
    store = EscalationStore(world["audit"] / "escalation_requests.json")
    summary = store.scan_escalation_witness_requests()
    assert len(summary["originated"]) == 1 and summary["held"] == [] and summary["published"] == []
    card = store.get(summary["originated"][0])
    assert card["request_kind"] == "command" and card["status"] == "pending"
    assert card["requested_by"] == "web_host_witness" and card["token"] == ""
    assert store.pending_count() == 1 and [r["id"] for r in store.list(status="pending")] == [card["id"]]
    assert store.get(world["source"]["id"])["_sig_unverified"] is True


def test_escalation_witness_issuer_accepts_host_grant(
    tmp_path, crypto_for_unit_tests, web_owned, monkeypatch,
):
    from llm_loop.tools import escalation as module
    from llm_loop.tools.escalation import EscalationStore

    world = _escalation_witness_world(tmp_path, kind="host_grant")
    result = _issue_esc(world)
    assert result["decision"] == "SIGNED_ESCALATION_WITNESS"
    monkeypatch.setattr(module, "WITNESS_TRUST_ROOT", world["home"])
    monkeypatch.setattr(module, "WITNESS_RECEIPTS_UID", world["uid"])
    monkeypatch.setattr(module, "WITNESS_TRUST_UID", world["uid"])
    store = EscalationStore(world["audit"] / "escalation_requests.json")
    summary = store.scan_escalation_witness_requests()
    assert len(summary["originated"]) == 1 and summary["held"] == []
    card = store.get(summary["originated"][0])
    assert card["request_kind"] == "host_grant" and card["status"] == "pending"
    assert card["host_request"]["host_operation"] == "read"


def test_escalation_witness_issuer_holds_on_untrusted_input(
    tmp_path, crypto_for_unit_tests, web_owned,
):
    world = _escalation_witness_world(tmp_path)

    def hold(reason: str, **changes) -> None:
        with pytest.raises(IssuerHoldError, match=reason):
            _issue_esc(world, **changes)
        assert list(world["receipts"].iterdir()) == []  # 失败一律 HOLD 且零签名

    def rewritten(**changes) -> dict:
        raw = json.dumps({**world["request"], **changes}).encode()
        return {"request_bytes": raw, "request_sha256": hashlib.sha256(raw).hexdigest()}

    hold("request_digest_mismatch", request_sha256="f" * 64)
    hold("issuer_uid_invalid", web_uid=world["uid"])
    hold("issuer_uid_invalid", expected_uid=world["uid"] + 1)
    hold("witness_ttl_invalid", ttl_seconds=901)
    hold("witness_ttl_invalid", ttl_seconds=59)
    hold("escalation_source_untrusted", **rewritten(command_sha256="0" * 64))
    hold("escalation_source_untrusted", **rewritten(command_len=1))
    hold("escalation_source_untrusted", **rewritten(session_id="session-other"))
    hold("escalation_source_untrusted", **rewritten(origin_goal_id="GOAL-other"))
    hold("escalation_source_untrusted", **rewritten(request_kind="host_grant"))
    hold("escalation_source_untrusted", **rewritten(host_request_sha256="a" * 64))
    for bad in ({"scope": "local_merge"}, {"extra": "x"}, {"target_process_nonce": "0" * 32},
                {"note": 1}, {"command_len": True}):
        hold("escalation_witness_request_invalid", **rewritten(**bad))

    def mutate_after_confirm(sha, facts):
        path = world["audit"] / "escalation_requests.json"
        rows = json.loads(path.read_text(encoding="utf-8"))
        for row in rows:
            if row.get("id") == world["source"]["id"]:
                row["justification"] += " changed"
        path.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")

    hold("escalation_source_untrusted", confirm=mutate_after_confirm)
    assert not (world["private"] / "issuer-audit.jsonl").exists()  # HOLD 全程零签名意图


def test_escalation_witness_cli_reads_stdin_and_holds_closed(
    tmp_path, crypto_for_unit_tests, web_owned, monkeypatch, capsys,
):
    import premerge_host_snapshot_issuer as issuer

    world = _escalation_witness_world(tmp_path)
    original = issuer.issue_escalation_witness
    monkeypatch.setattr(issuer, "_BASE", world["home"])
    monkeypatch.setattr(issuer, "operator_confirm", lambda sha, facts: None)
    monkeypatch.setattr(issuer, "issue_escalation_witness", lambda **kw: original(**{
        **kw, "expected_uid": world["uid"], "web_uid": world["uid"] + 1,
        "web_group_gid": world["receipts"].stat().st_gid}))
    digest = hashlib.sha256(world["request_bytes"]).hexdigest()
    argv = ["--mode", "issue-escalation-witness", "--request-sha256", digest,
            "--audit-dir", str(world["audit"])]

    def run(payload: bytes) -> int:
        monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=io.BytesIO(payload)))
        return issuer.main(argv)

    assert run(b"{}") == 3
    held = json.loads(capsys.readouterr().err)
    assert held["decision"] == "HOLD" and held["signed"] is False
    assert run(world["request_bytes"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["decision"] == "SIGNED_ESCALATION_WITNESS" and out["approval_authorized"] is False
    assert run(world["request_bytes"]) == 3  # 同名信封已存在：不覆盖
    assert len(list(world["receipts"].iterdir())) == 1
