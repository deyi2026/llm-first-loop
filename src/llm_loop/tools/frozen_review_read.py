"""Host-bound read-only view of a frozen merge candidate.

No live worktree file reads, shell tool, task lease inheritance, or write
baseline. Only tracked regular blobs of the exact reviewed commit are exposed.
"""
from __future__ import annotations

import fnmatch
import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from llm_loop.core.message import ToolResult, ToolResultStatus
from llm_loop.core.run_context import current_session_id
from llm_loop.sealed_paths import seal_enabled, sealed_path_reason
from llm_loop.security_guard import (
    has_strong_secret,
    redact_sensitive_content,
    sensitive_path_reason,
)
from llm_loop.tools.task_execution import _task_git_env

_MAX_BLOB = 512_000
_MAX_TREE = 4_000_000
_MAX_OUTPUT = 24_000
_MAX_SEARCH_FILES = 200
_SHA = re.compile(r"[0-9a-f]{40}")


class FrozenReadError(ValueError):
    pass


@dataclass(frozen=True)
class FrozenReviewRead:
    root: Path
    head: str
    parent: str

    def _git(self, *args: str, limit: int) -> bytes:
        if not _SHA.fullmatch(self.head):
            raise FrozenReadError("invalid_frozen_head")
        env = _task_git_env()
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null",
                   GIT_NO_REPLACE_OBJECTS="1")
        try:
            p = subprocess.run(
                ["git", "--no-replace-objects", "-C", str(self.root), *args],
                env=env, capture_output=True, timeout=5, check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise FrozenReadError("frozen_git_unavailable") from exc
        if p.returncode or len(p.stdout) > limit:
            raise FrozenReadError("frozen_git_unavailable_or_too_large")
        return p.stdout

    def _relative(self, value: str, *, allow_root: bool = False) -> str:
        if not isinstance(value, str) or "\x00" in value or "\\" in value:
            raise FrozenReadError("invalid_frozen_path")
        p = PurePosixPath(value)
        if p.is_absolute():
            try:
                p = p.relative_to(self.root)
            except ValueError as exc:
                raise FrozenReadError("outside_frozen_tree") from exc
        if ".." in p.parts or ".git" in p.parts:
            raise FrozenReadError("outside_frozen_tree")
        if not p.parts:
            if allow_root:
                return ""
            raise FrozenReadError("invalid_frozen_path")
        rel = p.as_posix()
        if not self._safe(rel):
            raise FrozenReadError("sensitive_or_sealed_frozen_path")
        return rel

    def _safe(self, rel: str) -> bool:
        runtime_roots = (
            ".git", ".releases", ".worktrees", ".venv",
            "data/audit", "data/runtime", "data/event_logs", "data/tmp",
        )
        return (
            not any(rel == root or rel.startswith(root + "/") for root in runtime_roots)
            and not sensitive_path_reason(rel)
            and not sensitive_path_reason(self.root / rel)
            and not (seal_enabled() and sealed_path_reason(self.root / rel))
        )

    def _entries(self, rel: str = "", *, recursive: bool = True) -> dict[str, str]:
        args = ["--literal-pathspecs", "ls-tree"]
        if recursive:
            args.append("-r")
        args += ["-z", self.head]
        if rel:
            args += ["--", rel]
        entries = {}
        for raw in self._git(*args, limit=_MAX_TREE).split(b"\0"):
            if not raw:
                continue
            try:
                meta, name = raw.split(b"\t", 1)
                mode, kind, oid = meta.decode("ascii").split()
                path = name.decode("utf-8")
            except (ValueError, UnicodeError) as exc:
                raise FrozenReadError("invalid_frozen_tree") from exc
            if (
                mode in ("100644", "100755") and kind == "blob"
                and _SHA.fullmatch(oid) and self._safe(path)
            ):
                entries[path] = oid
        return entries

    def _text(self, oid: str) -> str:
        try:
            size = int(self._git("cat-file", "-s", oid, limit=32))
        except ValueError as exc:
            raise FrozenReadError("invalid_frozen_blob") from exc
        if not 0 <= size <= _MAX_BLOB:
            raise FrozenReadError("frozen_blob_too_large")
        raw = self._git("cat-file", "blob", oid, limit=_MAX_BLOB)
        if len(raw) != size or b"\0" in raw:
            raise FrozenReadError("invalid_or_binary_frozen_blob")
        try:
            text = raw.decode("utf-8")
        except UnicodeError as exc:
            raise FrozenReadError("invalid_or_binary_frozen_blob") from exc
        if has_strong_secret(text):
            raise FrozenReadError("sensitive_frozen_blob")
        return redact_sensitive_content(text)[0]

    def frozen_lines(self, path: str) -> list[str]:
        """Exact lines of one tracked regular file at the frozen commit.

        The single read path for "what the reviewer sees": no worktree file is
        ever opened, so a writable worktree (gitignored paths, an
        assume-unchanged/skip-worktree index flag, or a write racing the
        caller) cannot change the answer. Host code that byte-verifies
        reviewer output against the candidate uses this instead of reading the
        live worktree.
        """
        rel = self._relative(path)
        oid = self._entries(rel, recursive=False).get(rel)
        if oid is None:
            raise FrozenReadError("not_a_frozen_regular_file")
        return self._text(oid).splitlines()

    def _arg_text(self, args: dict, key: str) -> str:
        """Optional string argument: absent → "", present non-string → strict denial.

        Fail-closed contract fix: a present non-string (null/0/[]/bool) used to be
        coerced by ``or ""``, which silently widened ``root`` to the whole frozen
        tree and dropped ``path`` into the pattern branch. Omitting the key stays
        valid; passing a non-string is now an explicit, actionable denial.
        """
        if key not in args:
            return ""
        value = args[key]
        if not isinstance(value, str):
            raise FrozenReadError(
                f"invalid_frozen_path_argument: {key} must be a string; "
                "omit the key instead of passing null/number/bool/list"
            )
        return value

    def _arg_count(self, args: dict, key: str, default: int, low: int, high: int) -> int:
        """Optional paging argument: absent → default, non-integer → stable denial."""
        if key not in args:
            return default
        value = args[key]
        if isinstance(value, bool) or not isinstance(value, (int, str)):
            raise FrozenReadError(
                f"invalid_frozen_paging_argument: {key} must be a non-negative integer "
                f"({low}..{high}); omit the key to use the default {default}"
            )
        if isinstance(value, str):
            if not value.isdigit():
                raise FrozenReadError(
                    f"invalid_frozen_paging_argument: {key} must be a non-negative integer "
                    f"({low}..{high}); omit the key to use the default {default}"
                )
            value = int(value)
        return max(low, min(high, value))

    def _read(self, args: dict) -> str:
        if args.get("snapshot"):
            raise FrozenReadError("review_cannot_create_write_baseline")
        rel = self._relative(self._arg_text(args, "path"), allow_root=True)
        if rel == "":
            return self._root_listing()
        # Exact single-path lookup: non-recursive literal-pathspec ls-tree, so
        # reading one file never depends on streaming the whole tree.
        lines = self.frozen_lines(rel)
        offset = self._arg_count(args, "offset", 0, 0, _MAX_BLOB)
        limit = self._arg_count(args, "limit", 500, 1, 500)
        out = [f"Frozen commit {self.head}, {rel}, {len(lines)} lines"]
        for i, line in enumerate(lines[offset:offset + limit], offset + 1):
            row = f"{i}: {line}"
            if sum(len(s) + 1 for s in out) + len(row) > _MAX_OUTPUT:
                out.append(f"[bounded output; continue at offset={i-1}]")
                break
            out.append(row)
        return "\n".join(out)

    def _search(self, args: dict) -> str:
        exact = self._arg_text(args, "path")
        root = self._relative(self._arg_text(args, "root"), allow_root=True)
        if exact:
            rel = self._relative(exact, allow_root=True)
            if not rel:
                if not _SHA.fullmatch(self.head):
                    raise FrozenReadError("invalid_frozen_head")
                return f"Frozen commit {self.head}: .: directory"
            entries = self._entries(rel)
            return f"Frozen commit {self.head}: {rel}: " + (
                "regular file" if rel in entries else
                "directory" if entries else "not found"
            )
        pattern = self._arg_text(args, "pattern")
        content = self._arg_text(args, "content")
        if not pattern and not content:
            raise FrozenReadError(
                "search_pattern_required: pass pattern (glob) or content (substring); "
                "to enumerate the frozen root use root='.' with pattern='*'"
            )
        limit = self._arg_count(args, "max_results", 20, 1, 200)
        entries = self._entries(root)
        matches = []
        scanned = 0
        partial = False
        deadline = time.monotonic() + 4
        for path, oid in entries.items():
            if time.monotonic() >= deadline:
                partial = True
                break
            if pattern and not (fnmatch.fnmatchcase(path, pattern)
                                or fnmatch.fnmatchcase(PurePosixPath(path).name, pattern)):
                continue
            if content:
                if scanned >= _MAX_SEARCH_FILES:
                    partial = True
                    break
                scanned += 1
                try:
                    if content not in self._text(oid):
                        continue
                except FrozenReadError:
                    partial = True
                    continue
            if sum(len(item) + 1 for item in matches) + len(path) > _MAX_OUTPUT:
                partial = True
                break
            matches.append(path)
            if len(matches) >= limit:
                partial = True
                break
        return f"Frozen commit {self.head}: {len(matches)} matches" + (
            " (bounded/partial; narrow root or pattern)" if partial else ""
        ) + "\n" + "\n".join(matches)

    def _top_entries(self) -> list[tuple[str, str]]:
        """Non-recursive top-level listing for path == "" or ".".

        Streams exactly one tree level, so root enumeration never depends on
        the recursive full-tree budget; names pass the same sensitive/sealed
        rules as file reads.
        """
        rows: list[tuple[str, str]] = []
        for raw in self._git(
            "--literal-pathspecs", "ls-tree", "-z", self.head, limit=_MAX_TREE
        ).split(b"\0"):
            if not raw:
                continue
            try:
                meta, name = raw.split(b"\t", 1)
                mode, kind, _oid = meta.decode("ascii").split()
                path = name.decode("utf-8")
            except (ValueError, UnicodeError) as exc:
                raise FrozenReadError("invalid_frozen_tree") from exc
            regular = mode in ("100644", "100755") and kind == "blob"
            if (regular or kind == "tree") and self._safe(path):
                rows.append((path, kind))
        return rows

    def _root_listing(self) -> str:
        rows = self._top_entries()
        out = [f"Frozen commit {self.head}, tree root, {len(rows)} entries"]
        for path, kind in rows:
            row = path + ("/" if kind == "tree" else "")
            if sum(len(s) + 1 for s in out) + len(row) > _MAX_OUTPUT:
                out.append("[bounded output; narrow with search_files root/pattern]")
                break
            out.append(row)
        return "\n".join(out)

    def execute(self, name: str, args: dict) -> ToolResult:
        try:
            sid = current_session_id.get()
            if not sid or sid == self.parent:
                raise FrozenReadError("review_child_required")
            if name == "read_file":
                content = self._read(args)
            elif name == "search_files":
                content = self._search(args)
            else:
                raise FrozenReadError("review_read_only")
        except (TypeError, ValueError, OSError) as exc:
            return ToolResult(ToolResultStatus.UNAUTHORIZED, f"[Frozen review denied] {exc}", "", name)
        return ToolResult(ToolResultStatus.SUCCESS, content, "", name)


@dataclass(frozen=True)
class FrozenReadTool:
    """Internal dispatch adapter; never registered as a model-visible tool."""
    scope: FrozenReviewRead
    name: str

    def execute(self, **kwargs) -> ToolResult:
        return self.scope.execute(self.name, kwargs)
