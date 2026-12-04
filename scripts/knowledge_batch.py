#!/usr/bin/env python3
"""Prepare exact knowledge-only patches; verify staged content before managed commit.

This tool does not register lanes, grant authority, commit, push, or approve reviews.
The caller must use the existing managed Lane and review/commit entrypoints.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import tempfile
import unicodedata
from pathlib import Path, PurePosixPath

from scripts.knowledge_flush import FlushError, _stable_bytes

MAX_PATCH_BYTES = 300_000
MAX_PATCH_CHARS = 240_000
_HEX = re.compile(r"[0-9a-f]{64}\Z")
_CARD = re.compile(r"(?:data/methods/[^/]+/METHOD\.md|experiences/[^/]+\.md)\Z")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _run(root: Path, *args: str) -> bytes:
    proc = subprocess.run(
        args,
        cwd=root,
        capture_output=True,
        timeout=120,
        check=False,
    )
    if proc.returncode:
        raise FlushError(f"batch command failed: {args[0]} (exit {proc.returncode})")
    return proc.stdout


def _git(root: Path, *args: str) -> bytes:
    if any(
        os.environ.get(k)
        for k in (
            "GIT_DIR",
            "GIT_WORK_TREE",
            "GIT_INDEX_FILE",
            "GIT_COMMON_DIR",
            "GIT_OBJECT_DIRECTORY",
            "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        )
    ):
        raise FlushError("unexpected inherited Git routing environment")
    return _run(root, "git", "--no-optional-locks", "--no-replace-objects", *args)


def _entry_map(entries: list[dict]) -> dict[str, dict]:
    result = {}
    for entry in entries:
        path = entry["path"]
        if not isinstance(path, str):
            raise FlushError("invalid knowledge manifest path")
        parts = PurePosixPath(path).parts
        if (
            not isinstance(path, str)
            or not _CARD.fullmatch(path)
            or path != str(PurePosixPath(path))
            or any(p in {".", "..", ".git"} for p in parts)
            or any(ord(c) < 32 or c == "\\" for c in path)
            or path in result
            or not _HEX.fullmatch(entry["sha256"])
            or type(entry["bytes"]) is not int
            or not 0 < entry["bytes"] <= 1024 * 1024
        ):
            raise FlushError("invalid or duplicate knowledge manifest entry")
        result[path] = entry
    if len({unicodedata.normalize("NFC", p).casefold() for p in result}) != len(result):
        raise FlushError("case or Unicode alias in knowledge manifest")
    if not result:
        raise FlushError("empty knowledge batch")
    return result


def _manifest(path: Path, expected_sha: str) -> dict:
    data = _stable_bytes(path.parent.resolve(), path.name)
    if not _HEX.fullmatch(expected_sha) or _sha(data) != expected_sha:
        raise FlushError("manifest digest mismatch")
    return json.loads(data)


def _put(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with path.open("xb") as stream:
        os.fchmod(stream.fileno(), 0o600)
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def _private_base(root: Path) -> Path:
    base = root / "data" / "knowledge-batches"
    if base.resolve() != base:
        raise FlushError("noncanonical private batch directory")
    _git(root, "check-ignore", str(base / "probe"))
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    return base


def _base_sha(root: Path, ref: str) -> str:
    return (
        _git(root, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}").decode().strip()
    )


def _check_new_paths(root: Path, base: str, paths: list[str]) -> None:
    # Compare normalized paths as well as exact names for case-insensitive volumes.
    # List the knowledge roots and their ancestors, including a tracked file at data/.
    raw = _git(root, "ls-tree", "-r", "--name-only", "-z", base, "--", "data", "experiences")
    existing = {
        unicodedata.normalize("NFC", p).casefold()
        for p in raw.decode().strip("\0").split("\0")
        if p
    }
    for path in paths:
        name = unicodedata.normalize("NFC", path).casefold()
        if name in existing or any(str(p) in existing for p in PurePosixPath(name).parents):
            raise FlushError("knowledge path already exists or has a tracked ancestor")
        if any(p.startswith(name + "/") for p in existing):
            raise FlushError("knowledge path has tracked descendants")


def _make_patch(scratch: Path, paths: list[str]) -> bytes:
    return _git(
        scratch,
        "diff",
        "--cached",
        "--binary",
        "--full-index",
        "--no-ext-diff",
        "--no-renames",
        "--no-color",
        "--",
        *paths,
    )


def _patch_groups(scratch: Path, entries: dict[str, dict]) -> list[list[str]]:
    groups: list[list[str]] = []
    current: list[str] = []
    size = chars = 0
    for path in sorted(entries):
        patch = _make_patch(scratch, [path])
        n, c = len(patch), len(patch.decode("utf-8"))
        if n > MAX_PATCH_BYTES or c > MAX_PATCH_CHARS:
            raise FlushError("single card exceeds batch review preparation budget")
        if current and (size + n > MAX_PATCH_BYTES or chars + c > MAX_PATCH_CHARS):
            groups.append(current)
            current, size, chars = [], 0, 0
        current.append(path)
        size += n
        chars += c
    if current:
        groups.append(current)
    return groups


def prepare(
    root: Path,
    snapshot: Path,
    manifest_sha: str,
    *,
    ref: str = "origin/main",
    exclude: tuple[str, ...] = (),
) -> Path:
    """Freeze explicit additions; exclude only caller-named paths, with a receipt."""
    root = root.resolve(strict=True)
    private = _private_base(root)
    snapshot = snapshot.resolve(strict=True)
    if not snapshot.is_relative_to(private) or snapshot == private:
        raise FlushError("snapshot must be in private knowledge batch directory")
    source = _manifest(snapshot / "manifest.json", manifest_sha)
    entries = _entry_map(source["entries"])
    if len(set(exclude)) != len(exclude) or not set(exclude).issubset(entries):
        raise FlushError("unknown or duplicate excluded path")
    selected = {p: e for p, e in entries.items() if p not in exclude}
    _entry_map(list(selected.values()))
    base = _base_sha(root, ref)
    _check_new_paths(root, base, list(selected))
    dest = Path(tempfile.mkdtemp(prefix=".prepare-", dir=private))
    scratch = dest / "content"
    scratch.mkdir(mode=0o700)
    # Synthetic repository only: no real branch, commit, push or authority mutation.
    _git(scratch, "init", "--quiet", "--template=")
    for path, entry in selected.items():
        data = _stable_bytes(snapshot, path)
        if len(data) != entry["bytes"] or _sha(data) != entry["sha256"]:
            raise FlushError("snapshot content mismatch")
        data.decode("utf-8")
        _put(scratch / path, data)
    _git(scratch, "-c", "core.autocrlf=false", "add", "--", *selected)
    _verify_index(scratch, selected)
    scanner = dest / "privacy-scan.sh"
    _put(scanner, _git(root, "show", base + ":scripts/git_security_scan.sh"))
    _put(dest / "privacy-scan.log", _run(scratch, "bash", str(scanner), "--staged"))
    batches = []
    for paths in _patch_groups(scratch, selected):
        patch = _make_patch(scratch, paths)
        name = f"batch-{len(batches) + 1:02d}.patch"
        _put(dest / name, patch)
        batches.append(
            {
                "patch": name,
                "sha256": _sha(patch),
                "bytes": len(patch),
                "chars": len(patch.decode("utf-8")),
                "entries": [selected[p] for p in paths],
            }
        )
    receipt = {
        "schema": "lfl.knowledge_batch_prepared.v1",
        "base_sha": base,
        "source_manifest_sha256": manifest_sha,
        "excluded": list(exclude),
        "scanner_sha256": _sha(scanner.read_bytes()),
        "privacy_passed": len(selected),
        "batches": batches,
        "registered_lane": False,
        "independent_review": False,
        "committed": False,
        "pushed": False,
    }
    _put(dest / "delivery-manifest.json", json.dumps(receipt, ensure_ascii=False).encode())
    final = private / ("prepared-" + dest.name.removeprefix(".prepare-"))
    dest.rename(final)
    return final


def _verify_index(root: Path, entries: dict[str, dict]) -> None:
    raw = _git(root, "diff", "--cached", "--name-status", "--no-renames", "-z").decode()
    fields = raw.rstrip("\0").split("\0") if raw else []
    if len(fields) % 2 or any(s != "A" for s in fields[::2]):
        raise FlushError("staged batch must contain additions only")
    if len(fields[1::2]) != len(entries) or set(fields[1::2]) != set(entries):
        raise FlushError("staged paths differ from exact batch")
    for path, entry in entries.items():
        blob = _git(root, "show", ":" + path)
        if len(blob) != entry["bytes"] or _sha(blob) != entry["sha256"]:
            raise FlushError("staged blob differs from frozen batch")


def verify_staged(root: Path, manifest: Path, manifest_sha: str, batch: int) -> dict:
    """Read-only verification, not a Lane or review admission receipt."""
    root = root.resolve(strict=True)
    receipt = _manifest(manifest, manifest_sha)
    if receipt["schema"] != "lfl.knowledge_batch_prepared.v1":
        raise FlushError("unknown delivery manifest schema")
    if not 0 <= batch <= len(receipt["batches"]):
        raise FlushError("unknown batch number")
    branch = _git(root, "symbolic-ref", "--short", "HEAD").decode().strip()
    if branch in {"main", "master"} or not branch.startswith("knowledge/"):
        raise FlushError("batch verification requires a dedicated knowledge branch")
    if _base_sha(root, "HEAD") != receipt["base_sha"]:
        raise FlushError("batch base changed; prepare against the new base")
    items = receipt["batches"] if batch == 0 else [receipt["batches"][batch - 1]]
    entries = _entry_map([entry for item in items for entry in item["entries"]])
    _check_new_paths(root, receipt["base_sha"], list(entries))
    _verify_index(root, entries)
    if _git(root, "diff", "--name-only", "-z", "--", *entries):
        raise FlushError("knowledge worktree differs from staged batch")
    for item in items:
        paths = list(_entry_map(item["entries"]))
        if _sha(_make_patch(root, paths)) != item["sha256"]:
            raise FlushError("staged patch digest differs from prepared batch")
    return {
        "verified": len(entries),
        "base_sha": receipt["base_sha"],
        "branch": branch,
        "patch_sha256s": [item["sha256"] for item in items],
        "lane_authorized": False,
        "review_authorized": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    sub = parser.add_subparsers(dest="action", required=True)
    prep = sub.add_parser("prepare")
    prep.add_argument("snapshot", type=Path)
    prep.add_argument("manifest_sha")
    prep.add_argument("--ref", default="origin/main")
    prep.add_argument("--exclude", action="append", default=[])
    verify = sub.add_parser("verify-staged")
    verify.add_argument("manifest", type=Path)
    verify.add_argument("manifest_sha")
    verify.add_argument("batch", type=int, help="0 = all patches in this manifest")
    args = parser.parse_args()
    try:
        if args.action == "prepare":
            result = {
                "prepared": str(
                    prepare(
                        args.root,
                        args.snapshot,
                        args.manifest_sha,
                        ref=args.ref,
                        exclude=tuple(args.exclude),
                    )
                )
            }
        else:
            result = verify_staged(args.root, args.manifest, args.manifest_sha, args.batch)
    except (
        FlushError,
        OSError,
        ValueError,
        KeyError,
        TypeError,
        subprocess.SubprocessError,
    ) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
