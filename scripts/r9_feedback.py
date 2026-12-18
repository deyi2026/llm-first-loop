"""Short local feedback only. Never creates an R9 receipt or changes gate selection."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def changed_python(root: Path, base: str) -> list[str]:
    """Use tracked changes including the index, plus untracked, non-ignored sources."""
    sha = subprocess.check_output(
        ["git", "rev-parse", "--verify", "--end-of-options", base + "^{commit}"],
        cwd=root,
        text=True,
    ).strip()
    names = set()
    for args in (
        ["diff", "--name-only", "--diff-filter=ACMRT", "-z", sha, "--"],
        ["ls-files", "--others", "--exclude-standard", "-z"],
    ):
        data = subprocess.check_output(["git", *args], cwd=root)
        names.update(os.fsdecode(p) for p in data.split(b"\0") if p.endswith((b".py", b".pyi")))
    return sorted(names)


def command(root: Path, mode: str, paths: list[str], base: str) -> list[str]:
    if mode == "quick":
        files = paths or changed_python(root, base)
        if not files:
            raise ValueError("No changed Python files. Specify Python files or a different --base.")
        for file in files:
            path = (root / file).resolve(strict=True)
            if (
                not path.is_relative_to(root)
                or not path.is_file()
                or path.suffix not in {".py", ".pyi"}
            ):
                raise ValueError(f"Expected an in-tree Python file: {file}")
        return [sys.executable, "-m", "ruff", "check", "--", *files]

    for node in paths:
        file = (root / node.partition("::")[0]).resolve(strict=True)
        if (
            not file.is_file()
            or file.suffix != ".py"
            or not any(file.is_relative_to(root / folder) for folder in ("tests", "ctp/tests"))
        ):
            raise ValueError(f"Expected a test file or node ID: {node}")
    marker = "not real_llm" if paths else "tier0 and not real_llm"
    return [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "--durations=10",
        "-m",
        marker,
        "--",
        *dict.fromkeys(paths),
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("quick", "focused"))
    parser.add_argument(
        "paths", nargs="*", help="Python files for quick, test files/node IDs for focused"
    )
    parser.add_argument("--base", help="Diff against this commit for quick (default HEAD)")
    args = parser.parse_args()
    if args.base is not None and (args.mode != "quick" or args.paths):
        parser.error("--base is only valid for quick without explicit files")
    try:
        cmd = command(ROOT, args.mode, args.paths, args.base or "HEAD")
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))
    print("[development only / no R9 receipt]", *cmd, flush=True)
    start = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="r9-feedback-") as home:
        env = dict(os.environ, HOME=home, PYTHONPATH=str(ROOT / "src"))
        env["PATH"] = os.pathsep.join(
            [str(Path(sys.executable).parent), env.get("PATH", os.defpath)]
        )
        status = subprocess.run(cmd, cwd=ROOT, env=env, check=False).returncode
    print(f"[{args.mode}] exit={status}, elapsed={time.monotonic() - start:.2f}s")
    return status


if __name__ == "__main__":
    raise SystemExit(main())
