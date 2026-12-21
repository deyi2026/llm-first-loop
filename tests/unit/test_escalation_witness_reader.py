"""Single-row witness handoff. All data and keys are temporary test fixtures."""
from __future__ import annotations

import hashlib
import json
import os
import socket
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import Queue

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import premerge_host_snapshot_issuer as issuer


def _world(tmp_path):
    command = "echo witness-test"
    row = dict(id="ESC-test", command=command, command_len=len(command),
               tool_name="execute_command", session_id="cli-session",
               command_sha256=hashlib.sha256(command.encode()).hexdigest(),
               status="pending", request_kind="command", token=None)
    ledger = tmp_path / "escalation_requests.json"
    ledger.write_text(json.dumps([{"id": "unrelated", "token": "PRIVATE"}, row]))
    ledger.chmod(0o600)
    digest = hashlib.sha256(json.dumps(row, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    nonce = "1" * 32
    req = {k: row.get(k, "") for k in issuer._ESCALATION_WITNESS_BINDINGS}
    req.update(source_record_sha256=digest, source_request_id=row["id"],
               type=issuer._ESCALATION_WITNESS_TYPE, scope=issuer._ESCALATION_WITNESS_SCOPE,
               repo=issuer._REPO, note="", target_process_nonce=nonce,
               envelope_name=f"escalation-witness-{digest[:16]}-{nonce}.json")
    issuer.check_escalation_witness_request(req)
    return req, ledger, row


@pytest.mark.parametrize("change", ["none", "denied", "token", "missing"])
def test_live_row_both_sides_of_confirmation(tmp_path, monkeypatch, change):
    req, ledger, row = _world(tmp_path)
    ready = Queue()
    uid = os.geteuid()
    with ThreadPoolExecutor(1) as pool:
        pending = pool.submit(issuer.serve_escalation_row, req, tmp_path, uid, uid, ready.put, 3)
        path = ready.get(timeout=2)
        assert Path(path).parent.stat().st_gid == Path(path).stat().st_gid == os.getegid()
        original = issuer.public_bytes

        def read(file, owner):
            if threading.current_thread() is threading.main_thread():
                raise PermissionError("private ledger")
            return original(file, owner)

        monkeypatch.setattr(issuer, "public_bytes", read)
        with pytest.raises(PermissionError):
            issuer.escalation_witness_state(req, tmp_path, owner=uid)
        first = issuer.read_escalation_row(req, tmp_path, path, uid, 1)
        assert first == row and "PRIVATE" not in str(first)
        if change == "none":
            assert issuer.read_escalation_row(req, tmp_path, path, uid, 2) == first
            pending.result(timeout=4)
        else:
            if change == "missing":
                ledger.unlink()
            else:
                row.update({"status": "denied"} if change == "denied" else {"token": "not-pending"})
                ledger.write_text(json.dumps([row]))
            with pytest.raises((issuer.IssuerHoldError, OSError)):
                issuer.read_escalation_row(req, tmp_path, path, uid, 2)
            with pytest.raises((issuer.IssuerHoldError, OSError)):
                pending.result(timeout=4)
        assert not Path(path).exists()
        assert not ledger.exists() or ledger.stat().st_mode & 0o777 == 0o600


def test_kernel_peer_and_wrong_account():
    left, right = socket.socketpair()
    with left, right:
        assert issuer.peer_uid(left) == os.geteuid()
        with pytest.raises(issuer.IssuerHoldError):
            issuer.check_reader_peer(right, os.geteuid() + 1)


@pytest.mark.parametrize("mismatch", ["phase", "request", "audit", "uid"])
def test_no_row_for_wrong_reader_binding(tmp_path, mismatch):
    req, _, _ = _world(tmp_path)
    uid = os.geteuid()
    ready = Queue()
    with ThreadPoolExecutor(1) as pool:
        pending = pool.submit(issuer.serve_escalation_row, req, tmp_path, uid,
                              uid + int(mismatch == "uid"), ready.put, 3)
        path = ready.get(timeout=2)
        with pytest.raises((issuer.IssuerHoldError, OSError)):
            issuer.read_escalation_row(
                {**req, "note": "changed"} if mismatch == "request" else req,
                tmp_path.parent if mismatch == "audit" else tmp_path,
                path, uid, 2 if mismatch == "phase" else 1)
        with pytest.raises(issuer.IssuerHoldError, match="reader_(peer|binding)_invalid"):
            pending.result(timeout=4)
        assert not Path(path).exists()


def test_witness_revalidates_received_row_without_direct_access(tmp_path, monkeypatch):
    request, _, row = _world(tmp_path)
    uid = os.geteuid()
    ready = Queue()
    with ThreadPoolExecutor(1) as pool:
        pending = pool.submit(issuer.serve_escalation_row, request, tmp_path, uid, uid, ready.put, 3)
        path = ready.get(timeout=2)
        for phase in (1, 2):
            state = issuer.escalation_witness_state(
                request, tmp_path, owner=uid, reader=path, phase=phase)
            assert state["command_sha256"] == request["command_sha256"]
        pending.result(timeout=4)
    monkeypatch.setattr(issuer, "read_escalation_row", lambda *_: {**row, "command": "changed"})
    with pytest.raises(issuer.IssuerHoldError, match="escalation_source_untrusted"):
        issuer.escalation_witness_state(request, tmp_path, owner=uid, reader=path)


def test_no_reader_path_fallback(tmp_path):
    req, _, _ = _world(tmp_path)
    with pytest.raises(issuer.IssuerHoldError, match="reader_path_invalid"):
        issuer.escalation_witness_state(req, tmp_path, owner=os.geteuid(), reader="/other")
