"""R5.3 未发布候选的 R9 证据只读发现（r9_commit.sh --receipt-status）。

R9 门禁绿但提交被拒（未发布）时，--receipt-status 过去恒得
no_matching_complete_evidence，Owner 无法定位证据。本组用例钉住：

* 未发布的真实绿门禁归档可按精确候选身份（base/tree）+ probe 提交对象 + 日志摘要发现，
  并明确标注"未发布"；
* 发现证据不授予任何资格（authority=local_observation_only，live_authorization=False），
  实际消费仍由既有签发/受管入口独立校验；
* 应拦输入（伪造 attempt-*、错 base/head、不可核验的 probe、门禁未完成或非零退出、
  目录名与 probe 身份不符）一律不得被发现；
* 已发布路径的既有判据与回执不变，且优先于未发布发现。

边界（如实声明）：本地观察无法区分"完全自洽的伪造归档"与真实归档，因此发现结果
永远不是授权；伪造归档只能靠身份绑定、probe 对象核验与日志摘要完整性识别。
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
LOG = b"ci_gate green\n"
NOT_DISCOVERED = {"not_found", "no_matching_complete_evidence"}


def _git(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "config", "user.email", "test@example.invalid")
    scripts = repo / "scripts"
    scripts.mkdir()
    for name in ("r9_commit.sh", "r9_probe_cleanup.sh"):
        shutil.copy2(ROOT / "scripts" / name, scripts / name)
    (repo / "seed").write_text("base\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "seed")
    return repo


def commit_for(repo: Path, tree: str, parent: str, message: str) -> str:
    return _git(repo, "commit-tree", tree, "-p", parent, "-m", message)


def candidate(repo: Path, content: str = "candidate\n", message: str = "fix(r9): candidate"):
    (repo / "seed").write_text(content, encoding="utf-8")
    _git(repo, "add", "seed")
    tree = _git(repo, "write-tree")
    base = _git(repo, "rev-parse", "HEAD")
    return base, tree, commit_for(repo, tree, base, message)


def archive(repo: Path, *, root_name: str, probe_sha: str, base: str, tree: str,
            log: bytes = LOG, log_sha256: str | None = None, candidate_sha: str | None = None,
            gate_finished: bool = True, gate_exit: int = 0, log_exit: int = 0,
            wrapper_exit: int = 0) -> Path:
    common = Path(_git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    attempt = common / "r9_receipts" / root_name / "attempt-r53probe"
    attempt.mkdir(parents=True)
    (attempt / "gate.log").write_bytes(log)
    record = {
        "schema": 1, "authority": "local_observation_only", "recorded_at": 0.0,
        "base_sha": base, "candidate_tree": tree, "probe_sha": probe_sha,
        "candidate_sha": candidate_sha, "gate_finished": gate_finished,
        "gate_exit_code": gate_exit, "log_exit_code": log_exit,
        "wrapper_exit_code": wrapper_exit, "log_path": str(attempt / "gate.log"),
        "archive_path": str(attempt / "gate.log"),
        "log_sha256": log_sha256 or hashlib.sha256(log).hexdigest(),
        "receipt_path": str(attempt / "receipt.json"),
    }
    (attempt / "receipt.json").write_text(json.dumps(record, sort_keys=True) + "\n", encoding="utf-8")
    return attempt


def receipt_status(repo: Path, sha: str) -> dict:
    done = subprocess.run(["bash", "scripts/r9_commit.sh", "--receipt-status", sha],
                          cwd=repo, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_unpublished_green_candidate_evidence_is_discoverable(repo):
    """R9 绿但未发布：能定位证据、标注未发布，且不授予任何资格。"""
    base, tree, cand = candidate(repo)
    probe = commit_for(repo, tree, base, "fix(r9): probe attempt")
    assert probe != cand
    attempt = archive(repo, root_name=probe, probe_sha=probe, base=base, tree=tree)

    status = receipt_status(repo, cand)

    assert status["status"] == "recorded_unpublished"
    assert status["published"] is False
    assert status["authority"] == "local_observation_only"
    assert status["live_authorization"] is False
    assert status["candidate_sha"] == cand
    assert status["candidate_tree"] == tree and status["base_sha"] == base
    assert status["probe_sha"] == probe
    assert status["log_sha256"] == hashlib.sha256(LOG).hexdigest()
    assert Path(status["receipt_path"]) == attempt / "receipt.json"


def test_published_receipt_keeps_precedence_and_criteria(repo):
    """已发布路径判据不变，且优先于未发布发现。"""
    base, tree, cand = candidate(repo)
    probe = commit_for(repo, tree, base, "fix(r9): probe attempt")
    archive(repo, root_name=probe, probe_sha=probe, base=base, tree=tree)
    published = archive(repo, root_name=cand, probe_sha=probe, base=base, tree=tree,
                        candidate_sha=cand)

    status = receipt_status(repo, cand)
    assert status["status"] == "recorded_complete"
    assert status["live_authorization"] is False
    assert status["log_sha256"] == hashlib.sha256(LOG).hexdigest()
    assert Path(status["receipt_path"]) == published / "receipt.json"

    # 已发布归档被篡改后不再算完整证据；同一 (base, tree) 的未发布绿门禁如实可见。
    (published / "gate.log").write_bytes(b"tampered log")
    fallback = receipt_status(repo, cand)
    assert fallback["status"] == "recorded_unpublished"
    assert fallback["published"] is False and fallback["live_authorization"] is False


def test_forged_attempt_directory_is_rejected(repo):
    """应拦：伪造 attempt-*（日志与摘要不一致）不得被发现。"""
    base, tree, cand = candidate(repo)
    archive(repo, root_name=cand, probe_sha=cand, base=base, tree=tree,
            log=b"forged green\n", log_sha256=hashlib.sha256(LOG).hexdigest())

    status = receipt_status(repo, cand)
    assert status["status"] == "no_matching_complete_evidence"
    assert status["live_authorization"] is False


def test_unverifiable_probe_object_is_rejected(repo):
    """应拦：自报 probe_sha 不是本仓库中该 base/tree 的真实提交对象。"""
    base, tree, cand = candidate(repo)
    forged_probe = "0" * 40
    archive(repo, root_name=forged_probe, probe_sha=forged_probe, base=base, tree=tree)

    assert receipt_status(repo, cand)["status"] in NOT_DISCOVERED


def test_wrong_base_archive_is_rejected(repo):
    """应拦：错 base 的归档目录。"""
    base, tree, cand = candidate(repo)
    (repo / "other").write_text("other\n", encoding="utf-8")
    _git(repo, "add", "other")
    _git(repo, "commit", "-qm", "other base")
    other_base = _git(repo, "rev-parse", "HEAD")
    probe = commit_for(repo, tree, other_base, "fix(r9): probe on wrong base")
    archive(repo, root_name=probe, probe_sha=probe, base=other_base, tree=tree)

    assert receipt_status(repo, cand)["status"] in NOT_DISCOVERED


def test_wrong_head_archive_is_rejected(repo):
    """应拦：错 head（tree）的归档目录。"""
    base, tree, cand = candidate(repo)
    (repo / "seed").write_text("different candidate\n", encoding="utf-8")
    _git(repo, "add", "seed")
    other_tree = _git(repo, "write-tree")
    probe = commit_for(repo, other_tree, base, "fix(r9): probe on wrong tree")
    archive(repo, root_name=probe, probe_sha=probe, base=base, tree=other_tree)

    assert receipt_status(repo, cand)["status"] in NOT_DISCOVERED


def test_directory_name_must_match_probe_identity(repo):
    """应拦：归档根目录名与回执 probe 身份不一致。"""
    base, tree, cand = candidate(repo)
    probe = commit_for(repo, tree, base, "fix(r9): probe attempt")
    archive(repo, root_name=cand, probe_sha=probe, base=base, tree=tree)

    assert receipt_status(repo, cand)["status"] in NOT_DISCOVERED


@pytest.mark.parametrize("changes", [
    {"gate_finished": False},
    {"gate_exit": 1},
    {"log_exit": 1},
    {"wrapper_exit": 1},
])
def test_incomplete_or_failed_gate_is_not_discovered(repo, changes):
    """应拦：门禁未完成或任一退出码非零的归档不是"R9 绿"证据。"""
    base, tree, cand = candidate(repo)
    probe = commit_for(repo, tree, base, "fix(r9): probe attempt")
    archive(repo, root_name=probe, probe_sha=probe, base=base, tree=tree, **changes)

    assert receipt_status(repo, cand)["status"] in NOT_DISCOVERED


def test_published_receipt_of_another_candidate_is_not_republished(repo):
    """应拦：其它候选的已发布归档不得被当作本候选的未发布证据。"""
    base, tree, cand = candidate(repo)
    other = commit_for(repo, tree, base, "fix(r9): another candidate")
    archive(repo, root_name=other, probe_sha=other, base=base, tree=tree, candidate_sha=other)

    assert receipt_status(repo, cand)["status"] in NOT_DISCOVERED
