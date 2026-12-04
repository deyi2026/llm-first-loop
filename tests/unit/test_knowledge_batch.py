from __future__ import annotations

import hashlib
import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from scripts.knowledge_batch import prepare, verify_staged
from scripts.knowledge_flush import FlushError, snapshot_new_cards


def git(root: Path, *args: str) -> bytes:
    return subprocess.check_output(["git", "-C", str(root), *args])


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.name", "fixture")
    git(root, "config", "user.email", "fixture@example.invalid")
    (root / ".gitignore").write_text("data/knowledge-batches/\n")
    (root / "scripts").mkdir()
    # The production scan is separately exercised on the actual 208 cards.
    (root / "scripts/git_security_scan.sh").write_text("#!/bin/bash\nexit 0\n")
    (root / "README.md").write_text("base\n")
    git(root, "add", "--", ".gitignore", "scripts/git_security_scan.sh", "README.md")
    git(root, "commit", "-qm", "fixture")
    return root


def card(root: Path, name: str) -> Path:
    path = root / "data/methods" / name / "METHOD.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# Method\n" + "fixture content\n" * 5)
    return path


def snapshot(root: Path) -> Path:
    return root / snapshot_new_cards(root)["snapshot"]


def test_prepare_and_verify_exact_staged_batch(tmp_path: Path) -> None:
    root = repo(tmp_path)
    original = card(root, "one")
    source = snapshot(root)
    before = git(root, "status", "--porcelain")
    out = prepare(root, source, sha(source / "manifest.json"), ref="HEAD")
    manifest = out / "delivery-manifest.json"
    receipt = json.loads(manifest.read_text())
    assert receipt["privacy_passed"] == 1
    assert not receipt["committed"]
    assert git(root, "status", "--porcelain") == before
    worktree = tmp_path / "lane"
    git(root, "worktree", "add", "-qb", "knowledge/fixture", str(worktree), "HEAD")
    git(worktree, "apply", "--index", str(out / "batch-01.patch"))
    result = verify_staged(worktree, manifest, sha(manifest), 1)
    assert result["verified"] == 1
    assert not result["lane_authorized"]
    target = worktree / original.relative_to(root)
    assert target.read_bytes() == original.read_bytes()
    target.write_text("unstaged modification")
    with pytest.raises(FlushError, match="worktree differs"):
        verify_staged(worktree, manifest, sha(manifest), 1)
    target.write_bytes(original.read_bytes())
    (worktree / "README.md").write_text("unrelated\n")
    git(worktree, "add", "--", "README.md")
    with pytest.raises(FlushError, match="additions only"):
        verify_staged(worktree, manifest, sha(manifest), 1)


def test_prepare_rejects_changed_snapshot(tmp_path: Path) -> None:
    root = repo(tmp_path)
    original = card(root, "one")
    source = snapshot(root)
    (source / original.relative_to(root)).write_text("tampered")
    with pytest.raises(FlushError, match="snapshot content mismatch"):
        prepare(root, source, sha(source / "manifest.json"), ref="HEAD")


def test_prepare_rejects_base_collision(tmp_path: Path) -> None:
    root = repo(tmp_path)
    original = card(root, "one")
    source = snapshot(root)
    git(root, "add", "--", str(original))
    git(root, "commit", "-qm", "already published")
    with pytest.raises(FlushError, match="already exists"):
        prepare(root, source, sha(source / "manifest.json"), ref="HEAD")


def test_prepare_rejects_privacy_scan_failure(tmp_path: Path) -> None:
    root = repo(tmp_path)
    (root / "scripts/git_security_scan.sh").write_text("#!/bin/bash\nexit 1\n")
    git(root, "add", "--", "scripts/git_security_scan.sh")
    git(root, "commit", "-qm", "reject fixture")
    card(root, "one")
    source = snapshot(root)
    with pytest.raises(FlushError, match="batch command failed"):
        prepare(root, source, sha(source / "manifest.json"), ref="HEAD")
    assert not list((root / "data/knowledge-batches").glob("prepared-*"))


@pytest.mark.parametrize("workers", [1, 4, 8])
def test_prepare_parallel_while_knowledge_grows(tmp_path: Path, workers: int) -> None:
    root = repo(tmp_path)
    card(root, "frozen")
    source = snapshot(root)
    digest = sha(source / "manifest.json")
    head = git(root, "rev-parse", "HEAD")

    def task(i: int) -> Path:
        card(root, f"new-{i}")
        return prepare(root, source, digest, ref="HEAD")

    with ThreadPoolExecutor(max_workers=workers) as pool:
        outputs = list(pool.map(task, range(workers)))
    assert len(set(outputs)) == workers
    for output in outputs:
        manifest = json.loads((output / "delivery-manifest.json").read_text())
        assert manifest["privacy_passed"] == 1
        assert manifest["batches"][0]["entries"][0]["path"].endswith("/frozen/METHOD.md")
    assert git(root, "rev-parse", "HEAD") == head
    assert git(root, "diff", "--cached", "--name-only") == b""
    assert len(list((root / "data/methods").glob("*/METHOD.md"))) == workers + 1


def test_verify_all_patches_and_reject_main(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from scripts import knowledge_batch

    root = repo(tmp_path)
    card(root, "one")
    card(root, "two")
    source = snapshot(root)
    monkeypatch.setattr(knowledge_batch, "MAX_PATCH_BYTES", 400)
    out = prepare(root, source, sha(source / "manifest.json"), ref="HEAD")
    manifest = out / "delivery-manifest.json"
    receipt = json.loads(manifest.read_text())
    assert len(receipt["batches"]) == 2
    with pytest.raises(FlushError, match="dedicated knowledge branch"):
        verify_staged(root, manifest, sha(manifest), 0)
    worktree = tmp_path / "lane"
    git(root, "worktree", "add", "-qb", "knowledge/fixture", str(worktree), "HEAD")
    for batch in receipt["batches"]:
        git(worktree, "apply", "--index", str(out / batch["patch"]))
    assert verify_staged(worktree, manifest, sha(manifest), 0)["verified"] == 2
    with pytest.raises(FlushError, match="staged paths"):
        verify_staged(worktree, manifest, sha(manifest), 1)
