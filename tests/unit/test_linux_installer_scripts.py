"""Contract tests for the user-scoped Linux installer and uninstaller.

These tests exercise the shell transaction against isolated HOME directories. On macOS,
the OS-identification and GNU utility commands are stubbed; this is not a substitute for
the native Linux acceptance job.
"""

from __future__ import annotations

import contextlib
import hashlib
import http.server
import json
import os
import shlex
import shutil
import ssl
import subprocess
import sys
import tarfile
import textwrap
import threading
import zipfile
from pathlib import Path

import pytest

from tests import env_channel

ROOT = Path(__file__).resolve().parents[2]
INSTALLER = ROOT / "scripts" / "install_linux.sh"
UNINSTALLER = ROOT / "scripts" / "uninstall_linux.sh"


def _wheel(path: Path, version: str) -> str:
    dist_info = f"llm_first_loop-{version}.dist-info"
    metadata = (
        "Metadata-Version: 2.1\n"
        "Name: llm-first-loop\n"
        f"Version: {version}\n"
        "\n"
    )
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(f"{dist_info}/METADATA", metadata)
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture()
def linux_shell(tmp_path: Path) -> dict[str, str]:
    """Create a Linux-shaped command environment without touching the user's HOME."""
    home = tmp_path / "home"
    home.mkdir()
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    real_path = os.environ.get("PATH", "/usr/bin:/bin")

    (bin_dir / "uname").write_text(
        "#!/bin/sh\n"
        "case \"${1:-}\" in\n"
        "  -s) printf '%s\\n' \"${FAKE_UNAME_S:-Linux}\" ;;\n"
        "  -m) printf '%s\\n' \"${FAKE_UNAME_M:-x86_64}\" ;;\n"
        "  *) printf '%s\\n' unknown ;;\n"
        "esac\n",
        encoding="utf-8",
    )
    (bin_dir / "curl").write_text(
        "#!/bin/sh\n"
        "out=''\n"
        "while [ $# -gt 0 ]; do\n"
        "  case \"$1\" in\n"
        "    -o) shift; out=\"$1\" ;;\n"
        "  esac\n"
        "  shift\n"
        "done\n"
        "[ -z \"$out\" ] || printf '%s\\n' '{\"message\":\"Not Found\"}' > \"$out\"\n"
        "printf '404'\n",
        encoding="utf-8",
    )
    real_stat = shutil.which("stat")
    assert real_stat, "a stat command is required to test the installer"
    (bin_dir / "stat").write_text(
        "#!/bin/sh\n"
        "if [ \"${1:-}\" = '-c' ] && [ \"${2:-}\" = '%u' ]; then id -u; exit $?; fi\n"
        f"exec {real_stat} \"$@\"\n",
        encoding="utf-8",
    )
    (bin_dir / "getconf").write_text(
        "#!/bin/sh\n"
        "if [ \"${1:-}\" = 'GNU_LIBC_VERSION' ]; then printf '%s\\n' \"${FAKE_GLIBC_VERSION:-glibc 2.35}\"; exit 0; fi\n"
        "exit 1\n",
        encoding="utf-8",
    )
    (bin_dir / "ps").write_text(
        "#!/bin/sh\n"
        "printf '%s\\n' \"${FAKE_PS_LINES:-}\"\n",
        encoding="utf-8",
    )
    # A fake wheel/uv transaction must never discover the host user manager.
    (bin_dir / "systemctl").write_text(
        "#!/bin/sh\n"
        'printf "%s\\n" "$*" >> "$HOME/systemctl.calls"\n'
        'if [ "$*" = "--user show-environment" ]; then exit 1; fi\n'
        'echo "unexpected fake systemctl arguments: $*" >&2\n'
        "exit 97\n",
        encoding="utf-8",
    )
    real_hash = shutil.which("sha256sum") or shutil.which("shasum")
    assert real_hash, "a SHA-256 command is required to test the installer"
    hash_name = Path(real_hash).name
    hash_args = "-a 256 \"$@\"" if hash_name == "shasum" else "\"$@\""
    check_args = "-a 256 -c \"$3\"" if hash_name == "shasum" else "-c \"$3\""
    (bin_dir / "sha256sum").write_text(
        "#!/bin/sh\n"
        "if [ \"${1:-}\" = '--check' ]; then\n"
        f"  {real_hash} {check_args} >/dev/null 2>&1\n"
        "  exit $?\n"
        "fi\n"
        f"exec {real_hash} {hash_args}\n",
        encoding="utf-8",
    )
    (bin_dir / "uv").write_text(
        textwrap.dedent(
            """\
            #!/bin/sh
            set -eu
            if [ "${1:-}" = "venv" ]; then
              shift
              target=''
              for arg in "$@"; do target="$arg"; done
              mkdir -p "$target/bin"
              case "$target" in
                */dev/venv) [ -z "${FAKE_UV_FAIL_DEV_VENV:-}" ] || exit 75 ;;
              esac
              ln -s "$(command -v python3)" "$target/bin/python"
              exit 0
            fi
            if [ "${1:-}" = "pip" ] && [ "${2:-}" = "install" ]; then
              shift 2
              python_bin=''
              wheel=''
              editable=''
              while [ $# -gt 0 ]; do
                case "$1" in
                  --python) shift; python_bin="$1" ;;
                  -e|--editable) shift; editable="$1" ;;
                  *) wheel="$1" ;;
                esac
                shift
              done
              if [ -n "$editable" ]; then
                [ -z "${FAKE_UV_FAIL_EDITABLE:-}" ] || exit 73
                if [ -n "${FAKE_UV_DEV_LOG:-}" ]; then printf '%s\\n' "editable $editable" >> "$FAKE_UV_DEV_LOG"; fi
                version="$("$python_bin" - <<'PY'
            import re
            text = open('pyproject.toml', encoding='utf-8').read()
            match = re.search(r'^version\\s*=\\s*"([^"]+)"', text, re.M)
            print(match.group(1) if match else '')
            PY
            )"
              else
                version="$("$python_bin" - "$wheel" <<'PY'
            import email, sys, zipfile
            with zipfile.ZipFile(sys.argv[1]) as z:
                name = next(n for n in z.namelist() if n.endswith('/METADATA'))
                print(email.message_from_bytes(z.read(name))['Version'])
            PY
            )"
              fi
              if [ "${FAKE_UV_FAIL_VERSION:-}" = "$version" ]; then exit 73; fi
              cat > "$(dirname "$python_bin")/lfl" <<EOF
            #!/bin/sh
            case "\\${1:-}" in
              --version) printf 'llm-first-loop %s\\n' '$version' ;;
              check-install) printf '{"ok":true}\\n' ;;
              *) exit 0 ;;
            esac
            EOF
              chmod 755 "$(dirname "$python_bin")/lfl"
              exit 0
            fi
            if [ "${1:-}" = "pip" ] && [ "${2:-}" = "check" ]; then
              case "${4:-}" in
                */dev/venv/bin/python) [ -z "${FAKE_UV_FAIL_DEV_PIP_CHECK:-}" ] || exit 74 ;;
              esac
              exit 0
            fi
            echo "unexpected fake uv arguments: $*" >&2
            exit 2
            """
        ),
        encoding="utf-8",
    )
    for command in bin_dir.iterdir():
        command.chmod(0o755)
    return {
        "HOME": str(home),
        "TMPDIR": str(tmp),
        "PATH": f"{bin_dir}:{real_path}",
        "LFL_HOME": str(home / ".local" / "share" / "lfl"),
        "PYTHONNOUSERSITE": "1",
    }


def _run(script: Path, args: list[str], env: dict[str, str], **kwargs) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(script), *args],
        env={**os.environ, **env},
        text=True,
        capture_output=True,
        check=False,
        **kwargs,
    )


def _install(env: dict[str, str], wheel: Path, digest: str, **extra_env: str):
    return _run(
        INSTALLER,
        ["--candidate", str(wheel), "--expected-sha256", digest],
        {**env, **extra_env},
    )


def _without_uv_bootstrap_environment(
    env: dict[str, str], tmp_path: Path, *, bad_checksum: bool = False,
) -> dict[str, str]:
    bin_dir = Path(env["PATH"].split(":", 1)[0])
    uv_stub = bin_dir / "uv"
    archive_root = tmp_path / "uv-x86_64-unknown-linux-gnu"
    archive_root.mkdir()
    shutil.copy2(uv_stub, archive_root / "uv")
    archive = tmp_path / "uv-x86_64-unknown-linux-gnu.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(archive_root / "uv", arcname="uv-x86_64-unknown-linux-gnu/uv")
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    checksum = tmp_path / "uv.sha256"
    checksum.write_text(
        f"{'0' * 64 if bad_checksum else digest}  uv-x86_64-unknown-linux-gnu.tar.gz\n",
        encoding="ascii",
    )
    release_json = tmp_path / "uv-release.json"
    release_json.write_text(
        json.dumps(
            {
                "tag_name": "0.13.1",
                "assets": [
                    {
                        "name": "uv-x86_64-unknown-linux-gnu.tar.gz",
                        "browser_download_url": (
                            "https://github.com/astral-sh/uv/releases/download/0.13.1/"
                            "uv-x86_64-unknown-linux-gnu.tar.gz"
                        ),
                    },
                    {
                        "name": "uv-x86_64-unknown-linux-gnu.tar.gz.sha256",
                        "browser_download_url": (
                            "https://github.com/astral-sh/uv/releases/download/0.13.1/"
                            "uv-x86_64-unknown-linux-gnu.tar.gz.sha256"
                        ),
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    (bin_dir / "curl").write_text(
        "#!/bin/sh\n"
        "out=''\nwriteout=''\nurl=''\n"
        "while [ $# -gt 0 ]; do\n"
        "  case \"$1\" in\n"
        "    -o) shift; out=\"$1\" ;;\n"
        "    -w) shift; writeout=\"$1\" ;;\n"
        "    *) url=\"$1\" ;;\n"
        "  esac\n"
        "  shift\n"
        "done\n"
        "case \"$url\" in\n"
        "  https://api.github.com/repos/astral-sh/uv/releases/latest) cp \"$FAKE_UV_RELEASE_JSON\" \"$out\"; status=200 ;;\n"
        "  https://github.com/astral-sh/uv/releases/download/0.13.1/uv-x86_64-unknown-linux-gnu.tar.gz.sha256) cp \"$FAKE_UV_CHECKSUM\" \"$out\"; status=200 ;;\n"
        "  https://github.com/astral-sh/uv/releases/download/0.13.1/uv-x86_64-unknown-linux-gnu.tar.gz) cp \"$FAKE_UV_ARCHIVE\" \"$out\"; status=200 ;;\n"
        "  *) printf '%s\\n' '{\"message\":\"Not Found\"}' > \"$out\"; status=404 ;;\n"
        "esac\n"
        "if [ \"$writeout\" = '%{http_code}' ]; then printf '%s' \"$status\"; fi\n",
        encoding="utf-8",
    )
    (bin_dir / "curl").chmod(0o755)
    python_wrapper = bin_dir / "python3"
    python_wrapper.write_text(
        "#!/bin/sh\nexec " + shlex.quote(sys.executable) + " \"$@\"\n",
        encoding="utf-8",
    )
    python_wrapper.chmod(0o755)
    uv_stub.unlink()
    return {
        **env,
        "PATH": f"{bin_dir}:/usr/bin:/bin",
        "FAKE_UV_RELEASE_JSON": str(release_json),
        "FAKE_UV_CHECKSUM": str(checksum),
        "FAKE_UV_ARCHIVE": str(archive),
    }


def test_linux_installer_and_uninstaller_have_valid_shell_syntax() -> None:
    for script in (INSTALLER, UNINSTALLER):
        result = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
        assert result.returncode == 0, result.stderr


def test_help_is_available_without_linux_or_network() -> None:
    result = subprocess.run(["bash", str(INSTALLER), "--help"], capture_output=True, text=True)
    assert result.returncode == 0
    assert "--candidate" in result.stdout
    assert "--rollback" in result.stdout


def test_installer_fails_closed_when_no_published_release_exists(linux_shell: dict[str, str]) -> None:
    result = _run(INSTALLER, [], linux_shell)
    assert result.returncode != 0
    assert "no published stable release exists" in result.stderr
    assert not Path(linux_shell["LFL_HOME"]).exists()
    assert not (Path(linux_shell["HOME"]) / ".local/bin/lfl").exists()
    assert not list(Path(linux_shell["TMPDIR"]).glob("lfl-linux-install.*"))


def test_bad_candidate_digest_is_rejected_before_any_install_state(linux_shell: dict[str, str], tmp_path: Path) -> None:
    wheel = tmp_path / "llm_first_loop-0.6.31-py3-none-any.whl"
    _wheel(wheel, "0.6.31")
    result = _install(linux_shell, wheel, "0" * 64)
    assert result.returncode != 0
    assert "SHA-256 mismatch" in result.stderr
    assert not Path(linux_shell["LFL_HOME"]).exists()
    assert not (Path(linux_shell["HOME"]) / ".local/bin/lfl").exists()


def test_missing_uv_is_bootstrapped_from_official_release_with_verified_checksum(
    linux_shell: dict[str, str], tmp_path: Path,
) -> None:
    wheel = tmp_path / "llm_first_loop-0.6.31-py3-none-any.whl"
    digest = _wheel(wheel, "0.6.31")
    env = _without_uv_bootstrap_environment(linux_shell, tmp_path)

    result = _install(env, wheel, digest)

    assert result.returncode == 0, result.stderr
    root = Path(env["LFL_HOME"])
    assert (root / ".tools/uv").is_file()
    assert os.access(root / ".tools/uv", os.X_OK)
    assert (root / ".LFL-active-version").read_text(encoding="ascii").strip() == "0.6.31"
    assert not (root / ".linux-install.lock").exists()


def test_missing_uv_checksum_mismatch_fails_before_switch(linux_shell: dict[str, str], tmp_path: Path) -> None:
    wheel = tmp_path / "llm_first_loop-0.6.31-py3-none-any.whl"
    digest = _wheel(wheel, "0.6.31")
    env = _without_uv_bootstrap_environment(linux_shell, tmp_path, bad_checksum=True)

    result = _install(env, wheel, digest)

    root = Path(env["LFL_HOME"])
    assert result.returncode != 0
    assert "uv archive checksum mismatch" in result.stderr
    assert not (root / ".LFL-active-version").exists()
    assert not (root / "releases/LFL-0.6.31").exists()
    assert not (root / ".linux-install.lock").exists()


def test_unsupported_architecture_is_rejected_without_mutation(linux_shell: dict[str, str]) -> None:
    result = _run(INSTALLER, [], {**linux_shell, "FAKE_UNAME_M": "armv7l"})
    assert result.returncode != 0
    assert "unsupported CPU architecture" in result.stderr
    assert not Path(linux_shell["LFL_HOME"]).exists()


def test_musl_or_unknown_libc_is_rejected_without_mutation(linux_shell: dict[str, str]) -> None:
    result = _run(INSTALLER, [], {**linux_shell, "FAKE_GLIBC_VERSION": "musl libc"})
    assert result.returncode != 0
    assert "supports glibc-based Linux" in result.stderr
    assert not Path(linux_shell["LFL_HOME"]).exists()


@pytest.mark.skipif(
    env_channel.nested_sandbox_exec(),
    reason="环境受限：安装脚本 spawn 子进程链在嵌套 sandbox-exec 通道受限【RED-10】",
)
def test_install_upgrade_rollback_failed_upgrade_and_uninstall_preserve_user_data(
    linux_shell: dict[str, str], tmp_path: Path,
) -> None:
    env = linux_shell
    root = Path(env["LFL_HOME"])
    home = Path(env["HOME"])
    wheel31 = tmp_path / "llm_first_loop-0.6.31-py3-none-any.whl"
    wheel32 = tmp_path / "llm_first_loop-0.6.32-py3-none-any.whl"
    wheel33 = tmp_path / "llm_first_loop-0.6.33-py3-none-any.whl"
    sha31, sha32, sha33 = _wheel(wheel31, "0.6.31"), _wheel(wheel32, "0.6.32"), _wheel(wheel33, "0.6.33")

    first = _install(env, wheel31, sha31)
    assert first.returncode == 0, first.stderr
    assert "systemd --user manager unavailable; skipping user units" in first.stdout
    assert (home / "systemctl.calls").read_text().splitlines() == ["--user show-environment"]
    active = root / ".LFL-active-version"
    previous = root / ".LFL-previous-version"
    launcher = home / ".local/bin/lfl"
    assert active.read_text().strip() == "0.6.31"
    assert not previous.exists()
    assert subprocess.run([str(launcher), "--version"], env={**os.environ, **env}, text=True, capture_output=True).stdout.strip() == "llm-first-loop 0.6.31"

    busy = _install(
        env, wheel32, sha32,
        FAKE_PS_LINES=f"4242 {root}/releases/LFL-0.6.31/venv/bin/python -m llm_loop.web",
    )
    assert busy.returncode != 0
    assert "process is still running" in busy.stderr
    assert active.read_text().strip() == "0.6.31"
    assert not (root / "releases/LFL-0.6.32").exists()

    second = _install(env, wheel32, sha32)
    assert second.returncode == 0, second.stderr
    assert active.read_text().strip() == "0.6.32"
    assert previous.read_text().strip() == "0.6.31"
    assert (root / "releases/LFL-0.6.31/venv/bin/lfl").is_file()

    failed = _install(env, wheel33, sha33, FAKE_UV_FAIL_VERSION="0.6.33")
    assert failed.returncode != 0
    assert active.read_text().strip() == "0.6.32"
    assert previous.read_text().strip() == "0.6.31"
    assert not (root / "releases/LFL-0.6.33").exists()
    assert not (root / ".linux-install.lock").exists()

    # Rollback must remain available even when the active release is broken.
    (root / "releases/LFL-0.6.32/venv/bin/lfl").unlink()
    rollback = _run(INSTALLER, ["--rollback"], env)
    assert rollback.returncode == 0, rollback.stderr
    assert active.read_text().strip() == "0.6.31"
    assert previous.read_text().strip() == "0.6.32"
    assert subprocess.run([str(launcher), "--version"], env={**os.environ, **env}, text=True, capture_output=True).stdout.strip() == "llm-first-loop 0.6.31"

    config = root / ".env"
    data_file = root / "data/session.jsonl"
    method_file = root / "data/methods/example.json"
    config.write_text("LLM_MODEL=test-model\n", encoding="utf-8")
    data_file.parent.mkdir(parents=True, exist_ok=True)
    data_file.write_text('{"session":"keep"}\n', encoding="utf-8")
    method_file.parent.mkdir(parents=True, exist_ok=True)
    method_file.write_text('{"method":"keep"}\n', encoding="utf-8")

    busy_uninstall = _run(
        UNINSTALLER, ["--yes"],
        {**env, "FAKE_PS_LINES": f"4242 {root}/releases/LFL-0.6.31/venv/bin/python -m llm_loop.web"},
    )
    assert busy_uninstall.returncode != 0
    assert "process is still running" in busy_uninstall.stderr
    assert active.read_text().strip() == "0.6.31"
    assert config.exists() and data_file.exists() and method_file.exists()

    removed = _run(UNINSTALLER, ["--yes"], env)
    assert removed.returncode == 0, removed.stderr
    assert not launcher.exists()
    assert not (root / "releases").exists()
    assert not active.exists() and not previous.exists()
    assert config.read_text(encoding="utf-8") == "LLM_MODEL=test-model\n"
    assert data_file.read_text(encoding="utf-8") == '{"session":"keep"}\n'
    assert method_file.read_text(encoding="utf-8") == '{"method":"keep"}\n'



@pytest.mark.skipif(
    env_channel.nested_sandbox_exec(),
    reason="环境受限：安装脚本 spawn 子进程链在嵌套 sandbox-exec 通道受限【RED-11】",
)
def test_active_pointer_write_failure_restores_both_version_pointers(
    linux_shell: dict[str, str], tmp_path: Path,
) -> None:
    env = linux_shell
    root = Path(env["LFL_HOME"])
    wheel30 = tmp_path / "llm_first_loop-0.6.30-py3-none-any.whl"
    wheel31 = tmp_path / "llm_first_loop-0.6.31-py3-none-any.whl"
    wheel32 = tmp_path / "llm_first_loop-0.6.32-py3-none-any.whl"
    sha30, sha31, sha32 = _wheel(wheel30, "0.6.30"), _wheel(wheel31, "0.6.31"), _wheel(wheel32, "0.6.32")

    first = _install(env, wheel30, sha30)
    assert first.returncode == 0, first.stderr
    second = _install(env, wheel31, sha31)
    assert second.returncode == 0, second.stderr

    active = root / ".LFL-active-version"
    previous = root / ".LFL-previous-version"
    assert active.read_text(encoding="ascii").strip() == "0.6.31"
    assert previous.read_text(encoding="ascii").strip() == "0.6.30"

    # Fail once immediately before the active pointer's atomic replace.
    real_python = shutil.which("python3")
    assert real_python is not None
    bin_dir = Path(env["PATH"].split(":", 1)[0])
    fail_once = tmp_path / "fail-active-pointer-once"
    python_wrapper = bin_dir / "python3"
    python_wrapper.write_text(
        "#!/bin/sh\n"
        "if [ -n \"${FAIL_ACTIVE_POINTER_ONCE:-}\" ] && [ \"${1:-}\" = '-' ] && [ \"$#\" -ge 4 ] && [ \"${3:-}\" = \"$LFL_HOME/.LFL-active-version\" ] && [ ! -e \"$FAIL_ACTIVE_POINTER_ONCE\" ]; then\n"
        "  : > \"$FAIL_ACTIVE_POINTER_ONCE\"\n"
        "  cat >/dev/null\n"
        "  printf '%s\\n' 'injected active pointer write failure' >&2\n"
        "  exit 91\n"
        "fi\n"
        f"exec {shlex.quote(real_python)} \"$@\"\n",
        encoding="utf-8",
    )
    python_wrapper.chmod(0o755)
    failed = _install(env, wheel32, sha32, FAIL_ACTIVE_POINTER_ONCE=str(fail_once))

    assert failed.returncode != 0
    assert "injected active pointer write failure" in failed.stderr
    assert active.read_text(encoding="ascii").strip() == "0.6.31"
    assert previous.read_text(encoding="ascii").strip() == "0.6.30"
    # The fully built but inactive release may remain available for a retry.
    assert (root / "releases/LFL-0.6.32").is_dir()
    assert not (root / "releases/LFL-0.6.32/.installer-incomplete").exists()
    assert not (root / ".linux-install.lock").exists()

def test_uninstaller_refuses_unmanaged_launcher_without_deleting_data(linux_shell: dict[str, str]) -> None:
    env = linux_shell
    root = Path(env["LFL_HOME"])
    root.mkdir(parents=True)
    config = root / ".env"
    config.write_text("preserve=yes\n", encoding="utf-8")
    launcher = Path(env["HOME"]) / ".local/bin/lfl"
    launcher.parent.mkdir(parents=True)
    launcher.write_text("#!/bin/sh\necho unrelated\n", encoding="utf-8")
    result = _run(UNINSTALLER, ["--yes"], env)
    assert result.returncode != 0
    assert "unmanaged launcher" in result.stderr
    assert config.read_text(encoding="utf-8") == "preserve=yes\n"
    assert launcher.exists()


def test_github_release_checksums_have_bare_asset_names_consumable_by_installer(tmp_path: Path) -> None:
    """Actual release.yml checksum step must match the public installer's exact wheel-name check.

    v0.6.33 generated ``dist/wheel.whl`` in SHA256SUMS; published assets instead
    expose ``wheel.whl`` at the release root. A local-wheel-only smoke missed it.
    """
    import re

    workflow = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    expected_prefix = "run: cd dist && sha256sum * > SHA256SUMS && sha256sum --check SHA256SUMS"
    matching = [line.strip() for line in workflow.splitlines() if line.strip().startswith("run: cd dist && sha256sum")]
    assert matching == [expected_prefix], "release checksums must use names relative to the download directory"
    assert "match.group(2) == sys.argv[2]" in INSTALLER.read_text(encoding="utf-8"), "installer parser contract changed"

    dist = tmp_path / "dist"
    dist.mkdir()
    wheel = dist / "llm_first_loop-0.6.34-py3-none-any.whl"
    wheel.write_bytes(b"stable-public-release-wheel-fixture")
    (dist / "install_linux.sh").write_text("#!/bin/sh\n", encoding="utf-8")
    workflow_command = matching[0].removeprefix("run: ")
    if shutil.which("sha256sum") is None:
        assert shutil.which("shasum") is not None, "a SHA-256 utility is required for the contract check"
        workflow_command = workflow_command.replace("sha256sum", "shasum -a 256")
    completed = subprocess.run(["bash", "-c", workflow_command], cwd=tmp_path, capture_output=True, text=True)
    assert completed.returncode == 0, completed.stderr
    manifest = (dist / "SHA256SUMS").read_text(encoding="utf-8")
    entries = [re.fullmatch(r"([0-9a-fA-F]{64})\s+\*?(.+?)\s*", line) for line in manifest.splitlines()]
    assert entries and all(entries)
    items = [(entry.group(2), entry.group(1).lower()) for entry in entries if entry is not None]
    assert len([digest for name, digest in items if name == wheel.name]) == 1
    assert dict(items)[wheel.name] == hashlib.sha256(wheel.read_bytes()).hexdigest()
    assert all("/" not in name and "\\" not in name for name, _ in items)

    # softprops/action-gh-release accepts dotfiles in dist/* (observed:
    # Draft v0.6.33 contained a spurious 1-byte default.gitignore absent from
    # SHA256SUMS). Whitelist exactly the required release assets instead.
    assert "          files: |\n" in workflow
    block_lines = workflow.split("          files: |\n", 1)[1].splitlines()
    # files: 块之后自 04ff8664d 起还有「正文状态块」步骤：只取紧随其后的
    # 连续 dist/ 资产行（遇首个非 dist/ 行即止），不得把块外步骤吞进来。
    assets: list[str] = []
    for line in block_lines:
        stripped = line.strip()
        if not stripped.startswith("dist/"):
            break
        assets.append(stripped)
    assert assets, "release.yml files: 块应至少列出一项资产"
    assert set(assets) == {
        "dist/llm_first_loop-*.whl",
        "dist/llm_first_loop-*.tar.gz",
        "dist/install_linux.sh",
        "dist/uninstall_linux.sh",
        "dist/installation-smoke.json",
        "dist/linux-installer-smoke.json",
        "dist/SHA256SUMS",
        "dist/release-artifacts-manifest.json",
    }, "Release asset scope must exclude hidden/unchecksummed files"


def test_github_ci_runs_linux_installer_on_native_x86_64_and_aarch64() -> None:
    """An x86-only CI result must never be presented as ARM64 native coverage."""
    workflow = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    linux_job = workflow.split("  linux-installer:\n", 1)[1].split("\n  nightly-real:\n", 1)[0]
    assert "      fail-fast: false\n" in linux_job
    assert "          - os: ubuntu-24.04\n            arch: x86_64\n" in linux_job
    assert "          - os: ubuntu-24.04-arm\n            arch: aarch64\n" in linux_job
    assert "    runs-on: ${{ matrix.os }}\n" in linux_job
    assert 'test "$(uname -m)" = "${{ matrix.arch }}"' in linux_job
    assert "getconf GNU_LIBC_VERSION | grep -q '^glibc '" in linux_job
    assert "python scripts/verify_linux_installer.py --wheel dist/*.whl --report dist/linux-installer-smoke.json" in linux_job
    assert "name: linux-installer-smoke-${{ matrix.arch }}" in linux_job


def test_httpx_socks_extra_is_declared_and_locked() -> None:
    """Deepin socks5 代理冷启动事故回归（2026-11-08）：wheel 必须随包携带 socksio。

    根因：用户级 systemd 环境携带 ``all_proxy=socks5://127.0.0.1:7890`` 时，
    ``httpx.Client(trust_env=True)`` 初始化需要 socksio；wheel 0.6.40 未携带
    导致 ImportError、Web 冷启动失败。正式修复是把依赖声明为
    ``httpx[socks]>=0.27``——安装器 ``uv pip install <wheel>`` 按 wheel
    METADATA 的 ``Requires-Dist`` 解析 extras，从而装上 socksio。
    红线：不改全局 trust_env、不禁用代理、不加永久 systemd UnsetEnvironment。
    """
    import re

    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert '"httpx[socks]>=0.27"' in pyproject, (
        "dependency must declare the socks extra so socksio ships in the wheel graph"
    )
    lock = (ROOT / "uv.lock").read_text(encoding="utf-8")
    assert re.search(r'^name = "socksio"$', lock, re.MULTILINE), (
        "uv.lock must pin socksio (the httpx socks extra implementation)"
    )
    # 锁的项目 requires-dist 段必须精确携带 extras + 原下限（不漂移）。
    assert '{ name = "httpx", extras = ["socks"], specifier = ">=0.27" }' in lock, (
        "the locked project requires-dist edge must carry the socks extra with the >=0.27 floor"
    )


def test_built_wheel_metadata_requires_socks_extra(tmp_path: Path) -> None:
    """真实构建管线下 wheel METADATA 必须声明 httpx[socks] 且版本与 pyproject 一致。

    这是安装链的单一权威证据：``install_linux.sh`` 的
    ``uv pip install <wheel>`` 按 METADATA 的 Requires-Dist 解析 extras；
    若构建产物丢了 ``[socks]``，Deepin socks5 代理冷启动事故将复发。
    Version 一致性防的是"发布候选 bump 后忘改 uv.lock / 构建出旧版本 wheel
    混淆现有 release"（2026-11-08 版本纪律：不能用同版本号 wheel 覆盖生产
    release，否则无法安全安装/回滚）。构建输出到 tmp_path，不触碰 dist/。
    """
    import email
    import tomllib
    import zipfile

    with (ROOT / "pyproject.toml").open("rb") as handle:
        project_version = tomllib.load(handle)["project"]["version"]

    completed = subprocess.run(
        ["uv", "build", "--wheel", "--out-dir", str(tmp_path)],
        cwd=ROOT, capture_output=True, text=True, timeout=600,
    )
    assert completed.returncode == 0, completed.stderr[-2000:]
    wheels = sorted(tmp_path.glob("llm_first_loop-*.whl"))
    assert len(wheels) == 1, f"expected exactly one built wheel, got {wheels}"
    # wheel 文件名内嵌版本必须就是项目版本（安装器按
    # llm_first_loop-<version>-py3-none-any.whl 定位资产）。
    assert wheels[0].name == f"llm_first_loop-{project_version}-py3-none-any.whl", (
        f"built wheel filename {wheels[0].name} does not match pyproject "
        f"version {project_version}"
    )
    with zipfile.ZipFile(wheels[0]) as archive:
        names = [n for n in archive.namelist() if n.endswith(".dist-info/METADATA")]
        assert len(names) == 1
        metadata = email.message_from_bytes(archive.read(names[0]))
    assert metadata.get("Name") == "llm-first-loop"
    assert metadata.get("Version") == project_version, (
        f"built wheel METADATA Version {metadata.get('Version')!r} does not "
        f"match pyproject project version {project_version!r}"
    )
    requires = metadata.get_all("Requires-Dist") or []
    assert "httpx[socks]>=0.27" in requires, (
        "built wheel METADATA must carry the socks extra requirement"
    )


# ---------------------------------------------------------------------------
# 弱网可靠性契约（P0，2026-12-05）
#
# 背景：install_linux.sh 六处 curl 硬编码 --max-time 30/120/600，弱网下大文件
# 传输被总时长上限腰斩、失败后重跑从零开始、uv 依赖下载同样受默认短超时限制。
# 契约：
#   * 连接 120s；API 元数据 300s；校验文件 600s；wheel/uv 大文件默认不限总时长(0)
#   * 300s 无有效传输（--speed-limit 1 --speed-time 300）才判停滞并重试
#   * 默认 10 次有界退避重试；永久 404 不重试
#   * 大文件断点续传（-C -）；服务器不支持 Range 时删除分片安全重下
#   * 跨运行保留按官方摘要绑定的私有缓存（0700，拒符号链接/非本人属主/硬链接）
#   * 摘要不符拒绝安装且不切换活动版本；回滚保持纯离线
#   * 全部策略参数可用环境变量覆盖，非法值在任何变更前 fail-closed
#   * uv 同步放宽 UV_HTTP_TIMEOUT/UV_HTTP_RETRIES，且不覆盖用户显式配置
# ---------------------------------------------------------------------------

_CURL_STUB = textwrap.dedent(
    """\
    #!/bin/sh
    # Fake curl for weak-network contract tests: records every invocation and
    # simulates slow links, mid-transfer drops, servers without Range support
    # and permanent HTTP failures.
    if [ -n "${FAKE_CURL_LOG:-}" ]; then
      printf '%s\\n' "$*" >> "$FAKE_CURL_LOG"
    fi
    out=''
    writeout=''
    url=''
    resume=0
    while [ $# -gt 0 ]; do
      case "$1" in
        -o) shift; out="$1" ;;
        -w) shift; writeout="$1" ;;
        -C) shift; resume=1 ;;
        --max-time|--speed-time|--speed-limit|--connect-timeout|--retry|--retry-delay) shift ;;
        --proto|--proto-redir) shift ;;
        -f|-L|-s|-S|-#|--progress-bar|--retry-connrefused|--tlsv1.2) ;;
        *) url="$1" ;;
      esac
      shift
    done
    [ -n "$out" ] || out=/dev/null
    status=200
    case "$url" in
      *api.github.com/repos/deyi2026/llm-first-loop/releases/latest*|*api.github.com/repos/deyi2026/llm-first-loop/releases/tags/*)
        api_status="${FAKE_RELEASE_API_STATUS:-200}"
        if [ -n "${FAKE_RELEASE_API_SEQ:-}" ]; then
          api_calls=0
          if [ -f "${FAKE_RELEASE_API_SEQ_FILE:-/nonexistent}" ]; then api_calls="$(cat "$FAKE_RELEASE_API_SEQ_FILE")"; fi
          api_calls=$((api_calls + 1))
          printf '%s' "$api_calls" > "$FAKE_RELEASE_API_SEQ_FILE"
          api_status="$(printf '%s' "$FAKE_RELEASE_API_SEQ" | cut -d, -f"$api_calls")"
          [ -n "$api_status" ] || api_status=200
        fi
        if [ "$api_status" != "200" ]; then
          printf '%s\\n' '{"message":"Not Found"}' > "$out"
          status="$api_status"
        else
          cp "$FAKE_RELEASE_JSON" "$out"
        fi
        ;;
      *SHA256SUMS)
        cp "$FAKE_RELEASE_SUMS" "$out"
        ;;
      *llm_first_loop-*.whl)
        if [ -n "${FAKE_WHEEL_SLOW:-}" ]; then sleep "$FAKE_WHEEL_SLOW"; fi
        if [ -n "${FAKE_WHEEL_FAIL_ONCE:-}" ] && [ ! -e "$FAKE_WHEEL_FAIL_ONCE" ]; then
          : > "$FAKE_WHEEL_FAIL_ONCE"
          head -c 12 "$FAKE_WHEEL" > "$out"
          printf '%s\\n' 'curl: (18) transfer closed with outstanding read data remaining' >&2
          exit 18
        fi
        if [ -n "${FAKE_WHEEL_FAIL_ALWAYS:-}" ]; then
          head -c 12 "$FAKE_WHEEL" > "$out"
          printf '%s\\n' 'curl: (56) recv failure: Connection reset by peer' >&2
          exit 56
        fi
        if [ -n "${FAKE_WHEEL_NO_RANGE:-}" ] && [ "$resume" = "1" ] && [ -s "$out" ]; then
          printf '%s\\n' 'curl: (33) HTTP server does not seem to support byte ranges' >&2
          exit 33
        fi
        if [ "$resume" = "1" ] && [ -s "$out" ]; then
          if [ -n "${FAKE_WHEEL_416_IF_COMPLETE:-}" ] && [ "$(wc -c < "$out")" -ge "$(wc -c < "$FAKE_WHEEL")" ]; then
            status=416
          else
            tail -c +13 "$FAKE_WHEEL" >> "$out"
            status=206
          fi
        else
          cp "$FAKE_WHEEL" "$out"
        fi
        ;;
      *api.github.com/repos/astral-sh/uv/releases/latest*)
        cp "$FAKE_UV_RELEASE_JSON" "$out"
        ;;
      *uv-x86_64-unknown-linux-gnu.tar.gz.sha256)
        cp "$FAKE_UV_CHECKSUM" "$out"
        ;;
      *uv-x86_64-unknown-linux-gnu.tar.gz)
        cp "$FAKE_UV_ARCHIVE" "$out"
        ;;
      *)
        printf '%s\\n' '{"message":"Not Found"}' > "$out"
        status=404
        ;;
    esac
    if [ "$writeout" = '%{http_code}' ]; then printf '%s' "$status"; fi
    exit 0
    """
)


def _weak_network_environment(
    env: dict[str, str],
    tmp_path: Path,
    *,
    version: str = "0.6.40",
    sums_digest: str | None = None,
) -> dict[str, str]:
    """Publish a fake official release and install a weak-network aware curl stub."""
    bin_dir = Path(env["PATH"].split(":", 1)[0])
    assets = tmp_path / "assets"
    assets.mkdir(exist_ok=True)
    wheel = assets / f"llm_first_loop-{version}-py3-none-any.whl"
    digest = _wheel(wheel, version)
    sums = assets / "SHA256SUMS"
    sums.write_text(f"{sums_digest or digest}  {wheel.name}\n", encoding="ascii")
    base = f"https://github.com/deyi2026/llm-first-loop/releases/download/v{version}/"
    release_json = assets / "release.json"
    release_json.write_text(
        json.dumps(
            {
                "tag_name": f"v{version}",
                "draft": False,
                "prerelease": False,
                "assets": [
                    {"name": wheel.name, "browser_download_url": base + wheel.name},
                    {"name": "SHA256SUMS", "browser_download_url": base + "SHA256SUMS"},
                ],
            }
        ),
        encoding="utf-8",
    )
    (bin_dir / "curl").write_text(_CURL_STUB, encoding="utf-8")
    (bin_dir / "curl").chmod(0o755)

    # The full install path runs python3 many times; pin it to the test
    # interpreter so a nested sandbox cannot fall back to the xcode-select shim.
    python_wrapper = bin_dir / "python3"
    python_wrapper.write_text(
        "#!/bin/sh\nexec " + shlex.quote(sys.executable) + ' "$@"\n',
        encoding="utf-8",
    )
    python_wrapper.chmod(0o755)

    uv_stub = bin_dir / "uv"
    uv_stub.write_text(
        "#!/bin/sh\n"
        'if [ -n "${FAKE_UV_ENV_LOG:-}" ]; then env | grep "^UV_HTTP_" >> "$FAKE_UV_ENV_LOG" || true; fi\n'
        + uv_stub.read_text(encoding="utf-8").split("\n", 1)[1],
        encoding="utf-8",
    )
    uv_stub.chmod(0o755)

    return {
        **env,
        "FAKE_CURL_LOG": str(tmp_path / "curl.log"),
        "FAKE_UV_ENV_LOG": str(tmp_path / "uv-env.log"),
        "FAKE_RELEASE_JSON": str(release_json),
        "FAKE_RELEASE_SUMS": str(sums),
        "FAKE_RELEASE_API_SEQ_FILE": str(tmp_path / "api-seq.state"),
        "FAKE_WHEEL": str(wheel),
        "LFL_INSTALL_RETRY_DELAY": "0",
    }


def _curl_calls(log: Path) -> list[str]:
    if not log.exists():
        return []
    return [line for line in log.read_text(encoding="utf-8").splitlines() if line.strip()]


def _calls_for(calls: list[str], needle: str) -> list[str]:
    return [call for call in calls if needle in call]


def _seed_active_release(env: dict[str, str], tmp_path: Path, version: str = "0.6.39") -> None:
    wheel = tmp_path / f"llm_first_loop-{version}-py3-none-any.whl"
    digest = _wheel(wheel, version)
    result = _install(env, wheel, digest)
    assert result.returncode == 0, result.stderr


def test_release_download_uses_weak_network_transfer_policy(linux_shell: dict[str, str], tmp_path: Path) -> None:
    env = _weak_network_environment(linux_shell, tmp_path)
    result = _run(INSTALLER, [], {**env, "LFL_INSTALL_CACHE_DIR": str(tmp_path / "cache")})

    assert result.returncode == 0, result.stderr
    calls = _curl_calls(Path(env["FAKE_CURL_LOG"]))
    api = _calls_for(calls, "releases/latest")
    sums = _calls_for(calls, "SHA256SUMS")
    wheel = _calls_for(calls, ".whl")
    assert api and sums and wheel, calls
    assert "--connect-timeout 120" in api[0]
    assert "--max-time 300" in api[0], "release metadata must use the API budget, not 30s"
    assert "--connect-timeout 120" in sums[0]
    assert "--max-time 600" in sums[0]
    assert "--connect-timeout 120" in wheel[0]
    assert "--max-time 0" in wheel[0], "large assets must not be capped by a total-time budget"
    assert "--speed-limit 1" in wheel[0]
    assert "--speed-time 300" in wheel[0], "only 300s without effective transfer may abort"
    assert "--progress-bar" in wheel[0] or " -#" in wheel[0], "slow transfers must show progress"
    assert (Path(env["LFL_HOME"]) / ".LFL-active-version").read_text(encoding="ascii").strip() == "0.6.40"


def test_slow_transfer_is_waited_out_instead_of_aborted(linux_shell: dict[str, str], tmp_path: Path) -> None:
    env = _weak_network_environment(linux_shell, tmp_path)
    result = _run(
        INSTALLER, [],
        {**env, "FAKE_WHEEL_SLOW": "1", "LFL_INSTALL_CACHE_DIR": str(tmp_path / "cache")},
    )

    assert result.returncode == 0, result.stderr
    wheel = _calls_for(_curl_calls(Path(env["FAKE_CURL_LOG"])), ".whl")
    assert wheel and "--max-time 0" in wheel[0]


def test_interrupted_transfer_resumes_with_range_request(linux_shell: dict[str, str], tmp_path: Path) -> None:
    env = _weak_network_environment(linux_shell, tmp_path)
    result = _run(
        INSTALLER, [],
        {
            **env,
            "FAKE_WHEEL_FAIL_ONCE": str(tmp_path / "fail-once"),
            "LFL_INSTALL_CACHE_DIR": str(tmp_path / "cache"),
        },
    )

    assert result.returncode == 0, result.stderr
    wheel = _calls_for(_curl_calls(Path(env["FAKE_CURL_LOG"])), ".whl")
    assert len(wheel) >= 2, "an interrupted transfer must be retried"
    assert "-C -" in wheel[-1], "the retry must resume instead of restarting"
    assert (Path(env["LFL_HOME"]) / ".LFL-active-version").read_text(encoding="ascii").strip() == "0.6.40"


def test_partial_download_is_resumed_across_runs(linux_shell: dict[str, str], tmp_path: Path) -> None:
    env = _weak_network_environment(linux_shell, tmp_path)
    cache = tmp_path / "cache"
    first = _run(
        INSTALLER, [],
        {
            **env,
            "FAKE_WHEEL_FAIL_ALWAYS": "1",
            "LFL_INSTALL_RETRIES": "1",
            "LFL_INSTALL_CACHE_DIR": str(cache),
        },
    )
    assert first.returncode != 0
    assert not (Path(env["LFL_HOME"]) / ".LFL-active-version").exists()
    assert list(cache.glob("*.part*")), "an interrupted transfer must leave a resumable partial file"

    second = _run(INSTALLER, [], {**env, "LFL_INSTALL_CACHE_DIR": str(cache)})
    assert second.returncode == 0, second.stderr
    wheel = _calls_for(_curl_calls(Path(env["FAKE_CURL_LOG"])), ".whl")
    assert "-C -" in wheel[-1], "a later run must resume the retained partial file"


def test_verified_download_is_reused_from_cache_without_new_request(
    linux_shell: dict[str, str], tmp_path: Path,
) -> None:
    env = _weak_network_environment(linux_shell, tmp_path)
    cache = tmp_path / "cache"
    first = _run(INSTALLER, [], {**env, "LFL_INSTALL_CACHE_DIR": str(cache)})
    assert first.returncode == 0, first.stderr

    log = Path(env["FAKE_CURL_LOG"])
    log.write_text("", encoding="utf-8")
    second = _run(INSTALLER, [], {**env, "LFL_INSTALL_CACHE_DIR": str(cache)})
    assert second.returncode == 0, second.stderr
    calls = _curl_calls(log)
    assert not _calls_for(calls, ".whl"), "a digest-verified cache entry must not be downloaded again"
    assert _calls_for(calls, "releases/latest"), "release metadata is still resolved"


def test_tampered_cache_entry_is_not_reused(linux_shell: dict[str, str], tmp_path: Path) -> None:
    env = _weak_network_environment(linux_shell, tmp_path)
    cache = tmp_path / "cache"
    assert _run(INSTALLER, [], {**env, "LFL_INSTALL_CACHE_DIR": str(cache)}).returncode == 0

    entries = [path for path in cache.iterdir() if path.is_file() and ".part" not in path.name]
    assert entries, "a completed download must be published into the digest-bound cache"
    for entry in entries:
        entry.write_bytes(b"tampered")

    log = Path(env["FAKE_CURL_LOG"])
    log.write_text("", encoding="utf-8")
    second = _run(INSTALLER, [], {**env, "LFL_INSTALL_CACHE_DIR": str(cache)})
    assert second.returncode == 0, second.stderr
    assert _calls_for(_curl_calls(log), ".whl"), "a tampered cache entry must be re-downloaded"


def test_symlinked_download_cache_is_refused(linux_shell: dict[str, str], tmp_path: Path) -> None:
    env = _weak_network_environment(linux_shell, tmp_path)
    real = tmp_path / "real-cache"
    real.mkdir()
    link = tmp_path / "cache-link"
    link.symlink_to(real)

    result = _run(INSTALLER, [], {**env, "LFL_INSTALL_CACHE_DIR": str(link)})
    assert result.returncode != 0
    assert "cache" in result.stderr.lower()
    assert not (Path(env["LFL_HOME"]) / ".LFL-active-version").exists()


def test_server_without_range_support_triggers_safe_full_redownload(
    linux_shell: dict[str, str], tmp_path: Path,
) -> None:
    env = _weak_network_environment(linux_shell, tmp_path)
    result = _run(
        INSTALLER, [],
        {
            **env,
            "FAKE_WHEEL_FAIL_ONCE": str(tmp_path / "fail-once"),
            "FAKE_WHEEL_NO_RANGE": "1",
            "LFL_INSTALL_CACHE_DIR": str(tmp_path / "cache"),
        },
    )

    assert result.returncode == 0, result.stderr
    wheel = _calls_for(_curl_calls(Path(env["FAKE_CURL_LOG"])), ".whl")
    assert len(wheel) >= 3, wheel
    assert any("-C -" in call for call in wheel), "the partial file must first be resumed"
    assert "-C -" not in wheel[-1], "a server without Range support must fall back to a full download"


def test_permanent_404_is_not_retried_and_leaves_no_state(linux_shell: dict[str, str], tmp_path: Path) -> None:
    env = _weak_network_environment(linux_shell, tmp_path)
    result = _run(
        INSTALLER, [],
        {
            **env,
            "FAKE_RELEASE_API_STATUS": "404",
            "LFL_INSTALL_CACHE_DIR": str(tmp_path / "cache"),
        },
    )

    assert result.returncode != 0
    assert "no published stable release exists" in result.stderr
    api = _calls_for(_curl_calls(Path(env["FAKE_CURL_LOG"])), "releases/latest")
    assert len(api) == 1, "a permanent 404 must not be retried"
    assert "--max-time 300" in api[0], "the API budget must apply to the failing request too"
    assert not Path(env["LFL_HOME"]).exists()
    assert not list(Path(env["TMPDIR"]).glob("lfl-linux-install.*"))


def test_digest_mismatch_refuses_install_and_keeps_active_version(
    linux_shell: dict[str, str], tmp_path: Path,
) -> None:
    env = _weak_network_environment(linux_shell, tmp_path, sums_digest="0" * 64)
    root = Path(env["LFL_HOME"])
    _seed_active_release(env, tmp_path)

    result = _run(INSTALLER, [], {**env, "LFL_INSTALL_CACHE_DIR": str(tmp_path / "cache")})
    assert result.returncode != 0
    assert "mismatch" in result.stderr
    assert (root / ".LFL-active-version").read_text(encoding="ascii").strip() == "0.6.39"
    assert not (root / "releases/LFL-0.6.40").exists()
    assert not (root / ".linux-install.lock").exists()
    wheel = _calls_for(_curl_calls(Path(env["FAKE_CURL_LOG"])), ".whl")
    assert wheel and "--speed-time 300" in wheel[0]


def test_failed_transfer_does_not_switch_active_version(linux_shell: dict[str, str], tmp_path: Path) -> None:
    env = _weak_network_environment(linux_shell, tmp_path)
    root = Path(env["LFL_HOME"])
    _seed_active_release(env, tmp_path)

    result = _run(
        INSTALLER, [],
        {
            **env,
            "FAKE_WHEEL_FAIL_ALWAYS": "1",
            "LFL_INSTALL_RETRIES": "2",
            "LFL_INSTALL_CACHE_DIR": str(tmp_path / "cache"),
        },
    )
    assert result.returncode != 0
    assert (root / ".LFL-active-version").read_text(encoding="ascii").strip() == "0.6.39"
    assert not (root / "releases/LFL-0.6.40").exists()
    assert not (root / ".linux-install.lock").exists()
    wheel = _calls_for(_curl_calls(Path(env["FAKE_CURL_LOG"])), ".whl")
    assert len(wheel) >= 2, "a transient transfer failure must be retried"


def test_rollback_stays_offline_after_weak_network_failure(linux_shell: dict[str, str], tmp_path: Path) -> None:
    env = _weak_network_environment(linux_shell, tmp_path)
    root = Path(env["LFL_HOME"])
    _seed_active_release(env, tmp_path, "0.6.39")
    _seed_active_release(env, tmp_path, "0.6.40")

    failed = _run(
        INSTALLER, [],
        {
            **env,
            "FAKE_WHEEL_FAIL_ALWAYS": "1",
            "LFL_INSTALL_RETRIES": "1",
            "LFL_INSTALL_CACHE_DIR": str(tmp_path / "cache"),
        },
    )
    assert failed.returncode != 0
    wheel = _calls_for(_curl_calls(Path(env["FAKE_CURL_LOG"])), ".whl")
    assert wheel and "--max-time 0" in wheel[0]

    log = Path(env["FAKE_CURL_LOG"])
    before = len(_curl_calls(log))
    rollback = _run(INSTALLER, ["--rollback"], env)
    assert rollback.returncode == 0, rollback.stderr
    assert (root / ".LFL-active-version").read_text(encoding="ascii").strip() == "0.6.39"
    assert (root / ".LFL-previous-version").read_text(encoding="ascii").strip() == "0.6.40"
    assert len(_curl_calls(log)) == before, "rollback must stay offline"


def test_invalid_transfer_policy_values_fail_closed_before_any_change(
    linux_shell: dict[str, str], tmp_path: Path,
) -> None:
    env = _weak_network_environment(linux_shell, tmp_path)
    log = Path(env["FAKE_CURL_LOG"])
    for name in (
        "LFL_INSTALL_CONNECT_TIMEOUT",
        "LFL_INSTALL_API_TIMEOUT",
        "LFL_INSTALL_CHECKSUM_TIMEOUT",
        "LFL_INSTALL_DOWNLOAD_TIMEOUT",
        "LFL_INSTALL_STALL_TIMEOUT",
        "LFL_INSTALL_STALL_SPEED",
        "LFL_INSTALL_RETRIES",
        "LFL_INSTALL_RETRY_DELAY",
        "LFL_INSTALL_UV_HTTP_TIMEOUT",
        "LFL_INSTALL_UV_HTTP_RETRIES",
    ):
        result = _run(INSTALLER, [], {**env, name: "abc", "LFL_INSTALL_CACHE_DIR": str(tmp_path / "cache")})
        assert result.returncode != 0, name
        assert "invalid" in result.stderr.lower(), (name, result.stderr)
        assert not Path(env["LFL_HOME"]).exists(), name
        assert not list(Path(env["TMPDIR"]).glob("lfl-linux-install.*")), name
    assert not _curl_calls(log), "policy validation must happen before any network access"


def test_transfer_policy_environment_overrides_are_honoured(linux_shell: dict[str, str], tmp_path: Path) -> None:
    env = _weak_network_environment(linux_shell, tmp_path)
    result = _run(
        INSTALLER, [],
        {
            **env,
            "LFL_INSTALL_CONNECT_TIMEOUT": "7",
            "LFL_INSTALL_API_TIMEOUT": "11",
            "LFL_INSTALL_CHECKSUM_TIMEOUT": "13",
            "LFL_INSTALL_DOWNLOAD_TIMEOUT": "17",
            "LFL_INSTALL_STALL_TIMEOUT": "19",
            "LFL_INSTALL_STALL_SPEED": "23",
            "LFL_INSTALL_CACHE_DIR": str(tmp_path / "cache"),
        },
    )

    assert result.returncode == 0, result.stderr
    calls = _curl_calls(Path(env["FAKE_CURL_LOG"]))
    api = _calls_for(calls, "releases/latest")
    sums = _calls_for(calls, "SHA256SUMS")
    wheel = _calls_for(calls, ".whl")
    assert "--connect-timeout 7" in api[0] and "--max-time 11" in api[0]
    assert "--max-time 13" in sums[0]
    assert "--max-time 17" in wheel[0]
    assert "--speed-time 19" in wheel[0] and "--speed-limit 23" in wheel[0]


def test_uv_http_timeout_and_retries_are_relaxed_without_overriding_user_config(
    linux_shell: dict[str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("UV_HTTP_TIMEOUT", raising=False)
    monkeypatch.delenv("UV_HTTP_RETRIES", raising=False)
    env = _weak_network_environment(linux_shell, tmp_path)
    uv_log = Path(env["FAKE_UV_ENV_LOG"])

    first = _run(INSTALLER, [], {**env, "LFL_INSTALL_CACHE_DIR": str(tmp_path / "cache")})
    assert first.returncode == 0, first.stderr
    relaxed = uv_log.read_text(encoding="utf-8")
    assert "UV_HTTP_TIMEOUT=300" in relaxed, relaxed
    assert "UV_HTTP_RETRIES=10" in relaxed, relaxed

    uv_log.write_text("", encoding="utf-8")
    # 第二次必须是一次真实安装：否则 installer 复用已安装的 release，不调用 uv。
    root = Path(env["LFL_HOME"])
    shutil.rmtree(root / "releases", ignore_errors=True)
    for pointer in (".LFL-active-version", ".LFL-previous-version"):
        (root / pointer).unlink(missing_ok=True)
    (Path(env["HOME"]) / ".local/bin/lfl").unlink(missing_ok=True)
    second = _run(
        INSTALLER, [],
        {
            **env,
            "UV_HTTP_TIMEOUT": "77",
            "UV_HTTP_RETRIES": "2",
            "LFL_INSTALL_CACHE_DIR": str(tmp_path / "cache-2"),
        },
    )
    assert second.returncode == 0, second.stderr
    explicit = uv_log.read_text(encoding="utf-8")
    assert "UV_HTTP_TIMEOUT=77" in explicit, explicit
    assert "UV_HTTP_RETRIES=2" in explicit, explicit


# ---------------------------------------------------------------------------
# 复核缺陷回归（2026-12-05 第二轮）
#
# 真实 curl 8.7.1 语义已用本地 fixture 实测（不靠推断）：
#   分片缺失 + `-C -`            -> rc=0  http=200  全量写入
#   分片存在 + Range 支持         -> rc=0  http=206  追加，结果摘要正确
#   分片存在 + 服务器忽略 Range   -> rc=33 http=200  分片原样保留（不截断）
#   分片已完整 + `-C -`           -> rc=0  http=416  分片原样保留
#   传输中断（连接被关）           -> rc=18 http=200  已收分片保留，可续传
#   `-f` 下 429                  -> rc=22 http=429
#   api 模式（无 `-f`）下 429      -> rc=0  http=429  ← 必须按状态码判定成败
#
# 契约：
#   * 分片在任何写入/哈希/发布前必须安全（普通文件、非符号链接、本人属主、nlink==1、
#     私有权限）；不安全时只删除该名字，绝不写穿符号链接或硬链接的另一端
#   * 多个 LFL_HOME 共享同一 LFL_INSTALL_CACHE_DIR 时分片按 ROOT 隔离，条目原子发布
#   * 失败清理不得删除其他进程的锁与数据
#   * API 仅在 rc=0 且 HTTP 200 时算成功；429/408/5xx 有界重试；永久 4xx 不重试
#   * 416（分片已完整）先按官方摘要校验，命中即发布，不再整片重下
# ---------------------------------------------------------------------------


def _part_path(cache: Path, digest: str, root: Path) -> Path:
    """与 install_linux.sh 一致的分片名：<digest>.part.<sha256(ROOT)[:16]>。"""
    root_id = hashlib.sha256(str(root).encode("utf-8")).hexdigest()[:16]
    return cache / f"{digest}.part.{root_id}"


def _wheel_bytes_and_digest(env: dict[str, str]) -> tuple[bytes, str]:
    data = Path(env["FAKE_WHEEL"]).read_bytes()
    return data, hashlib.sha256(data).hexdigest()


def test_preexisting_symlinked_partial_is_never_written_through(
    linux_shell: dict[str, str], tmp_path: Path,
) -> None:
    env = _weak_network_environment(linux_shell, tmp_path)
    cache = tmp_path / "cache"
    cache.mkdir()
    root = Path(env["LFL_HOME"])
    _data, digest = _wheel_bytes_and_digest(env)
    victim = tmp_path / "victim.txt"
    victim.write_bytes(b"precious-user-data")
    # 同时预置修复前后的分片名：修复前 curl 会直接写穿符号链接。
    for part in (_part_path(cache, digest, root), cache / f"{digest}.part"):
        part.symlink_to(victim)

    result = _run(INSTALLER, [], {**env, "LFL_INSTALL_CACHE_DIR": str(cache)})

    assert victim.read_bytes() == b"precious-user-data", "a symlinked shard must never be written through"
    assert result.returncode == 0, result.stderr
    assert not _part_path(cache, digest, root).is_symlink(), (
        "the unsafe shard name must be replaced by a real private file"
    )


def test_preexisting_hardlinked_partial_is_never_written_through(
    linux_shell: dict[str, str], tmp_path: Path,
) -> None:
    env = _weak_network_environment(linux_shell, tmp_path)
    cache = tmp_path / "cache"
    cache.mkdir()
    root = Path(env["LFL_HOME"])
    _data, digest = _wheel_bytes_and_digest(env)
    victim = tmp_path / "victim.txt"
    victim.write_bytes(b"precious-user-data")
    for part in (_part_path(cache, digest, root), cache / f"{digest}.part"):
        os.link(victim, part)
    assert victim.stat().st_nlink == 3

    result = _run(INSTALLER, [], {**env, "LFL_INSTALL_CACHE_DIR": str(cache)})

    assert victim.read_bytes() == b"precious-user-data", "a hardlinked shard must never be written through"
    assert result.returncode == 0, result.stderr
    part = _part_path(cache, digest, root)
    assert not part.exists() or part.stat().st_ino != victim.stat().st_ino, (
        "the unsafe shard link must be dropped, not written into"
    )


def test_preexisting_directory_shard_is_refused_without_touching_it(
    linux_shell: dict[str, str], tmp_path: Path,
) -> None:
    env = _weak_network_environment(linux_shell, tmp_path)
    cache = tmp_path / "cache"
    cache.mkdir()
    root = Path(env["LFL_HOME"])
    _data, digest = _wheel_bytes_and_digest(env)
    parts = [_part_path(cache, digest, root), cache / f"{digest}.part"]
    for part in parts:
        part.mkdir()
        (part / "keep.txt").write_bytes(b"do-not-delete")

    result = _run(INSTALLER, [], {**env, "LFL_INSTALL_CACHE_DIR": str(cache)})

    assert result.returncode != 0
    assert "shard" in result.stderr.lower(), result.stderr
    for part in parts:
        assert (part / "keep.txt").read_bytes() == b"do-not-delete", (
            "an unsafe shard directory must not be removed or written"
        )
    assert not (root / ".LFL-active-version").exists()


def _second_root_environment(env: dict[str, str], tmp_path: Path) -> dict[str, str]:
    """A second LFL_HOME with its own HOME: the launcher is per-HOME, not per-ROOT."""
    home_b = tmp_path / "home-b"
    home_b.mkdir(exist_ok=True)
    return {**env, "HOME": str(home_b), "LFL_HOME": str(home_b / ".local" / "share" / "lfl")}


def test_two_roots_sharing_one_cache_reuse_the_verified_entry(
    linux_shell: dict[str, str], tmp_path: Path,
) -> None:
    env = _weak_network_environment(linux_shell, tmp_path)
    cache = tmp_path / "shared-cache"
    root_a = Path(env["LFL_HOME"])
    env_b = _second_root_environment(env, tmp_path)
    root_b = Path(env_b["LFL_HOME"])

    first = _run(INSTALLER, [], {**env, "LFL_INSTALL_CACHE_DIR": str(cache)})
    assert first.returncode == 0, first.stderr

    log = Path(env["FAKE_CURL_LOG"])
    log.write_text("", encoding="utf-8")
    second = _run(INSTALLER, [], {**env_b, "LFL_INSTALL_CACHE_DIR": str(cache)})
    assert second.returncode == 0, second.stderr
    assert not _calls_for(_curl_calls(log), ".whl"), "a second ROOT must reuse the digest-verified entry"
    for root in (root_a, root_b):
        assert (root / ".LFL-active-version").read_text(encoding="ascii").strip() == "0.6.40"


def test_concurrent_installs_sharing_one_cache_keep_shards_intact(
    linux_shell: dict[str, str], tmp_path: Path,
) -> None:
    env = _weak_network_environment(linux_shell, tmp_path)
    cache = tmp_path / "shared-cache"
    cache.mkdir()
    root_a = Path(env["LFL_HOME"])
    env_b = _second_root_environment(env, tmp_path)
    root_b = Path(env_b["LFL_HOME"])
    data, digest = _wheel_bytes_and_digest(env)
    # 预置分片（同时覆盖修复前后的命名），强制两个进程都走"续传追加"路径：
    # 共享同一个分片名时必然互相追加破坏，按 ROOT 隔离后各自完整。
    for name in (
        f"{digest}.part",
        f"{digest}.part.{hashlib.sha256(str(root_a).encode()).hexdigest()[:16]}",
        f"{digest}.part.{hashlib.sha256(str(root_b).encode()).hexdigest()[:16]}",
    ):
        (cache / name).write_bytes(data[:12])

    common = {**os.environ, **env, "LFL_INSTALL_CACHE_DIR": str(cache)}
    proc_a = subprocess.Popen(
        ["bash", str(INSTALLER)], env=common, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    proc_b = subprocess.Popen(
        ["bash", str(INSTALLER)],
        env={**common, **env_b},
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    _out_a, err_a = proc_a.communicate(timeout=300)
    _out_b, err_b = proc_b.communicate(timeout=300)

    assert proc_a.returncode == 0, err_a
    assert proc_b.returncode == 0, err_b
    entry = cache / digest
    assert entry.is_file(), sorted(p.name for p in cache.iterdir())
    assert hashlib.sha256(entry.read_bytes()).hexdigest() == digest


def test_lock_contention_does_not_delete_another_process_lock(
    linux_shell: dict[str, str], tmp_path: Path,
) -> None:
    env = _weak_network_environment(linux_shell, tmp_path)
    bin_dir = Path(env["PATH"].split(":", 1)[0])
    real_mkdir = shutil.which("mkdir")
    assert real_mkdir, "a mkdir command is required to test the installer"
    # 模拟竞态：本进程创建 LFL_HOME 后，另一个安装器先拿到锁，本进程 acquire_lock 失败。
    (bin_dir / "mkdir").write_text(
        "#!/bin/sh\n"
        "for arg in \"$@\"; do\n"
        "  case \"$arg\" in\n"
        "    *.linux-install.lock)\n"
        f"      {real_mkdir} -m 700 -- \"$arg\" 2>/dev/null && exit 1\n"
        "      ;;\n"
        "  esac\n"
        "done\n"
        f"exec {real_mkdir} \"$@\"\n",
        encoding="utf-8",
    )
    (bin_dir / "mkdir").chmod(0o755)
    root = Path(env["LFL_HOME"])

    result = _run(INSTALLER, [], {**env, "LFL_INSTALL_CACHE_DIR": str(tmp_path / "cache")})

    assert result.returncode != 0
    assert (root / ".linux-install.lock").is_dir(), "another process's lock must survive a failed acquire"
    assert not _curl_calls(Path(env["FAKE_CURL_LOG"])), "the lock must be taken before any network access"


def test_failed_run_never_deletes_another_roots_shard_in_shared_cache(
    linux_shell: dict[str, str], tmp_path: Path,
) -> None:
    env = _weak_network_environment(linux_shell, tmp_path)
    cache = tmp_path / "shared-cache"
    cache.mkdir()
    other = cache / "other-root-shard.part.0123456789abcdef"
    other.write_bytes(b"another-root-partial")

    result = _run(
        INSTALLER, [],
        {
            **env,
            "FAKE_WHEEL_FAIL_ALWAYS": "1",
            "LFL_INSTALL_RETRIES": "1",
            "LFL_INSTALL_CACHE_DIR": str(cache),
        },
    )

    assert result.returncode != 0
    assert other.read_bytes() == b"another-root-partial", "another ROOT's shard must never be removed"


def test_api_503_then_200_is_retried_and_succeeds(linux_shell: dict[str, str], tmp_path: Path) -> None:
    env = _weak_network_environment(linux_shell, tmp_path)
    result = _run(
        INSTALLER, [],
        {**env, "FAKE_RELEASE_API_SEQ": "503,200", "LFL_INSTALL_CACHE_DIR": str(tmp_path / "cache")},
    )

    assert result.returncode == 0, result.stderr
    api = _calls_for(_curl_calls(Path(env["FAKE_CURL_LOG"])), "releases/latest")
    assert len(api) == 2, api


def test_api_429_then_200_is_retried_and_succeeds(linux_shell: dict[str, str], tmp_path: Path) -> None:
    env = _weak_network_environment(linux_shell, tmp_path)
    result = _run(
        INSTALLER, [],
        {**env, "FAKE_RELEASE_API_SEQ": "429,200", "LFL_INSTALL_CACHE_DIR": str(tmp_path / "cache")},
    )

    assert result.returncode == 0, result.stderr
    api = _calls_for(_curl_calls(Path(env["FAKE_CURL_LOG"])), "releases/latest")
    assert len(api) == 2, api


def test_permanent_403_is_not_retried(linux_shell: dict[str, str], tmp_path: Path) -> None:
    env = _weak_network_environment(linux_shell, tmp_path)
    result = _run(
        INSTALLER, [],
        {**env, "FAKE_RELEASE_API_STATUS": "403", "LFL_INSTALL_CACHE_DIR": str(tmp_path / "cache")},
    )

    assert result.returncode != 0
    assert "403" in result.stderr, result.stderr
    api = _calls_for(_curl_calls(Path(env["FAKE_CURL_LOG"])), "releases/latest")
    assert len(api) == 1, "a permanent 4xx must not be retried"


def test_already_complete_shard_is_published_without_redownload(
    linux_shell: dict[str, str], tmp_path: Path,
) -> None:
    env = _weak_network_environment(linux_shell, tmp_path)
    cache = tmp_path / "cache"
    cache.mkdir()
    root = Path(env["LFL_HOME"])
    data, digest = _wheel_bytes_and_digest(env)
    _part_path(cache, digest, root).write_bytes(data)
    (cache / f"{digest}.part").write_bytes(data)

    result = _run(
        INSTALLER, [],
        {**env, "FAKE_WHEEL_416_IF_COMPLETE": "1", "LFL_INSTALL_CACHE_DIR": str(cache)},
    )

    assert result.returncode == 0, result.stderr
    wheel = _calls_for(_curl_calls(Path(env["FAKE_CURL_LOG"])), ".whl")
    assert len(wheel) == 1, f"a complete shard must be published after 416, not re-downloaded: {wheel}"
    assert (cache / digest).is_file()


# --- 真实 curl + 本地隔离 TLS fixture ---------------------------------------


class _FixtureState:
    def __init__(self) -> None:
        self.api_statuses: list[int] = [200]
        self.api_calls = 0
        self.wheel_mode = "range"  # range | drop_once | no_range
        self.dropped = False
        self.requests: list[tuple[str, str | None, int]] = []


def _fixture_handler(state: _FixtureState, assets: dict[str, Path]):
    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args) -> None:  # noqa: D102 - silence the fixture
            return

        def _send(self, status: int, body: bytes, extra: dict[str, str] | None = None) -> None:
            self.send_response(status)
            for key, value in (extra or {}).items():
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if body:
                self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802 - http.server API
            path = self.path
            rng = self.headers.get("Range")
            if path.startswith("/api/"):
                index = min(state.api_calls, len(state.api_statuses) - 1)
                status = state.api_statuses[index]
                state.api_calls += 1
                state.requests.append((path, rng, status))
                if status != 200:
                    self._send(status, b'{"message":"rate limited"}')
                    return
                self._send(200, assets["release_json"].read_bytes())
                return
            if path.endswith("SHA256SUMS"):
                state.requests.append((path, rng, 200))
                self._send(200, assets["sums"].read_bytes())
                return
            if path.endswith(".whl"):
                data = assets["wheel"].read_bytes()
                size = len(data)
                if state.wheel_mode == "drop_once" and not rng and not state.dropped:
                    state.dropped = True
                    state.requests.append((path, rng, 200))
                    self.send_response(200)
                    self.send_header("Content-Length", str(size))
                    self.end_headers()
                    self.wfile.write(data[: size // 2])
                    self.wfile.flush()
                    self.close_connection = True
                    with contextlib.suppress(OSError):
                        self.connection.close()
                    return
                if rng and state.wheel_mode != "no_range":
                    start = int(rng.split("=", 1)[1].split("-")[0])
                    if start >= size:
                        state.requests.append((path, rng, 416))
                        self._send(416, b"", {"Content-Range": f"bytes */{size}"})
                        return
                    chunk = data[start:]
                    state.requests.append((path, rng, 206))
                    self._send(206, chunk, {"Content-Range": f"bytes {start}-{size - 1}/{size}"})
                    return
                state.requests.append((path, rng, 200))
                self._send(200, data)
                return
            state.requests.append((path, rng, 404))
            self._send(404, b"")

    return Handler


@contextlib.contextmanager
def _tls_fixture(tmp_path: Path, state: _FixtureState, assets: dict[str, Path]):
    cert = tmp_path / "fixture-cert.pem"
    key = tmp_path / "fixture-key.pem"
    subprocess.run(
        [
            "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
            "-keyout", str(key), "-out", str(cert), "-days", "1",
            "-subj", "/CN=127.0.0.1",
            "-addext", "subjectAltName=IP:127.0.0.1",
            "-addext", "basicConstraints=critical,CA:TRUE",
        ],
        check=True,
        capture_output=True,
    )
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _fixture_handler(state, assets))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(str(cert), str(key))
    httpd.socket = context.wrap_socket(httpd.socket, server_side=True)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield cert, httpd.server_address[1]
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


_REAL_CURL_SHIM = textwrap.dedent(
    """\
    #!/bin/bash
    # Real-curl shim: records the installer's own arguments, then rewrites ONLY
    # the request host to the local TLS fixture and adds --cacert. Every
    # transfer flag under test (--max-time/--speed-limit/--speed-time/-C -/-o/-w)
    # is passed through untouched from install_linux.sh.
    printf '%s\\n' "$*" >> "$FAKE_CURL_LOG"
    rewritten=()
    for arg in "$@"; do
      case "$arg" in
        https://api.github.com/*) rewritten+=("https://127.0.0.1:${FIXTURE_PORT}/api/${arg#https://api.github.com/}") ;;
        https://github.com/*) rewritten+=("https://127.0.0.1:${FIXTURE_PORT}/dl/${arg#https://github.com/}") ;;
        *) rewritten+=("$arg") ;;
      esac
    done
    exec "$REAL_CURL" --cacert "$FIXTURE_CA" "${rewritten[@]}"
    """
)


def _real_curl_environment(
    env: dict[str, str], tmp_path: Path, cert: Path, port: int,
) -> dict[str, str]:
    bin_dir = Path(env["PATH"].split(":", 1)[0])
    real_curl = shutil.which("curl")
    assert real_curl, "a real curl is required for the TLS fixture"
    (bin_dir / "curl").write_text(_REAL_CURL_SHIM, encoding="utf-8")
    (bin_dir / "curl").chmod(0o755)
    return {
        **env,
        "REAL_CURL": real_curl,
        "FIXTURE_PORT": str(port),
        "FIXTURE_CA": str(cert),
    }


def _fixture_assets(env: dict[str, str]) -> dict[str, Path]:
    return {
        "release_json": Path(env["FAKE_RELEASE_JSON"]),
        "sums": Path(env["FAKE_RELEASE_SUMS"]),
        "wheel": Path(env["FAKE_WHEEL"]),
    }


def _wheel_requests(state: _FixtureState) -> list[tuple[str, str | None, int]]:
    return [request for request in state.requests if request[0].endswith(".whl")]


requires_real_curl = pytest.mark.skipif(
    shutil.which("openssl") is None or shutil.which("curl") is None,
    reason="a real curl and openssl are required for the local TLS fixture",
)


@requires_real_curl
def test_real_curl_resumes_after_dropped_connection(linux_shell: dict[str, str], tmp_path: Path) -> None:
    env = _weak_network_environment(linux_shell, tmp_path)
    state = _FixtureState()
    state.wheel_mode = "drop_once"
    cache = tmp_path / "cache"

    with _tls_fixture(tmp_path, state, _fixture_assets(env)) as (cert, port):
        real_env = _real_curl_environment(env, tmp_path, cert, port)
        result = _run(INSTALLER, [], {**real_env, "LFL_INSTALL_CACHE_DIR": str(cache)})

    assert result.returncode == 0, result.stderr
    requests = _wheel_requests(state)
    assert len(requests) >= 2, requests
    assert requests[0][1] is None, "the first attempt is a full download"
    assert requests[-1][1] is not None, "the retry must resume with a Range request"
    assert requests[-1][2] == 206, requests
    _data, digest = _wheel_bytes_and_digest(env)
    assert hashlib.sha256((cache / digest).read_bytes()).hexdigest() == digest


@requires_real_curl
def test_real_curl_publishes_already_complete_shard(linux_shell: dict[str, str], tmp_path: Path) -> None:
    env = _weak_network_environment(linux_shell, tmp_path)
    state = _FixtureState()
    cache = tmp_path / "cache"
    cache.mkdir()
    root = Path(env["LFL_HOME"])
    data, digest = _wheel_bytes_and_digest(env)
    _part_path(cache, digest, root).write_bytes(data)
    (cache / f"{digest}.part").write_bytes(data)

    with _tls_fixture(tmp_path, state, _fixture_assets(env)) as (cert, port):
        real_env = _real_curl_environment(env, tmp_path, cert, port)
        result = _run(INSTALLER, [], {**real_env, "LFL_INSTALL_CACHE_DIR": str(cache)})

    assert result.returncode == 0, result.stderr
    requests = _wheel_requests(state)
    assert len(requests) == 1, f"a complete shard must be published after 416: {requests}"
    assert requests[0][2] == 416, requests
    assert hashlib.sha256((cache / digest).read_bytes()).hexdigest() == digest


@requires_real_curl
def test_real_curl_falls_back_to_full_download_without_range(
    linux_shell: dict[str, str], tmp_path: Path,
) -> None:
    env = _weak_network_environment(linux_shell, tmp_path)
    state = _FixtureState()
    state.wheel_mode = "no_range"
    cache = tmp_path / "cache"
    cache.mkdir()
    root = Path(env["LFL_HOME"])
    data, digest = _wheel_bytes_and_digest(env)
    _part_path(cache, digest, root).write_bytes(data[:12])
    (cache / f"{digest}.part").write_bytes(data[:12])

    with _tls_fixture(tmp_path, state, _fixture_assets(env)) as (cert, port):
        real_env = _real_curl_environment(env, tmp_path, cert, port)
        result = _run(INSTALLER, [], {**real_env, "LFL_INSTALL_CACHE_DIR": str(cache)})

    assert result.returncode == 0, result.stderr
    requests = _wheel_requests(state)
    assert len(requests) >= 2, requests
    assert requests[0][1] is not None, "the retained shard must first be resumed"
    assert requests[-1][1] is None, "a server without Range support must trigger a full download"
    assert hashlib.sha256((cache / digest).read_bytes()).hexdigest() == digest


@requires_real_curl
def test_real_curl_never_writes_through_a_symlinked_shard(
    linux_shell: dict[str, str], tmp_path: Path,
) -> None:
    env = _weak_network_environment(linux_shell, tmp_path)
    state = _FixtureState()
    cache = tmp_path / "cache"
    cache.mkdir()
    root = Path(env["LFL_HOME"])
    _data, digest = _wheel_bytes_and_digest(env)
    victim = tmp_path / "victim.txt"
    victim.write_bytes(b"precious-user-data")
    for part in (_part_path(cache, digest, root), cache / f"{digest}.part"):
        part.symlink_to(victim)

    with _tls_fixture(tmp_path, state, _fixture_assets(env)) as (cert, port):
        real_env = _real_curl_environment(env, tmp_path, cert, port)
        result = _run(INSTALLER, [], {**real_env, "LFL_INSTALL_CACHE_DIR": str(cache)})

    assert victim.read_bytes() == b"precious-user-data", "real curl must never write through a symlinked shard"
    assert result.returncode == 0, result.stderr
    assert not _part_path(cache, digest, root).is_symlink()


@requires_real_curl
def test_real_curl_retries_api_429_then_200(linux_shell: dict[str, str], tmp_path: Path) -> None:
    env = _weak_network_environment(linux_shell, tmp_path)
    state = _FixtureState()
    state.api_statuses = [429, 200]

    with _tls_fixture(tmp_path, state, _fixture_assets(env)) as (cert, port):
        real_env = _real_curl_environment(env, tmp_path, cert, port)
        result = _run(INSTALLER, [], {**real_env, "LFL_INSTALL_CACHE_DIR": str(tmp_path / "cache")})

    assert result.returncode == 0, result.stderr
    assert state.api_calls == 2, state.requests


# ---------------------------------------------------------------------------
# 双模式安装：标准 Wheel 安装默认不变，可选 --dev（首次）/ --enable-dev（已有安装）
# 提供独立 Git 源码工作区与开发依赖；生产运行环境与开发环境隔离。
# ---------------------------------------------------------------------------

_DEV_GIT_ENV = {
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_SYSTEM": os.devnull,
    "GIT_AUTHOR_NAME": "lfl-test",
    "GIT_AUTHOR_EMAIL": "lfl-test@example.invalid",
    "GIT_COMMITTER_NAME": "lfl-test",
    "GIT_COMMITTER_EMAIL": "lfl-test@example.invalid",
}


def _dev_git(path: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(path), *args],
        env={**os.environ, **_DEV_GIT_ENV},
        text=True,
        capture_output=True,
        check=True,
    )
    return result.stdout.strip()


def _dev_origin_repo(
    tmp_path: Path,
    versions: tuple[str, ...] = ("0.6.31", "0.6.32"),
    *,
    project_name: str = "llm-first-loop",
    version_override: dict[str, str] | None = None,
) -> tuple[Path, dict[str, str]]:
    """Create a real local origin repository with one tagged commit per version."""
    repo = tmp_path / "origin"
    repo.mkdir()
    commits: dict[str, str] = {}
    _dev_git(repo, "init", "--quiet", "--initial-branch=main")
    for version in versions:
        declared = (version_override or {}).get(version, version)
        (repo / "pyproject.toml").write_text(
            f'[project]\nname = "{project_name}"\nversion = "{declared}"\n\n'
            '[project.optional-dependencies]\ndev = ["pytest>=8.0"]\n',
            encoding="utf-8",
        )
        package = repo / "src" / "llm_loop"
        package.mkdir(parents=True, exist_ok=True)
        (package / "__init__.py").write_text(f'__version__ = "{declared}"\n', encoding="utf-8")
        _dev_git(repo, "add", "-A")
        _dev_git(repo, "commit", "--quiet", "-m", f"release {version}")
        _dev_git(repo, "tag", f"v{version}")
        commits[version] = _dev_git(repo, "rev-parse", "HEAD")
    return repo, commits


def _git_watch_environment(env: dict[str, str]) -> dict[str, str]:
    """Log every git invocation made by the installer while delegating to the real git."""
    bin_dir = Path(env["PATH"].split(":", 1)[0])
    real_git = shutil.which("git")
    assert real_git, "a real git is required to test the development workspace"
    log = Path(env["TMPDIR"]) / "git.log"
    (bin_dir / "git").write_text(
        "#!/bin/sh\n"
        'printf "%s\\n" "$*" >> "$FAKE_GIT_LOG"\n'
        f"exec {real_git} \"$@\"\n",
        encoding="utf-8",
    )
    (bin_dir / "git").chmod(0o755)
    # The full install path runs python3 many times; pin it to the test interpreter
    # so a nested sandbox cannot fall back to the xcode-select shim.
    python_wrapper = bin_dir / "python3"
    python_wrapper.write_text(
        "#!/bin/sh\nexec " + shlex.quote(sys.executable) + ' "$@"\n',
        encoding="utf-8",
    )
    python_wrapper.chmod(0o755)
    return {**env, "FAKE_GIT_LOG": str(log)}


def _dev_environment(env: dict[str, str], tmp_path: Path, repo: Path) -> dict[str, str]:
    return {
        **_git_watch_environment(env),
        "FAKE_UV_DEV_LOG": str(tmp_path / "uv-dev.log"),
        "LFL_DEV_SOURCE_URL": f"file://{repo}",
        "LFL_DEV_SOURCE_ALLOW_FILE": "1",
    }


def _git_calls(env: dict[str, str]) -> list[str]:
    log = Path(env["FAKE_GIT_LOG"])
    if not log.exists():
        return []
    return [line for line in log.read_text(encoding="utf-8").splitlines() if line.strip()]


def _dev_record(env: dict[str, str]) -> dict[str, object]:
    return json.loads((Path(env["LFL_HOME"]) / "dev" / ".lfl-dev-source.json").read_text(encoding="utf-8"))


def _candidate(tmp_path: Path, version: str) -> tuple[Path, str]:
    wheel = tmp_path / f"llm_first_loop-{version}-py3-none-any.whl"
    return wheel, _wheel(wheel, version)


def test_help_documents_dev_entry_points() -> None:
    result = subprocess.run(["bash", str(INSTALLER), "--help"], capture_output=True, text=True)
    assert result.returncode == 0
    assert "--dev" in result.stdout
    assert "--enable-dev" in result.stdout


def test_standard_install_never_touches_git_or_dev_workspace(
    linux_shell: dict[str, str], tmp_path: Path,
) -> None:
    env = _git_watch_environment(linux_shell)
    wheel, digest = _candidate(tmp_path, "0.6.31")

    result = _install(env, wheel, digest)

    assert result.returncode == 0, result.stderr
    root = Path(env["LFL_HOME"])
    assert (root / ".LFL-active-version").read_text(encoding="ascii").strip() == "0.6.31"
    assert not (root / "dev").exists()
    assert _git_calls(env) == [], "the standard wheel install must never fetch source"


def test_first_dev_install_creates_isolated_source_workspace(
    linux_shell: dict[str, str], tmp_path: Path,
) -> None:
    repo, commits = _dev_origin_repo(tmp_path)
    env = _dev_environment(linux_shell, tmp_path, repo)
    wheel, digest = _candidate(tmp_path, "0.6.31")

    result = _run(INSTALLER, ["--candidate", str(wheel), "--expected-sha256", digest, "--dev"], env)

    assert result.returncode == 0, result.stderr
    root = Path(env["LFL_HOME"])
    # The production install is exactly what the standard path leaves behind.
    assert (root / ".LFL-active-version").read_text(encoding="ascii").strip() == "0.6.31"
    assert (root / "releases/LFL-0.6.31/venv/bin/lfl").is_file()
    assert not (root / ".LFL-previous-version").exists()
    assert not (root / ".linux-install.lock").exists()
    # Development workspace: real git checkout of the pinned tag.
    src = root / "dev" / "src"
    assert (src / ".git").exists()
    assert (src / "pyproject.toml").is_file()
    assert _dev_git(src, "rev-parse", "HEAD") == commits["0.6.31"]
    assert _dev_git(src, "status", "--porcelain") == ""
    record = _dev_record(env)
    assert record["source_url"] == env["LFL_DEV_SOURCE_URL"]
    assert record["ref"] == "v0.6.31"
    assert record["commit"] == commits["0.6.31"]
    assert record["source_version"] == "0.6.31"
    # Isolation: dev venv/home/launcher never resolve to the production release.
    assert (root / "dev" / "venv" / "bin" / "python").exists()
    assert (root / "dev" / "home").is_dir()
    launcher = (root / "dev" / "bin" / "lfl").read_text(encoding="utf-8")
    assert str(root / "dev" / "venv" / "bin" / "lfl") in launcher
    assert str(root / "dev" / "home") in launcher
    assert "releases/LFL-" not in launcher
    # Development dependencies are installed into the dev venv only.
    dev_log = Path(env["FAKE_UV_DEV_LOG"]).read_text(encoding="utf-8")
    assert "editable" in dev_log and "[dev]" in dev_log
    # Host-side components are never installed by the installer.
    assert "Host" in result.stdout


def test_enable_dev_adds_workspace_without_touching_production(
    linux_shell: dict[str, str], tmp_path: Path,
) -> None:
    repo, commits = _dev_origin_repo(tmp_path)
    env = _dev_environment(_weak_network_environment(linux_shell, tmp_path), tmp_path, repo)
    wheel, digest = _candidate(tmp_path, "0.6.31")
    seed = _install(env, wheel, digest)
    assert seed.returncode == 0, seed.stderr

    root = Path(env["LFL_HOME"])
    production_lfl = root / "releases/LFL-0.6.31/venv/bin/lfl"
    before = production_lfl.read_bytes()
    active_before = (root / ".LFL-active-version").read_text(encoding="ascii")
    curl_before = _curl_calls(Path(env["FAKE_CURL_LOG"]))
    units_before = (Path(env["HOME"]) / "systemctl.calls").read_text(encoding="utf-8")

    result = _run(INSTALLER, ["--enable-dev"], env)

    assert result.returncode == 0, result.stderr
    assert (root / ".LFL-active-version").read_text(encoding="ascii") == active_before
    assert not (root / ".LFL-previous-version").exists()
    assert production_lfl.read_bytes() == before
    assert _curl_calls(Path(env["FAKE_CURL_LOG"])) == curl_before, "enable-dev must not download a release"
    assert (Path(env["HOME"]) / "systemctl.calls").read_text(encoding="utf-8") == units_before
    assert not (root / ".linux-install.lock").exists()
    assert _dev_git(root / "dev" / "src", "rev-parse", "HEAD") == commits["0.6.31"]


def test_enable_dev_is_idempotent_without_network(
    linux_shell: dict[str, str], tmp_path: Path,
) -> None:
    repo, commits = _dev_origin_repo(tmp_path)
    env = _dev_environment(_weak_network_environment(linux_shell, tmp_path), tmp_path, repo)
    wheel, digest = _candidate(tmp_path, "0.6.31")
    assert _install(env, wheel, digest).returncode == 0
    first = _run(INSTALLER, ["--enable-dev"], env)
    assert first.returncode == 0, first.stderr

    root = Path(env["LFL_HOME"])
    record_before = (root / "dev" / ".lfl-dev-source.json").read_text(encoding="utf-8")
    git_before = _git_calls(env)
    uv_dev_before = Path(env["FAKE_UV_DEV_LOG"]).read_text(encoding="utf-8")
    curl_before = _curl_calls(Path(env["FAKE_CURL_LOG"]))

    second = _run(INSTALLER, ["--enable-dev"], env)

    assert second.returncode == 0, second.stderr
    assert "already" in second.stdout.lower()
    new_git = _git_calls(env)[len(git_before):]
    assert [call for call in new_git if "fetch" in call or "clone" in call or "checkout" in call] == [], new_git
    assert Path(env["FAKE_UV_DEV_LOG"]).read_text(encoding="utf-8") == uv_dev_before
    assert _curl_calls(Path(env["FAKE_CURL_LOG"])) == curl_before
    assert (root / "dev" / ".lfl-dev-source.json").read_text(encoding="utf-8") == record_before
    assert _dev_git(root / "dev" / "src", "rev-parse", "HEAD") == commits["0.6.31"]


def test_dev_setup_refuses_dirty_source_workspace(
    linux_shell: dict[str, str], tmp_path: Path,
) -> None:
    repo, _commits = _dev_origin_repo(tmp_path)
    env = _dev_environment(linux_shell, tmp_path, repo)
    wheel, digest = _candidate(tmp_path, "0.6.31")
    assert _install(env, wheel, digest).returncode == 0

    root = Path(env["LFL_HOME"])
    src = root / "dev" / "src"
    src.mkdir(parents=True)
    _dev_git(src, "init", "--quiet", "--initial-branch=main")
    _dev_git(src, "remote", "add", "origin", env["LFL_DEV_SOURCE_URL"])
    (src / "pyproject.toml").write_text('[project]\nname = "llm-first-loop"\nversion = "0.6.31"\n', encoding="utf-8")
    (src / "dirty.txt").write_text("uncommitted work\n", encoding="utf-8")

    result = _run(INSTALLER, ["--enable-dev"], env)

    assert result.returncode != 0
    assert "uncommitted" in result.stderr.lower() or "dirty" in result.stderr.lower()
    assert (src / "dirty.txt").read_text(encoding="utf-8") == "uncommitted work\n"
    assert not (root / "dev" / ".lfl-dev-source.json").exists()
    assert not (root / "dev" / "venv").exists()
    assert not (root / ".linux-install.lock").exists()


def test_dev_setup_network_failure_keeps_production_active(
    linux_shell: dict[str, str], tmp_path: Path,
) -> None:
    repo, _commits = _dev_origin_repo(tmp_path)
    env = _dev_environment(linux_shell, tmp_path, repo)
    env["LFL_DEV_SOURCE_URL"] = f"file://{tmp_path / 'missing-origin'}"
    wheel, digest = _candidate(tmp_path, "0.6.31")

    result = _run(INSTALLER, ["--candidate", str(wheel), "--expected-sha256", digest, "--dev"], env)

    assert result.returncode != 0
    root = Path(env["LFL_HOME"])
    assert (root / ".LFL-active-version").read_text(encoding="ascii").strip() == "0.6.31"
    assert (root / "releases/LFL-0.6.31/venv/bin/lfl").is_file()
    assert not (root / "dev").exists()
    assert "--enable-dev" in result.stderr
    assert not (root / ".linux-install.lock").exists()


def test_dev_mode_keeps_versions_isolated_and_rollback_intact(
    linux_shell: dict[str, str], tmp_path: Path,
) -> None:
    repo, commits = _dev_origin_repo(tmp_path)
    env = _dev_environment(linux_shell, tmp_path, repo)
    wheel31, sha31 = _candidate(tmp_path, "0.6.31")
    wheel32, sha32 = _candidate(tmp_path, "0.6.32")

    first = _run(INSTALLER, ["--candidate", str(wheel31), "--expected-sha256", sha31, "--dev"], env)
    assert first.returncode == 0, first.stderr
    second = _run(INSTALLER, ["--candidate", str(wheel32), "--expected-sha256", sha32, "--dev"], env)
    assert second.returncode == 0, second.stderr

    root = Path(env["LFL_HOME"])
    assert (root / ".LFL-active-version").read_text(encoding="ascii").strip() == "0.6.32"
    assert (root / ".LFL-previous-version").read_text(encoding="ascii").strip() == "0.6.31"
    assert (root / "releases/LFL-0.6.31/venv/bin/lfl").is_file()
    assert (root / "releases/LFL-0.6.32/venv/bin/lfl").is_file()
    record = _dev_record(env)
    assert record["ref"] == "v0.6.32"
    assert record["commit"] == commits["0.6.32"]
    assert _dev_git(root / "dev" / "src", "rev-parse", "HEAD") == commits["0.6.32"]

    rollback = _run(INSTALLER, ["--rollback"], env)
    assert rollback.returncode == 0, rollback.stderr
    assert (root / ".LFL-active-version").read_text(encoding="ascii").strip() == "0.6.31"
    assert _dev_git(root / "dev" / "src", "rev-parse", "HEAD") == commits["0.6.32"]
    assert _dev_record(env)["commit"] == commits["0.6.32"]


def test_dev_source_url_with_embedded_credentials_is_refused_without_leaking(
    linux_shell: dict[str, str], tmp_path: Path,
) -> None:
    repo, _commits = _dev_origin_repo(tmp_path)
    env = _dev_environment(linux_shell, tmp_path, repo)
    env["LFL_DEV_SOURCE_URL"] = "https://x-access-token:supersecret@example.invalid/private.git"
    wheel, digest = _candidate(tmp_path, "0.6.31")

    result = _run(INSTALLER, ["--candidate", str(wheel), "--expected-sha256", digest, "--dev"], env)

    assert result.returncode != 0
    assert "supersecret" not in result.stdout
    assert "supersecret" not in result.stderr
    assert "credential" in result.stderr.lower()
    assert _git_calls(env) == []
    assert not Path(env["LFL_HOME"]).exists()


def test_dev_source_ref_rejects_option_injection(
    linux_shell: dict[str, str], tmp_path: Path,
) -> None:
    repo, _commits = _dev_origin_repo(tmp_path)
    env = _dev_environment(linux_shell, tmp_path, repo)
    env["LFL_DEV_SOURCE_REF"] = "--upload-pack=/bin/false"
    wheel, digest = _candidate(tmp_path, "0.6.31")

    result = _run(INSTALLER, ["--candidate", str(wheel), "--expected-sha256", digest, "--dev"], env)

    assert result.returncode != 0
    assert _git_calls(env) == []
    assert not Path(env["LFL_HOME"]).exists()


def test_dev_entry_points_reject_invalid_combinations(
    linux_shell: dict[str, str], tmp_path: Path,
) -> None:
    repo, _commits = _dev_origin_repo(tmp_path)
    env = _dev_environment(linux_shell, tmp_path, repo)
    wheel, digest = _candidate(tmp_path, "0.6.31")

    for args in (
        ["--enable-dev", "--version", "0.6.31"],
        ["--version", "0.6.31", "--enable-dev"],
        ["--enable-dev", "--rollback"],
        ["--dev", "--enable-dev"],
        ["--enable-dev", "--candidate", str(wheel), "--expected-sha256", digest],
    ):
        result = _run(INSTALLER, args, env)
        assert result.returncode != 0, args
        assert not Path(env["LFL_HOME"]).exists(), args
        assert _git_calls(env) == [], args


def test_enable_dev_requires_an_existing_install(
    linux_shell: dict[str, str], tmp_path: Path,
) -> None:
    repo, _commits = _dev_origin_repo(tmp_path)
    env = _dev_environment(linux_shell, tmp_path, repo)

    result = _run(INSTALLER, ["--enable-dev"], env)

    assert result.returncode != 0
    assert "install" in result.stderr.lower()
    assert not Path(env["LFL_HOME"]).exists()
    assert _git_calls(env) == []


def test_dev_setup_refuses_source_that_is_not_this_project(
    linux_shell: dict[str, str], tmp_path: Path,
) -> None:
    repo, _commits = _dev_origin_repo(tmp_path, ("0.6.31",), project_name="some-other-project")
    env = _dev_environment(linux_shell, tmp_path, repo)
    wheel, digest = _candidate(tmp_path, "0.6.31")

    result = _run(INSTALLER, ["--candidate", str(wheel), "--expected-sha256", digest, "--dev"], env)

    assert result.returncode != 0
    assert "llm-first-loop" in result.stderr
    root = Path(env["LFL_HOME"])
    assert (root / ".LFL-active-version").read_text(encoding="ascii").strip() == "0.6.31"
    assert not (root / "dev").exists()


def test_dev_setup_refuses_source_version_mismatch(
    linux_shell: dict[str, str], tmp_path: Path,
) -> None:
    repo, _commits = _dev_origin_repo(tmp_path, ("0.6.31",), version_override={"0.6.31": "9.9.9"})
    env = _dev_environment(linux_shell, tmp_path, repo)
    wheel, digest = _candidate(tmp_path, "0.6.31")

    result = _run(INSTALLER, ["--candidate", str(wheel), "--expected-sha256", digest, "--dev"], env)

    assert result.returncode != 0
    assert "9.9.9" in result.stderr or "version" in result.stderr.lower()
    root = Path(env["LFL_HOME"])
    assert (root / ".LFL-active-version").read_text(encoding="ascii").strip() == "0.6.31"
    assert not (root / "dev").exists()


# 校验之后的失败（bootstrap_uv / uv venv / editable 安装 / pip check / 入口与记录写入）
# 与 fetch、checkout、校验失败一样，必须撤销本次新建的开发工作区，不留半成品
# （docs/installation.md「失败不破坏生产」）。
@pytest.mark.parametrize(
    "failure",
    ["bootstrap-uv", "venv", "editable-install", "pip-check", "launcher", "record"],
)
def test_fresh_dev_post_verification_failure_leaves_no_half_built_workspace(
    linux_shell: dict[str, str], tmp_path: Path, failure: str,
) -> None:
    repo, _commits = _dev_origin_repo(tmp_path)
    env = _dev_environment(linux_shell, tmp_path, repo)
    wheel, digest = _candidate(tmp_path, "0.6.31")
    if failure == "bootstrap-uv":
        # 已有安装但本机没有 uv：--enable-dev 在 bootstrap_uv 处失败（源码工作区已新建）。
        assert _install(env, wheel, digest).returncode == 0
        bin_dir = Path(env["PATH"].split(":", 1)[0])
        (bin_dir / "uv").unlink()
        env = {**env, "PATH": f"{bin_dir}:/usr/bin:/bin"}
        args = ["--enable-dev"]
    else:
        args = ["--candidate", str(wheel), "--expected-sha256", digest, "--dev"]
        if failure == "venv":
            env["FAKE_UV_FAIL_DEV_VENV"] = "1"
        elif failure == "editable-install":
            env["FAKE_UV_FAIL_EDITABLE"] = "1"
        elif failure == "pip-check":
            env["FAKE_UV_FAIL_DEV_PIP_CHECK"] = "1"
        elif failure == "launcher":
            (Path(env["LFL_HOME"]) / "dev" / "bin" / "lfl").mkdir(parents=True)
        else:
            (Path(env["LFL_HOME"]) / "dev" / ".lfl-dev-source.json").mkdir(parents=True)

    result = _run(INSTALLER, args, env)

    assert result.returncode != 0
    root = Path(env["LFL_HOME"])
    # 生产安装保持完整，活动版本与安装锁不受影响。
    assert (root / ".LFL-active-version").read_text(encoding="ascii").strip() == "0.6.31"
    assert (root / "releases/LFL-0.6.31/venv/bin/lfl").is_file()
    assert not (root / ".linux-install.lock").exists()
    # 本次新建的源码工作区、虚拟环境与开发数据目录全部撤销。
    assert not (root / "dev" / "src").exists()
    assert not (root / "dev" / "venv").exists()
    assert not (root / "dev" / "home").exists()
    if failure == "launcher":
        # 测试预置的阻塞项在本次运行之前就存在，必须原样保留。
        assert (root / "dev" / "bin" / "lfl").is_dir()
    elif failure == "record":
        assert (root / "dev" / ".lfl-dev-source.json").is_dir()
    else:
        assert not (root / "dev").exists()


def test_dev_post_verification_failure_never_deletes_an_existing_workspace(
    linux_shell: dict[str, str], tmp_path: Path,
) -> None:
    """失败只撤销本次运行新建的路径；已有安装的源码树、虚拟环境、数据与记录原样保留。"""
    repo, commits = _dev_origin_repo(tmp_path)
    env = _dev_environment(linux_shell, tmp_path, repo)
    wheel, digest = _candidate(tmp_path, "0.6.31")
    first = _run(INSTALLER, ["--candidate", str(wheel), "--expected-sha256", digest, "--dev"], env)
    assert first.returncode == 0, first.stderr

    root = Path(env["LFL_HOME"])
    record_before = (root / "dev" / ".lfl-dev-source.json").read_text(encoding="utf-8")
    launcher_before = (root / "dev" / "bin" / "lfl").read_text(encoding="utf-8")

    # 切到新 ref（绕过幂等短路）并让开发依赖安装失败。
    result = _run(
        INSTALLER,
        ["--enable-dev"],
        {**env, "LFL_DEV_SOURCE_REF": "v0.6.32", "FAKE_UV_FAIL_EDITABLE": "1"},
    )

    assert result.returncode != 0
    src = root / "dev" / "src"
    assert src.is_dir()
    assert _dev_git(src, "rev-parse", "HEAD") == commits["0.6.32"]
    assert _dev_git(src, "status", "--porcelain") == ""
    assert (root / "dev" / "venv" / "bin" / "python").exists()
    assert (root / "dev" / "home").is_dir()
    assert (root / "dev" / "bin" / "lfl").read_text(encoding="utf-8") == launcher_before
    assert (root / "dev" / ".lfl-dev-source.json").read_text(encoding="utf-8") == record_before
    assert (root / ".LFL-active-version").read_text(encoding="ascii").strip() == "0.6.31"
    assert not (root / ".linux-install.lock").exists()
