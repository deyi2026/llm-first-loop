from __future__ import annotations

import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from llm_loop.memory.retriever import SemanticRetriever


class API:
    provider = "api"
    vector_version = "api-v1:startup"
    _BATCH_CHUNK = 16

    def __init__(self, failures=0):
        self.failures = failures
        self.sizes = []
        self.entered = threading.Event()
        self.release = threading.Event()

    def embed(self, text: str) -> list[float] | None:
        raise AssertionError("startup must never fall back to serial requests")

    def embed_batch(self, texts: list[str]) -> list[list[float] | None]:
        self.sizes.append(len(texts))
        self.entered.set()
        assert self.release.wait(3)
        if len(self.sizes) <= self.failures:
            return [None] * len(texts)
        return [[1.0, 0.0] for _ in texts]


def memory(n):
    rows = [SimpleNamespace(id=str(i), content=f"memory {i}", keywords=[]) for i in range(n)]
    return SimpleNamespace(all=lambda: rows)


def finish(worker):
    assert worker is not None
    worker.join(5)
    assert not worker.is_alive()


def test_background_shared_startup_does_not_duplicate_vectors(tmp_path):
    api = API()
    store = memory(33)
    readers = [SemanticRetriever(api, memory_dir=tmp_path) for _ in range(4)]
    workers = [r.schedule_startup_warmup(memory=store) for r in readers]
    assert api.entered.wait(1)
    assert all(worker is not None and worker.is_alive() for worker in workers)
    api.release.set()
    for worker in workers:
        finish(worker)
    assert api.sizes == [16, 16, 1]
    assert all(len(r._mem_emb_cache) == 33 for r in readers)


def test_no_107_timeout_chain_then_recovery(tmp_path, monkeypatch):
    api = API(failures=1)
    api.release.set()
    r = SemanticRetriever(api, memory_dir=tmp_path)
    monkeypatch.setattr(r, "_STARTUP_BACKOFF", (0.001,))
    finish(r.schedule_startup_warmup(memory=memory(1709)))
    assert api.sizes == [16] + [16] * 106 + [13]
    assert len(r._mem_emb_cache) == 1709


def test_persistent_outage_is_bounded_and_visible(tmp_path, caplog, monkeypatch):
    api = API(failures=500)
    api.release.set()
    r = SemanticRetriever(api, memory_dir=tmp_path)
    monkeypatch.setattr(r, "_STARTUP_BACKOFF", (0.001, 0.001))
    finish(r.schedule_startup_warmup(memory=memory(1709)))
    assert api.sizes == [16] * 3
    assert not r._mem_emb_cache
    assert "deferred to incremental retrieval" in caplog.text
    assert r.schedule_startup_warmup() is None


@pytest.mark.parametrize(
    ("stop", "web", "wecom", "rc"),
    [(0, 0, 0, 0), (0, 3, 0, 3), (0, 3, 1, 1), (0, 0, 127, 1), (1, 0, 0, 1)],
)
def test_parallel_all_waits_and_aggregates(tmp_path, stop, web, wecom, rc):
    script = (Path(__file__).parents[2] / "scripts/restart_mirror.sh").read_text()
    body = script[script.index("            _rc=0; _web_stopped="):].split('exit "$_rc" ;;')[0]
    # Rendezvous proves concurrency without measuring host scheduling speed.
    stub = """
set -eu
RESTART_PORT=8903
_stop_web() { : ; }
_feishu_stop() { return "STOP_CODE"; }
_learning_stop() { : ; }
_wecom_stop() { : ; }
_log() { : ; }
_write_receipt() { echo "$3" > receipt; }
meet() {
    touch "$1"
    for i in {1..200}; do
        if [[ -f web && -f wecom && -f learning && ( -f feishu || STOP_CODE == 1 ) ]]; then
            touch "$1.done"
            return "$2"
        fi
        sleep .01
    done
    return 1
}
_start_web() { meet web WEB_CODE; }
_start_learning() { meet learning 0; }
_start_feishu() { meet feishu 0; }
_start_wecom() { meet wecom WECOM_CODE; }
"""
    stub = stub.replace("STOP_CODE", str(stop))
    stub = stub.replace("WEB_CODE", str(web)).replace("WECOM_CODE", str(wecom))
    proc = subprocess.run(
        ["bash", "-c", stub + body + 'exit "$_rc"'], cwd=tmp_path, timeout=15, check=False
    )
    assert proc.returncode == rc
    receipt = (tmp_path / "receipt").read_text()
    assert f"feishu_rc={stop}" in receipt
    assert f"web_rc={web}" in receipt
    assert f"wecom_rc={int(bool(wecom))}" in receipt
    assert (tmp_path / "feishu").exists() == (not stop)
    assert len(list(tmp_path.glob("*.done"))) == 4 - stop
