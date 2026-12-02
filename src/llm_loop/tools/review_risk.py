"""Conservative classification of actual frozen commit ranges.

Push classification remains shadow-only. The local validation plan is read-only
planning from the same conservative classifier, not a review permit, merge
permission or PASS. Unknown surfaces and incomplete evidence are high risk.
"""
from __future__ import annotations

import ast
import difflib
import hashlib
import io
import json
import re
import subprocess
import tokenize
from collections.abc import Callable
from pathlib import Path
from typing import Any

_POLICY = "review-risk-shadow-v1"
_OID = re.compile(r"[0-9a-f]{40}\Z")
_LOW = frozenset({"README.md"})
_MEDIUM = frozenset({
    "webui/src/tokens/app.css", "webui/src/tokens/theme.css",
    "webui/src/tokens/conversation.css", "webui/src/components/layout/video-panel.css",
    "src/llm_loop/web/session_stats_cache.py", "src/llm_loop/introspection/event_scan_cache.py",
    "src/llm_loop/llm/pool.py",
})
_SENSITIVE = re.compile(
    r"auth|permission|approval|review|secret|credential|api.?key|token|sandbox|"
    r"privileg|scope|lease|signatur|gate|privacy|allowlist|denylist|eval\s*\(|exec\s*\(|"
    r"subprocess|url\s*\(|@import|display\s*:\s*none|visibility\s*:\s*hidden", re.I,
)


def _regular_modified_paths(raw: bytes) -> set[str]:
    fields = raw.split(b"\0")
    if not fields or fields[-1] != b"" or len(fields) % 2 != 1:
        raise ValueError("raw_diff_invalid")
    paths = set()
    for meta, name in zip(fields[0:-1:2], fields[1:-1:2], strict=True):
        # Only ordinary, non-executable files modified in place are candidates.
        parts = meta.split()
        if len(parts) != 5 or parts[0:2] != [b":100644", b"100644"] or parts[4] != b"M":
            raise ValueError("nonregular_or_structural_change")
        path = name.decode("utf-8", errors="strict")
        if not path or any(ord(c) < 32 for c in path) or path in paths:
            raise ValueError("ambiguous_path")
        paths.add(path)
    return paths


def classify_commit_risk(git: Callable[..., bytes], root: Path, base: str, candidate: str) -> dict[str, Any]:
    """Use exact commit objects, not an author's label or a mutable local ref."""
    result: dict[str, Any] = {
        "policy": _POLICY, "mode": "shadow_only", "base_sha": base,
        "candidate_sha": candidate, "tier": "high", "reason": "unknown",
        "review_required": True, "release_qualified": False,
    }
    if not _OID.fullmatch(base) or not _OID.fullmatch(candidate) or base == candidate:
        return {**result, "reason": "unbound_or_empty_range"}
    try:
        git(root, "merge-base", "--is-ancestor", base, candidate)
        commits = git(root, "rev-list", "--max-count=33", f"{base}..{candidate}").splitlines()
        if not 1 <= len(commits) <= 32 or git(root, "rev-list", "--merges", "--max-count=1", f"{base}..{candidate}").strip():
            return {**result, "reason": "complex_history"}
        paths = _regular_modified_paths(git(root, "diff", "--raw", "-z", "--no-renames", base, candidate, "--"))
        if not paths or len(paths) > 16 or not paths <= (_LOW | _MEDIUM):
            return {**result, "reason": "protected_or_unclassified_path", "path_count": len(paths)}
        history = git(root, "log", "--format=", "--name-only", "-z", "--no-renames", f"{base}..{candidate}", "--")
        historical_paths = {p.decode("utf-8", errors="strict") for p in history.split(b"\0") if p}
        if historical_paths != paths:
            return {**result, "reason": "history_not_equal_to_final_delta"}
        # Examine all intermediate patches, not just the final tree. Binary and
        # sensitive changes are high; never echo changed lines in the receipt.
        patch = git(root, "log", "--format=", "-p", "--no-ext-diff", "--no-textconv",
                    "--no-renames", "--unified=0", f"{base}..{candidate}", "--").decode("utf-8", errors="strict")
        if any(marker in patch for marker in ("Binary files ", "GIT binary patch", "old mode ", "new mode ", "new file mode ", "deleted file mode ")) or any(
            _SENSITIVE.search(line[1:]) for line in patch.splitlines()
            if line.startswith(("+", "-")) and not line.startswith(("+++", "---"))
        ):
            return {**result, "reason": "sensitive_or_binary_delta"}
        tier = "low" if paths <= _LOW else "medium"
        return {**result, "tier": tier, "reason": "bounded_known_surface", "path_count": len(paths)}
    except (OSError, ValueError, RuntimeError, UnicodeError, subprocess.TimeoutExpired):
        return {**result, "reason": "incomplete_or_unclassifiable_evidence"}


def local_validation_plan(git: Callable[..., bytes], root: Path, base: str, candidate: str) -> dict[str, Any]:
    """Plan the minimum local test scope; never mint an execution qualification.

    The Host caller must bind the real current local main and clean Lane HEAD.
    The remote publish gate continues to require its own exact evidence.
    """
    risk = classify_commit_risk(git, root, base, candidate)
    tier = risk["tier"]
    return {
        **risk,
        "mode": "local_validation_plan",
        "scope": "local_integrate",
        "test_scope": {"low": "focused", "medium": "focused_and_dependencies"}.get(tier, "full_r9"),
        "full_r9": {"low": "not_default", "medium": "impact_dependent"}.get(tier, "required"),
        "review_required": True,
        "host_approval_required": True,
        "release_qualified": False,
        "execution_qualified": False,
        "remote_publish_full_r9": True,
    }


LOCAL_VALIDATOR = "host-local-validation-v1"
LOCAL_EVIDENCE_PREFIX = "host-local-validation:"


def _plain_paragraph_lines(source: str) -> set[int]:
    # Use the installed CommonMark parser, not a regex guess about fenced
    # examples, HTML, links or list context. Missing parser => no qualification.
    from markdown_it import MarkdownIt

    tokens = MarkdownIt("commonmark", {"html": True}).parse(source)
    lines = source.splitlines()
    eligible: set[int] = set()
    for i, token in enumerate(tokens[:-1]):
        inline = tokens[i + 1]
        if (token.type != "paragraph_open" or token.level != 0 or not token.map
                or inline.type != "inline" or not inline.children
                or any(child.type not in ("text", "softbreak") for child in inline.children)):
            continue
        start, end = token.map
        if all(re.fullmatch(r"[\w .,;:!?，。！？、；：…（）()’'\-]+", line)
               and line == line.strip() for line in lines[start:end]):
            eligible.update(range(start, end))
    return eligible


def _prose_only(before: str, after: str) -> bool:
    old, new = before.splitlines(), after.splitlines()
    if max(len(old), len(new)) > 2000:
        return False
    left, right = _plain_paragraph_lines(before), _plain_paragraph_lines(after)
    # Replacements within existing plain prose only; no insertion/deletion of
    # paragraph boundaries, reference definitions, code, links or commands.
    return all(tag == "equal" or (tag == "replace" and j-i == n-m
               and set(range(i, j)) <= left and set(range(m, n)) <= right)
               for tag, i, j, m, n in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes())


def _python_format_only(before: str, after: str) -> bool:
    # Preserve annotations, AST, comment/directive tokens and line positions.
    # Unlike annotation-only advisory review, this cannot change runtime types.
    def tokens(source: str) -> list[tuple]:
        return [(t.type, t.string, t.start[0], t.end[0])
                for t in tokenize.generate_tokens(io.StringIO(source).readline)]
    return ast.dump(ast.parse(before, type_comments=True)) == ast.dump(ast.parse(after, type_comments=True)) and tokens(before) == tokens(after)


def _css_format_only(before: str, after: str) -> bool:
    # Only horizontal whitespace at line ends in unescaped, unquoted CSS.
    # No value/selector/declaration change and no escaped-newline ambiguity.
    if any(c in before or c in after for c in ("\\", "'", '"')):
        return False
    return [s.rstrip(" \t") for s in before.splitlines(keepends=False)] == [s.rstrip(" \t") for s in after.splitlines(keepends=False)]


def local_validation_proof(git: Callable[..., bytes], root: Path, base: str, candidate: str) -> dict[str, Any] | None:
    """Host-only deterministic proof for a narrow subset of low/medium risk.

    Never execute candidate code, trust a supplied report or turn a risk label
    into PASS. Behavior-changing medium changes still require existing review
    until a trusted affected-test execution attestation is available.
    """
    risk = classify_commit_risk(git, root, base, candidate)
    if risk["tier"] not in ("low", "medium"):
        return None
    try:
        git(root, "diff", "--check", base, candidate, "--")
        commits = git(root, "rev-list", "--reverse", f"{base}..{candidate}").decode("ascii").splitlines()
        if not commits or len(commits) > 32 or commits[-1] != candidate:
            return None
        facts = []
        previous = base
        for head in commits:
            if git(root, "rev-parse", f"{head}^").decode("ascii").strip() != previous:
                return None
            paths = _regular_modified_paths(git(root, "diff", "--raw", "-z", "--no-renames", previous, head, "--"))
            if not paths or not paths <= (_LOW | _MEDIUM):
                return None
            for path in sorted(paths):
                old = git(root, "show", f"{previous}:{path}")
                new = git(root, "show", f"{head}:{path}")
                if max(len(old), len(new)) > 256_000 or not old.endswith(b"\n") or not new.endswith(b"\n") or b"\r" in old or b"\r" in new:
                    return None
                before, after = old.decode("utf-8", "strict"), new.decode("utf-8", "strict")
                if any(not c.isprintable() and c not in "\n\t" for c in before + after):
                    return None
                if path in _LOW:
                    kind, ok = "plain_prose", _prose_only(before, after)
                elif path.endswith(".py"):
                    kind, ok = "python_same_ast_and_tokens", _python_format_only(before, after)
                elif path.endswith(".css"):
                    kind, ok = "css_trailing_whitespace_only", _css_format_only(before, after)
                else:
                    return None
                if not ok:
                    return None
                facts.append({"commit": head, "path": path, "check": kind,
                              "before": hashlib.sha256(old).hexdigest(), "after": hashlib.sha256(new).hexdigest()})
            previous = head
        proof = {"validator": LOCAL_VALIDATOR, "base_sha": base, "head_sha": candidate,
                 "tier": risk["tier"], "checks": facts, "release_qualified": False,
                 "independent_review": False}
        return {**proof, "digest": hashlib.sha256(json.dumps(proof, sort_keys=True, separators=(",", ":")).encode()).hexdigest()}
    except (ImportError, OSError, ValueError, RuntimeError, UnicodeError, SyntaxError, tokenize.TokenError, subprocess.TimeoutExpired):
        return None
