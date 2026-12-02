"""Shadow-only risk classification on real Git object ranges."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from llm_loop.tools.review_host_admission import _git
from llm_loop.tools.review_risk import classify_commit_risk, local_validation_plan


def _run(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()


def _write(repo: Path, name: str, content: str) -> None:
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)


def _commit(repo: Path, message: str) -> str:
    _run(repo, "add", "--all")
    _run(repo, "commit", "-qm", message)
    return _run(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path) -> tuple[Path, str]:
    _run(tmp_path, "init", "-q")
    _run(tmp_path, "config", "user.name", "Test")
    _run(tmp_path, "config", "user.email", "test@example.invalid")
    for name in ("README.md", "webui/src/tokens/app.css", "src/llm_loop/llm/pool.py", "src/llm_loop/tools/review_host_admission.py"):
        _write(tmp_path, name, "original\n")
    return tmp_path, _commit(tmp_path, "base")


@pytest.mark.parametrize(("path", "content", "tier"), [
    ("README.md", "new documentation\n", "low"),
    ("webui/src/tokens/app.css", "margin: 8px;\n", "medium"),
    ("src/llm_loop/llm/pool.py", "retry_count = 2\n", "medium"),
    ("src/llm_loop/llm/pool.py", "api_key = None\n", "high"),
    ("webui/src/tokens/app.css", "display: none;\n", "high"),
    ("src/llm_loop/tools/review_host_admission.py", "changed\n", "high"),
    ("unknown.py", "new\n", "high"),
])
def test_risk_on_real_commits(repo, path, content, tier):
    root, base = repo
    _write(root, path, content)
    candidate = _commit(root, "candidate")
    result = classify_commit_risk(_git, root, base, candidate)
    assert result["tier"] == tier, result
    assert result["base_sha"] == base and result["candidate_sha"] == candidate
    assert result["mode"] == "shadow_only" and result["review_required"] is True
    assert result["release_qualified"] is False


def test_reverted_protected_change_still_high(repo):
    root, base = repo
    protected = "src/llm_loop/tools/review_host_admission.py"
    _write(root, protected, "changed\n")
    _commit(root, "temporary change")
    _write(root, protected, "original\n")
    _write(root, "README.md", "new documentation\n")
    head = _commit(root, "restore")
    assert classify_commit_risk(_git, root, base, head)["tier"] == "high"


def test_untrusted_ref_or_missing_objects_fail_closed(repo):
    root, base = repo
    assert classify_commit_risk(_git, root, "HEAD", base)["tier"] == "high"
    assert classify_commit_risk(_git, root, "a" * 40, base)["tier"] == "high"
    assert classify_commit_risk(_git, root, base, base)["tier"] == "high"


def test_symlink_and_mode_change_high(repo):
    root, base = repo
    p = root / "README.md"
    p.unlink()
    p.symlink_to("webui/src/tokens/app.css")
    head = _commit(root, "symlink")
    assert classify_commit_risk(_git, root, base, head)["tier"] == "high"


def test_intermediate_mode_change_is_high(repo):
    root, base = repo
    p = root / "README.md"
    p.chmod(0o755)
    _commit(root, "executable")
    p.chmod(0o644)
    p.write_text("new documentation\n")
    head = _commit(root, "restore mode")
    assert classify_commit_risk(_git, root, base, head)["tier"] == "high"


@pytest.mark.parametrize(("path", "content", "scope", "r9"), [
    ("README.md", "new documentation\n", "focused", "not_default"),
    ("webui/src/tokens/app.css", "margin: 8px;\n", "focused_and_dependencies", "impact_dependent"),
    ("src/llm_loop/llm/pool.py", "retry_count = 2\n", "focused_and_dependencies", "impact_dependent"),
    ("src/llm_loop/tools/review_host_admission.py", "changed\n", "full_r9", "required"),
    ("README.md", "credential = changed\n", "full_r9", "required"),
])
def test_local_validation_plan_on_exact_commits(repo, path, content, scope, r9):
    root, base = repo
    _write(root, path, content)
    head = _commit(root, "candidate")
    plan = local_validation_plan(_git, root, base, head)
    assert plan["mode"] == "local_validation_plan" and plan["scope"] == "local_integrate"
    assert plan["base_sha"] == base and plan["candidate_sha"] == head
    assert plan["test_scope"] == scope and plan["full_r9"] == r9
    assert plan["review_required"] and plan["host_approval_required"] and plan["remote_publish_full_r9"]
    assert not plan["execution_qualified"] and not plan["release_qualified"]
    assert classify_commit_risk(_git, root, base, head)["mode"] == "shadow_only"


def test_local_validation_plan_unknown_range_requires_full_r9(repo):
    root, base = repo
    plan = local_validation_plan(_git, root, "HEAD", base)
    assert plan["full_r9"] == "required" and not plan["execution_qualified"]


@pytest.mark.parametrize(("path", "old", "new", "allowed"), [
    ("README.md", "Original documentation.\n", "Updated documentation.\n", True),
    ("README.md", "```sh\nold command\n```\n", "```sh\nnew command\n```\n", False),
    ("README.md", "Original text.\n", "[New text](https://example.org)\n", False),
    ("README.md", "Original text.\n", "New text.\n\nMore text.\n", False),
    ("README.md", "Original text.\n", "<script>new text</script>\n", False),
    ("src/llm_loop/llm/pool.py", "x=1\n", "x = 1\n", True),
    ("src/llm_loop/llm/pool.py", "x=1\n", "x = 2\n", False),
    ("src/llm_loop/llm/pool.py", "x: int = 1\n", "x: str = 1\n", False),
    ("src/llm_loop/llm/pool.py", "x=1 # noqa\n", "x=1 # changed\n", False),
    ("webui/src/tokens/app.css", "a { margin: 1px; }  \n", "a { margin: 1px; }\n", True),
    ("webui/src/tokens/app.css", "a { margin: 1px; }\n", "a { margin: 2px; }\n", False),
    ("webui/src/tokens/app.css", "a { content: 'a'; }  \n", "a { content: 'a'; }\n", False),
])
def test_local_validation_proof_is_not_a_risk_label(repo, path, old, new, allowed):
    from llm_loop.tools.review_risk import local_validation_proof

    root, _ = repo
    _write(root, path, old)
    base = _commit(root, "proof base")
    _write(root, path, new)
    head = _commit(root, "proof candidate")
    proof = local_validation_proof(_git, root, base, head)
    assert bool(proof) is allowed
    if proof:
        assert proof["base_sha"] == base and proof["head_sha"] == head
        assert not proof["release_qualified"] and not proof["independent_review"]
        assert proof == local_validation_proof(_git, root, base, head)


def test_local_validation_proof_rejects_intermediate_behavior_change(repo):
    from llm_loop.tools.review_risk import local_validation_proof

    root, _ = repo
    path = "src/llm_loop/llm/pool.py"
    _write(root, path, "x=1\n")
    base = _commit(root, "base")
    _write(root, path, "x=2\n")
    _commit(root, "behavior change")
    _write(root, path, "x = 1\n")
    head = _commit(root, "format only final delta")
    assert classify_commit_risk(_git, root, base, head)["tier"] == "medium"
    assert local_validation_proof(_git, root, base, head) is None
