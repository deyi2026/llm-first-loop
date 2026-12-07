#!/usr/bin/env bash
# LFL Linux user-level installer. No sudo, system service, or user-data deletion.
set -Eeuo pipefail
umask 077

readonly REPO_OWNER="deyi2026"
readonly REPO_NAME="llm-first-loop"
readonly API_ROOT="https://api.github.com/repos/${REPO_OWNER}/${REPO_NAME}"

usage() {
  cat <<'EOF'
LFL Linux installer

Usage:
  curl -fsSL https://raw.githubusercontent.com/deyi2026/llm-first-loop/main/scripts/install_linux.sh -o lfl-install.sh && bash lfl-install.sh
  bash install_linux.sh --version 0.6.36
  bash install_linux.sh --candidate ./llm_first_loop-0.6.36-py3-none-any.whl --expected-sha256 SHA256
  bash install_linux.sh --rollback
  bash install_linux.sh --dev
  bash install_linux.sh --enable-dev

Options:
  --version VERSION                 Install a published stable release; use an installed version offline.
  --candidate FILE --expected-sha256 SHA256
                                    Install a local wheel after verifying its exact SHA-256.
  --no-start                        Prepare units without restarting or enabling services.
  --rollback                        Switch back to the previous retained release, without network access.
  --dev                             After the standard install completes, also prepare an isolated Git
                                    source workspace and development dependencies. The production
                                    release, pointers, launcher and units are left exactly as installed.
  --enable-dev                      Add the development workspace to an existing install without
                                    downloading, installing or switching any release.
  -h, --help                        Show this help.
EOF
}

die() {
  printf 'LFL installer: %s\n' "$*" >&2
  exit 1
}

valid_version() {
  [[ "$1" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]
}

MODE="latest"
NO_START="0"
REQUESTED_VERSION=""
CANDIDATE=""
EXPECTED_SHA=""
DEV_MODE="0"
ENABLE_DEV="0"
while (($#)); do
  case "$1" in
    --version)
      (($# >= 2)) || die "--version requires a version"
      [[ "$MODE" == "latest" && -z "$CANDIDATE" ]] || die "--version cannot be combined with another install mode"
      [[ "$ENABLE_DEV" == "0" ]] || die "--enable-dev cannot be combined with --version"
      MODE="version"
      REQUESTED_VERSION="${2#v}"
      shift 2
      ;;
    --candidate)
      (($# >= 2)) || die "--candidate requires a wheel path"
      [[ "$MODE" == "latest" && -z "$CANDIDATE" ]] || die "--candidate cannot be combined with another install mode"
      [[ "$ENABLE_DEV" == "0" ]] || die "--enable-dev cannot be combined with --candidate"
      MODE="candidate"
      CANDIDATE="$2"
      shift 2
      ;;
    --expected-sha256)
      (($# >= 2)) || die "--expected-sha256 requires a SHA-256 digest"
      EXPECTED_SHA="$2"
      shift 2
      ;;
    --no-start)
      NO_START="1"
      shift
      ;;
    --rollback)
      [[ "$MODE" == "latest" && -z "$CANDIDATE" ]] || die "--rollback cannot be combined with an install mode"
      [[ "$ENABLE_DEV" == "0" && "$DEV_MODE" == "0" ]] || die "--rollback cannot be combined with --dev or --enable-dev"
      MODE="rollback"
      shift
      ;;
    --dev)
      [[ "$ENABLE_DEV" == "0" ]] || die "--dev cannot be combined with --enable-dev"
      [[ "$MODE" != "rollback" ]] || die "--dev cannot be combined with --rollback"
      DEV_MODE="1"
      shift
      ;;
    --enable-dev)
      [[ "$MODE" == "latest" && -z "$CANDIDATE" && -z "$EXPECTED_SHA" && "$DEV_MODE" == "0" ]] \
        || die "--enable-dev cannot be combined with an install mode, --dev or --rollback"
      ENABLE_DEV="1"
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *) die "unknown option: $1 (use --help)" ;;
  esac
done

# ---------------------------------------------------------------------------
# 弱网传输策略（全部可用环境变量覆盖；非法值在任何网络/文件变更前 fail-closed）
#
#   连接 120s；API 元数据 300s；校验文件 600s；wheel/uv 大文件默认不限总时长(0)
#   300s 无有效传输（--speed-limit 1 --speed-time 300）才判停滞并重试
#   默认 10 次有界退避重试；永久 4xx 不重试；大文件断点续传
# ---------------------------------------------------------------------------
CONNECT_TIMEOUT="${LFL_INSTALL_CONNECT_TIMEOUT:-120}"
API_TIMEOUT="${LFL_INSTALL_API_TIMEOUT:-300}"
CHECKSUM_TIMEOUT="${LFL_INSTALL_CHECKSUM_TIMEOUT:-600}"
DOWNLOAD_TIMEOUT="${LFL_INSTALL_DOWNLOAD_TIMEOUT:-0}"
STALL_TIMEOUT="${LFL_INSTALL_STALL_TIMEOUT:-300}"
STALL_SPEED="${LFL_INSTALL_STALL_SPEED:-1}"
RETRIES="${LFL_INSTALL_RETRIES:-10}"
RETRY_DELAY="${LFL_INSTALL_RETRY_DELAY:-2}"
UV_HTTP_TIMEOUT_DEFAULT="${LFL_INSTALL_UV_HTTP_TIMEOUT:-300}"
UV_HTTP_RETRIES_DEFAULT="${LFL_INSTALL_UV_HTTP_RETRIES:-10}"

require_non_negative_int() {
  [[ "$2" =~ ^[0-9]+$ ]] || die "invalid $1 value '$2'; expected a non-negative integer"
}
require_non_negative_int LFL_INSTALL_CONNECT_TIMEOUT "$CONNECT_TIMEOUT"
require_non_negative_int LFL_INSTALL_API_TIMEOUT "$API_TIMEOUT"
require_non_negative_int LFL_INSTALL_CHECKSUM_TIMEOUT "$CHECKSUM_TIMEOUT"
require_non_negative_int LFL_INSTALL_DOWNLOAD_TIMEOUT "$DOWNLOAD_TIMEOUT"
require_non_negative_int LFL_INSTALL_STALL_TIMEOUT "$STALL_TIMEOUT"
require_non_negative_int LFL_INSTALL_STALL_SPEED "$STALL_SPEED"
require_non_negative_int LFL_INSTALL_RETRIES "$RETRIES"
require_non_negative_int LFL_INSTALL_RETRY_DELAY "$RETRY_DELAY"
require_non_negative_int LFL_INSTALL_UV_HTTP_TIMEOUT "$UV_HTTP_TIMEOUT_DEFAULT"
require_non_negative_int LFL_INSTALL_UV_HTTP_RETRIES "$UV_HTTP_RETRIES_DEFAULT"
if [[ -n "${LFL_INSTALL_CACHE_DIR:-}" && "$LFL_INSTALL_CACHE_DIR" != /* ]]; then
  die "invalid LFL_INSTALL_CACHE_DIR '$LFL_INSTALL_CACHE_DIR'; expected an absolute path"
fi

[[ "$(uname -s)" == "Linux" ]] || die "Linux only; no files were changed"
case "$(uname -m)" in
  x86_64|aarch64) ;;
  *) die "unsupported CPU architecture: $(uname -m); supported: x86_64 and aarch64" ;;
esac
command -v getconf >/dev/null 2>&1 || die "getconf is required to identify the Linux C library"
LIBC_VERSION="$(getconf GNU_LIBC_VERSION 2>/dev/null || true)"
[[ "$LIBC_VERSION" == glibc\ * ]] || die "this installer currently supports glibc-based Linux (for example Ubuntu/Debian), not musl/unknown libc"
[[ "$(id -u)" != "0" ]] || die "run as a normal user, not root; sudo is not required"
[[ -n "${HOME:-}" && "$HOME" == /* && -d "$HOME" ]] || die "HOME must be an existing absolute directory"
command -v sha256sum >/dev/null 2>&1 || die "sha256sum is required"
command -v python3 >/dev/null 2>&1 || die "python3 is required for release metadata; Python 3.13 is installed by uv"

if [[ -n "$REQUESTED_VERSION" ]] && ! valid_version "$REQUESTED_VERSION"; then
  die "invalid version '$REQUESTED_VERSION'; expected MAJOR.MINOR.PATCH"
fi
if [[ "$MODE" == "candidate" ]]; then
  [[ -n "$EXPECTED_SHA" && "$EXPECTED_SHA" =~ ^[0-9a-fA-F]{64}$ ]] || die "--candidate requires a 64-character --expected-sha256"
elif [[ -n "$EXPECTED_SHA" ]]; then
  die "--expected-sha256 is only valid with --candidate"
fi

# ---------------------------------------------------------------------------
# 可选开发模式（--dev 首次 / --enable-dev 已有安装）
#
# 标准 Wheel 安装路径完全不变；开发模式只在 $LFL_HOME/dev 下准备独立的 Git
# 源码工作区与开发依赖，绝不改写生产 release、版本指针、启动器或 systemd 单元，
# 也绝不自动安装 Host 侧组件。来源与版本可核验；带凭据的私有仓库 URL 一律拒绝，
# 凭据只能走 git credential helper / SSH agent / GIT_ASKPASS，绝不写入配置或输出。
# ---------------------------------------------------------------------------
DEV_SOURCE_URL="${LFL_DEV_SOURCE_URL:-https://github.com/${REPO_OWNER}/${REPO_NAME}.git}"
DEV_SOURCE_REF_INPUT="${LFL_DEV_SOURCE_REF:-}"
DEV_ALLOW_FILE_SOURCE="${LFL_DEV_SOURCE_ALLOW_FILE:-0}"

validate_dev_source_url() {
  python3 - "$1" "$DEV_ALLOW_FILE_SOURCE" <<'PY'
import re, sys

url, allow_file = sys.argv[1], sys.argv[2]
if not url or url != url.strip() or any(ch.isspace() or ord(ch) < 32 for ch in url):
    raise SystemExit("refusing an invalid development source URL")
if url.startswith("-"):
    raise SystemExit("refusing a development source URL that looks like an option")
if url.startswith("https://"):
    authority = url[len("https://"):].split("/", 1)[0]
    if "@" in authority:
        raise SystemExit(
            "refusing a development source URL with embedded credentials; "
            "use a git credential helper, SSH agent or GIT_ASKPASS instead"
        )
    if not authority:
        raise SystemExit("refusing a development source URL without a host")
    raise SystemExit(0)
if url.startswith("ssh://"):
    authority = url[len("ssh://"):].split("/", 1)[0]
    userinfo = authority.rsplit("@", 1)[0] if "@" in authority else ""
    if ":" in userinfo:
        raise SystemExit(
            "refusing a development source URL with embedded credentials; use an SSH agent instead"
        )
    raise SystemExit(0)
if re.fullmatch(r"[A-Za-z0-9._-]+@[A-Za-z0-9._-]+:[^\s]+", url):
    raise SystemExit(0)
if url.startswith("file://") and allow_file == "1":
    raise SystemExit(0)
raise SystemExit(
    "refusing an unsupported development source URL scheme; use https://, ssh:// or "
    "git@host:path, or set LFL_DEV_SOURCE_ALLOW_FILE=1 for a local file:// mirror"
)
PY
}

validate_dev_ref() {
  python3 - "$1" <<'PY'
import re, sys

ref = sys.argv[1]
if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,119}", ref) or ".." in ref or ref.endswith("/"):
    raise SystemExit("refusing an unsafe development source ref")
PY
}

if [[ "$DEV_MODE" == "1" || "$ENABLE_DEV" == "1" ]]; then
  command -v git >/dev/null 2>&1 || die "git is required for the development workspace; no files were changed"
  validate_dev_source_url "$DEV_SOURCE_URL" || die "invalid LFL_DEV_SOURCE_URL; no files were changed"
  if [[ -n "$DEV_SOURCE_REF_INPUT" ]]; then
    validate_dev_ref "$DEV_SOURCE_REF_INPUT" || die "invalid LFL_DEV_SOURCE_REF; no files were changed"
  fi
fi

if [[ -n "${LFL_HOME:-}" ]]; then
  ROOT_INPUT="$LFL_HOME"
elif [[ -n "${XDG_DATA_HOME:-}" && "$XDG_DATA_HOME" == /* ]]; then
  ROOT_INPUT="$XDG_DATA_HOME/lfl"
else
  ROOT_INPUT="$HOME/.local/share/lfl"
fi
ROOT="$(python3 - "$ROOT_INPUT" <<'PY'
import os, sys
print(os.path.abspath(os.path.expanduser(sys.argv[1])))
PY
)"
BIN_DIR="$HOME/.local/bin"
LAUNCHER="$BIN_DIR/lfl"
RELEASES="$ROOT/releases"
ACTIVE_FILE="$ROOT/.LFL-active-version"
PREVIOUS_FILE="$ROOT/.LFL-previous-version"
LOCK_DIR="$ROOT/.linux-install.lock"
LEGACY_LAUNCHER="$ROOT/.linux-legacy-lfl-launcher"
# 跨运行保留的下载缓存：条目名就是官方 SHA-256，命中前必须重新校验摘要。
if [[ -n "${LFL_INSTALL_CACHE_DIR:-}" ]]; then
  CACHE_DIR="$LFL_INSTALL_CACHE_DIR"
else
  CACHE_DIR="$ROOT/cache/downloads"
fi
# 同一缓存目录可被多个 LFL_HOME 共享：下载分片按 ROOT 隔离（互不追加破坏），
# 已校验条目按摘要命名并原子发布，命中前一律重新校验摘要。
ROOT_ID="$(printf '%s' "$ROOT" | sha256sum | cut -c1-16)"
ROOT_CREATED="0"

if [[ "$MODE" == "rollback" ]]; then
  [[ -d "$ROOT" && ! -L "$ROOT" ]] || die "no managed LFL install found at $ROOT"
elif [[ -e "$ROOT" || -L "$ROOT" ]]; then
  [[ -d "$ROOT" && ! -L "$ROOT" ]] || die "LFL_HOME must be a real directory, not a symlink or non-directory: $ROOT"
fi

LAUNCHER_KIND="none"
if [[ -e "$LAUNCHER" || -L "$LAUNCHER" ]]; then
  if [[ -f "$LAUNCHER" && ! -L "$LAUNCHER" ]] && grep -Fqx '# LFL_LINUX_LAUNCHER_V1' "$LAUNCHER"; then
    grep -Fqx "# LFL_LINUX_INSTALL_ROOT: $ROOT" "$LAUNCHER" || die "$LAUNCHER belongs to a different LFL_HOME; set the original LFL_HOME to upgrade it"
    LAUNCHER_KIND="managed"
  elif [[ -L "$LAUNCHER" ]]; then
    LEGACY_TARGET="$(readlink -f "$LAUNCHER" 2>/dev/null || true)"
    case "$LEGACY_TARGET" in
      */uv/tools/llm-first-loop/*) LAUNCHER_KIND="legacy-uv" ;;
      *) die "refusing to overwrite an unmanaged launcher at $LAUNCHER" ;;
    esac
  else
    die "refusing to overwrite an unmanaged file at $LAUNCHER"
  fi
fi

TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/lfl-linux-install.XXXXXX")"
chmod 700 "$TMP_DIR"
NEW_RELEASE_DIR=""
LOCK_HELD="0"
LAUNCHER_CREATED="0"
LEGACY_BACKUP_CREATED="0"
POINTER_TRANSACTION_STARTED="0"
POINTER_ACTIVE_ATTEMPTED="0"
POINTER_PREVIOUS_ATTEMPTED="0"
cleanup() {
  local rc=$?
  if [[ -n "$NEW_RELEASE_DIR" && -f "$NEW_RELEASE_DIR/.installer-incomplete" ]]; then
    local active="" previous=""
    [[ ! -f "$ACTIVE_FILE" ]] || active="$(cat "$ACTIVE_FILE" 2>/dev/null || true)"
    [[ ! -f "$PREVIOUS_FILE" ]] || previous="$(cat "$PREVIOUS_FILE" 2>/dev/null || true)"
    local incomplete_version="${NEW_RELEASE_DIR##*/LFL-}"
    if [[ "$active" != "$incomplete_version" && "$previous" != "$incomplete_version" ]]; then
      python3 - "$NEW_RELEASE_DIR" "$ROOT/releases" <<'PY'
import os, shutil, sys
target, parent = map(os.path.abspath, sys.argv[1:])
if os.path.dirname(target) == parent and os.path.basename(target).startswith("LFL-"):
    shutil.rmtree(target)
PY
    fi
  fi
  if [[ "$rc" != "0" && "$POINTER_TRANSACTION_STARTED" == "1" ]]; then
    local restore_failed="0"
    if [[ "$POINTER_ACTIVE_ATTEMPTED" == "1" ]]; then
      if [[ -n "${CURRENT_VERSION:-}" ]]; then
        write_pointer "$ACTIVE_FILE" "$CURRENT_VERSION" || restore_failed="1"
      else
        rm -f -- "$ACTIVE_FILE" || restore_failed="1"
      fi
    fi
    if [[ "$POINTER_PREVIOUS_ATTEMPTED" == "1" ]]; then
      if [[ -n "${OLD_PREVIOUS:-}" ]]; then
        write_pointer "$PREVIOUS_FILE" "$OLD_PREVIOUS" || restore_failed="1"
      else
        rm -f -- "$PREVIOUS_FILE" || restore_failed="1"
      fi
    fi
    if [[ "$restore_failed" == "1" ]]; then
      printf 'LFL installer: pointer transaction failed and automatic pointer restoration was incomplete; inspect %s and %s\n' "$ACTIVE_FILE" "$PREVIOUS_FILE" >&2
    fi
  fi
  if [[ "$rc" != "0" && "$LAUNCHER_CREATED" == "1" ]]; then
    rm -f -- "$LAUNCHER"
  fi
  if [[ "$rc" != "0" && "$LEGACY_BACKUP_CREATED" == "1" && -L "$LEGACY_LAUNCHER" ]]; then
    rm -f -- "$LAUNCHER"
    mv -- "$LEGACY_LAUNCHER" "$LAUNCHER" 2>/dev/null || true
  fi
  python3 - "$TMP_DIR" <<'PY'
import os, shutil, sys
path = os.path.abspath(sys.argv[1])
if os.path.basename(path).startswith("lfl-linux-install.") and os.path.dirname(path) == os.path.abspath(os.environ.get("TMPDIR", "/tmp")):
    shutil.rmtree(path)
PY
  # 本次新建的 LFL_HOME 若在失败后只剩锁/空缓存，必须整体撤销，保持
  # 「失败不留安装状态」契约；一旦缓存里有分片或条目则保留，供下次续传。
  # 仅在本进程持有安装锁且确为本次创建时清理：acquire_lock 失败后绝不能删除
  # 其他进程的锁与数据。
  if [[ "$rc" != "0" && "$ROOT_CREATED" == "1" && "$LOCK_HELD" == "1" ]]; then
    python3 - "$ROOT" <<'PY'
import os, shutil, sys
root = os.path.abspath(sys.argv[1])
if os.path.islink(root) or not os.path.isdir(root):
    raise SystemExit(0)
try:
    if os.lstat(root).st_uid != os.getuid():
        raise SystemExit(0)
    entries = set(os.listdir(root))
except OSError:
    raise SystemExit(0)
if not entries <= {".linux-install.lock", "cache"}:
    raise SystemExit(0)
cache = os.path.join(root, "cache")
if os.path.isdir(cache) and not os.path.islink(cache):
    for _base, dirs, files in os.walk(cache):
        if files or dirs:
            raise SystemExit(0)
shutil.rmtree(root)
PY
  fi
  # Keep the lock until every failure-cleanup mutation is complete.
  if [[ "$LOCK_HELD" == "1" ]]; then
    rmdir "$LOCK_DIR" 2>/dev/null || true
  fi
  return "$rc"
}
trap cleanup EXIT

read_pointer() {
  python3 - "$ROOT" "$1" <<'PY'
import os, re, sys
root, path = map(os.path.abspath, sys.argv[1:])
if os.path.dirname(path) != root or os.path.basename(path) not in {".LFL-active-version", ".LFL-previous-version"}:
    raise SystemExit("unsafe version pointer path")
if os.path.islink(path):
    raise SystemExit("refusing symlinked version pointer: " + path)
if not os.path.isfile(path):
    raise SystemExit(1)
with open(path, encoding="ascii") as stream:
    value = stream.read()
match = re.fullmatch(r"([0-9]+\.[0-9]+\.[0-9]+)\n?", value)
if not match:
    raise SystemExit("invalid version pointer in " + path)
print(match.group(1), end="")
PY
}

write_pointer() {
  python3 - "$ROOT" "$1" "$2" <<'PY'
import os, re, tempfile, sys
root, target, value = sys.argv[1:]
root, target = map(os.path.abspath, (root, target))
if os.path.islink(root) or not os.path.isdir(root):
    raise SystemExit("unsafe LFL_HOME while updating version pointer")
if os.path.dirname(target) != root or os.path.basename(target) not in {".LFL-active-version", ".LFL-previous-version"}:
    raise SystemExit("unsafe version pointer path")
if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", value):
    raise SystemExit("refusing invalid version pointer value")
if os.path.islink(target) or (os.path.lexists(target) and not os.path.isfile(target)):
    raise SystemExit("refusing unsafe version pointer target")
fd, temporary = tempfile.mkstemp(prefix=".pointer.", dir=root)
try:
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, "w", encoding="ascii") as stream:
        stream.write(value + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, target)
    directory_fd = os.open(root, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)
finally:
    if os.path.exists(temporary):
        os.unlink(temporary)
PY
}

check_json_ok() {
  python3 -c 'import json,sys; value=json.load(sys.stdin); sys.exit(0 if value.get("ok") is True else 1)'
}

wheel_version() {
  python3 - "$1" <<'PY'
import email, re, sys, zipfile
with zipfile.ZipFile(sys.argv[1]) as archive:
    names = [n for n in archive.namelist() if n.endswith(".dist-info/METADATA")]
    if len(names) != 1:
        raise SystemExit("wheel must contain exactly one dist-info/METADATA")
    metadata = email.message_from_bytes(archive.read(names[0]))
    name = (metadata.get("Name") or "").lower().replace("_", "-")
    version = metadata.get("Version") or ""
    if name != "llm-first-loop" or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
        raise SystemExit("wheel must be llm-first-loop with a stable MAJOR.MINOR.PATCH version")
    print(version)
PY
}

verify_release_dir() {
  local directory="$1" version="$2" allow_incomplete="${3:-0}" output
  [[ -d "$directory" && ! -L "$directory" ]] || die "release directory is missing or unsafe: $directory"
  if [[ -f "$directory/.installer-incomplete" && "$allow_incomplete" != "1" ]]; then
    die "incomplete release found at $directory"
  fi
  [[ -f "$directory/.installer-wheel.sha256" && ! -L "$directory/.installer-wheel.sha256" ]] || die "release integrity record missing: $directory"
  (cd "$directory" && sha256sum --check --status .installer-wheel.sha256) || die "retained wheel checksum failed for LFL $version"
  [[ -x "$directory/venv/bin/lfl" && -x "$directory/venv/bin/python" ]] || die "release executable missing: $directory"
  output="$(env LFL_HOME="$ROOT" PYTHONNOUSERSITE=1 "$directory/venv/bin/lfl" --version 2>&1)" || die "release version check failed: $output"
  [[ "$output" == *"$version"* ]] || die "release reports unexpected version (expected $version): $output"
  output="$(env LFL_HOME="$ROOT" PYTHONNOUSERSITE=1 "$directory/venv/bin/lfl" check-install 2>&1)" || die "release resource check failed: $output"
  printf '%s' "$output" | check_json_ok || die "release resource check did not report ok=true: $output"
}

assert_no_managed_lfl_processes() {
  local process_list line pid
  command -v ps >/dev/null 2>&1 || die "cannot verify running LFL processes because ps is unavailable; stop them manually before upgrading"
  process_list="$(ps -eo pid=,args=)" || die "cannot verify running LFL processes; stop them manually before upgrading"
  while IFS= read -r line; do
    [[ -n "$line" ]] || continue
    pid="${line#"${line%%[![:space:]]*}"}"
    pid="${pid%%[[:space:]]*}"
    [[ "$pid" =~ ^[0-9]+$ ]] || continue
    [[ "$pid" != "$$" && "$pid" != "$PPID" ]] || continue
    case "$line" in
      *"$ROOT/releases/LFL-"*"/venv/bin/"*|*"/uv/tools/llm-first-loop/"*)
        die "an LFL process is still running (pid $pid); stop it before upgrading or rolling back"
        ;;
    esac
  done <<< "$process_list"
}

prepare_root() {
  python3 - "$ROOT" <<'PY'
import os, sys
root = os.path.abspath(sys.argv[1])
if os.path.lexists(root) and os.path.islink(root):
    raise SystemExit("LFL_HOME must not be a symlink")
created = not os.path.exists(root)
os.makedirs(root, mode=0o700, exist_ok=True)
st = os.stat(root)
if not os.path.isdir(root) or st.st_uid != os.getuid():
    raise SystemExit("LFL_HOME must be a directory owned by the current user")
os.chmod(root, 0o700)
print("1" if created else "0")
PY
}

acquire_lock() {
  if [[ -e "$LOCK_DIR" || -L "$LOCK_DIR" ]]; then
    die "another LFL install/rollback/uninstall may be running (lock exists: $LOCK_DIR)"
  fi
  mkdir -m 700 -- "$LOCK_DIR" || die "could not acquire installer lock"
  LOCK_HELD="1"
}

# 下载必须发生在锁内：并发运行的两个安装器不得写坏同一个缓存分片。
prepare_root_and_lock() {
  local created
  created="$(prepare_root)" || die "could not prepare LFL_HOME at $ROOT"
  if [[ "$created" == "1" ]]; then ROOT_CREATED="1"; fi
  acquire_lock
}

CURL_RC="0"
CURL_HTTP_CODE=""
FETCH_ERROR=""

run_curl() {
  local mode="$1" url="$2" out="$3" resume="${4:-0}" rc=0 code=""
  local -a args=(
    --proto '=https' --proto-redir '=https' --tlsv1.2
    --connect-timeout "$CONNECT_TIMEOUT"
    -w '%{http_code}'
  )
  case "$mode" in
    api) args+=(--max-time "$API_TIMEOUT" -sSL) ;;
    checksum) args+=(--max-time "$CHECKSUM_TIMEOUT" -fL -S) ;;
    large)
      args+=(
        --max-time "$DOWNLOAD_TIMEOUT"
        --speed-limit "$STALL_SPEED" --speed-time "$STALL_TIMEOUT"
        -fL -S --progress-bar
      )
      ;;
    *) die "internal error: unknown transfer mode $mode" ;;
  esac
  if [[ "$mode" == "large" && "$resume" == "1" ]]; then
    args+=(-C -)
  fi
  code="$(curl "${args[@]}" -o "$out" "$url")" || rc=$?
  CURL_RC="$rc"
  CURL_HTTP_CODE="$code"
  return "$rc"
}

# 小文件（API 元数据 / 校验清单）：有界退避重试，永久 4xx 立即失败不重试。
# 只有 rc=0 且 HTTP 200 才算成功：api 模式不带 -f，429/5xx 也会 rc=0。
fetch_small() {
  local mode="$1" url="$2" out="$3" attempt=1 rc=0 code=""
  while :; do
    rc=0
    run_curl "$mode" "$url" "$out" 0 || rc=$?
    code="$CURL_HTTP_CODE"
    if [[ "$rc" == "0" && "$code" == "200" ]]; then return 0; fi
    # 永久性 4xx（408/429 除外）不重试；网络错误、408、429 与 5xx 有界重试。
    case "$code" in
      4??) [[ "$code" == "408" || "$code" == "429" ]] || return 1 ;;
    esac
    if (( attempt >= RETRIES )); then return 1; fi
    sleep "$(( RETRY_DELAY * attempt ))"
    attempt=$(( attempt + 1 ))
  done
}

ensure_cache_dir() {
  python3 - "$CACHE_DIR" <<'PY'
import os, stat, sys

path = os.path.abspath(sys.argv[1])

def world_replaceable(st):
    return bool(st.st_mode & stat.S_IWOTH) and not (st.st_mode & stat.S_ISVTX)

def group_writable(st):
    return bool(st.st_mode & stat.S_IWGRP) and not (st.st_mode & stat.S_ISVTX)

def check_ancestors(candidate):
    current = candidate
    while True:
        parent = os.path.dirname(current)
        if parent == current:
            return
        current = parent
        try:
            st = os.lstat(current)
        except OSError:
            return
        if stat.S_ISLNK(st.st_mode):
            try:
                container = os.lstat(os.path.dirname(current))
            except OSError:
                raise SystemExit("refusing a download cache under an unresolvable symlink: " + current)
            if world_replaceable(container):
                raise SystemExit("refusing a download cache under a replaceable symlink: " + current)
            continue
        if not stat.S_ISDIR(st.st_mode):
            raise SystemExit("download cache ancestor is not a directory: " + current)
        if world_replaceable(st):
            raise SystemExit("download cache ancestor can be replaced by other users: " + current)
        if group_writable(st):
            print(
                "LFL installer: warning: download cache ancestor is group-writable: " + current,
                file=sys.stderr,
            )

# 词法路径与解析后的真实路径都要检查：符号链接本身不可被他人替换才接受。
check_ancestors(path)
check_ancestors(os.path.realpath(path))

if os.path.islink(path):
    raise SystemExit("refusing a symlinked download cache: " + path)
if not os.path.exists(path):
    os.makedirs(path, mode=0o700, exist_ok=True)
st = os.lstat(path)
if not stat.S_ISDIR(st.st_mode):
    raise SystemExit("download cache is not a directory: " + path)
if st.st_uid != os.getuid():
    raise SystemExit("download cache is not owned by the current user: " + path)
os.chmod(path, 0o700)
PY
}

# 缓存条目必须重新校验：普通文件、非符号链接、本人属主、无硬链接、摘要匹配。
# 任何哈希之前都先做这组安全校验（分片与已发布条目共用）。
cache_entry_matches() {
  local file="$1" expected="$2" actual
  [[ -f "$file" && ! -L "$file" ]] || return 1
  python3 - "$file" <<'PY' || return 1
import os, stat, sys
st = os.lstat(sys.argv[1])
if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_nlink != 1:
    raise SystemExit(1)
PY
  actual="$(sha256sum "$file" | awk '{print $1}')"
  [[ "$actual" == "$expected" ]]
}

# 分片必须在 curl 写入之前就安全：普通文件、非符号链接、本人属主、无硬链接，
# 并收紧为私有权限。不安全时只删除该名字——绝不写穿符号链接或硬链接的另一端；
# 非普通文件（例如目录）一律拒绝，不做任何删除。
prepare_part_file() {
  python3 - "$1" <<'PY'
import os, stat, sys
path = sys.argv[1]
try:
    st = os.lstat(path)
except FileNotFoundError:
    print("absent")
    raise SystemExit(0)
if stat.S_ISLNK(st.st_mode):
    os.unlink(path)
    print("removed")
    raise SystemExit(0)
if not stat.S_ISREG(st.st_mode):
    raise SystemExit("refusing to use an unsafe download shard (not a regular file): " + path)
if st.st_uid != os.getuid() or st.st_nlink != 1:
    os.unlink(path)
    print("removed")
    raise SystemExit(0)
os.chmod(path, 0o600)
print("kept")
PY
}

publish_cache_entry() {
  python3 - "$1" "$2" <<'PY'
import os, stat, sys
part, target = sys.argv[1:]
st = os.lstat(part)
if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_nlink != 1:
    raise SystemExit("refusing to publish an unsafe cache entry")
os.chmod(part, 0o600)
if os.path.isdir(target) and not os.path.islink(target):
    raise SystemExit("refusing to replace a directory in the download cache: " + target)
os.replace(part, target)
PY
}

# 大文件（wheel / uv 归档）：断点续传 + 摘要绑定缓存。
fetch_large_asset() {
  local url="$1" dest="$2" expected="$3" label="$4"
  local cache_file="$CACHE_DIR/$expected" part="$CACHE_DIR/$expected.part.$ROOT_ID"
  local attempt=1 rc=0 code="" resume=1 part_state

  [[ "$expected" =~ ^[0-9a-f]{64}$ ]] || die "internal error: invalid expected digest for $label"

  # 本函数常在 `if !` 条件上下文中调用，set -e 被抑制：每个安全闸都必须显式失败。
  ensure_cache_dir || die "refusing to use an unsafe download cache at $CACHE_DIR"
  if cache_entry_matches "$cache_file" "$expected"; then
    cp -- "$cache_file" "$dest" || die "could not reuse the verified download for $label"
    return 0
  fi

  while :; do
    # 写入前先验证分片：不安全只删名字（绝不写穿），被删则本轮整片重下。
    part_state="$(prepare_part_file "$part")" || die "refusing to use an unsafe download shard at $part"
    if [[ "$part_state" == "removed" ]]; then resume=0; fi
    rc=0
    run_curl large "$url" "$part" "$resume" || rc=$?
    code="$CURL_HTTP_CODE"
    if [[ "$rc" == "0" && ( "$code" == "200" || "$code" == "206" ) ]]; then break; fi
    case "$code" in
      400|401|403|404|410) FETCH_ERROR="download"; return 1 ;;
    esac
    # 分片已完整（HTTP 416，curl rc=0）或服务器不支持 Range（curl 33/36）：
    # 先按官方摘要校验，命中即发布；否则删除分片，安全地完整重下。
    if [[ "$code" == "416" || "$rc" == "33" || "$rc" == "36" ]]; then
      if cache_entry_matches "$part" "$expected"; then break; fi
      rm -f -- "$part"
      resume=0
    fi
    if (( attempt >= RETRIES )); then FETCH_ERROR="download"; return 1; fi
    sleep "$(( RETRY_DELAY * attempt ))"
    attempt=$(( attempt + 1 ))
  done

  # 哈希与发布前再校验一次：传输期间分片可能被替换成不安全对象。
  if ! cache_entry_matches "$part" "$expected"; then
    rm -f -- "$part"
    FETCH_ERROR="checksum"
    return 1
  fi
  publish_cache_entry "$part" "$cache_file" || {
    rm -f -- "$part"
    FETCH_ERROR="download"
    return 1
  }
  if ! cp -- "$cache_file" "$dest"; then
    FETCH_ERROR="download"
    return 1
  fi
  return 0
}

# uv 自身的下载（Python 3.13 解释器与依赖）同步放宽，但不覆盖用户显式配置。
export_uv_network_policy() {
  export UV_HTTP_TIMEOUT="${UV_HTTP_TIMEOUT:-$UV_HTTP_TIMEOUT_DEFAULT}"
  export UV_HTTP_RETRIES="${UV_HTTP_RETRIES:-$UV_HTTP_RETRIES_DEFAULT}"
}

resolve_release() {
  local api_url="$1" requested="$2" http_code metadata json_path api_failed=0
  command -v curl >/dev/null 2>&1 || die "curl is required to download a published release"
  json_path="$TMP_DIR/release.json"
  fetch_small api "$api_url" "$json_path" || api_failed=1
  http_code="$CURL_HTTP_CODE"
  # 永久 404 保留原有文案；可恢复状态（429/5xx）耗尽重试后如实回报状态码。
  if [[ "$http_code" == "404" ]]; then
    if [[ -n "$requested" ]]; then die "no published stable release v$requested exists yet; no files were changed"; fi
    die "no published stable release exists yet; drafts are not installable, and no files were changed"
  fi
  if [[ "$api_failed" == "1" ]]; then
    if [[ "$http_code" =~ ^[0-9]{3}$ && "$http_code" != "000" ]]; then
      die "GitHub release API returned HTTP $http_code; no files were changed"
    fi
    die "could not reach the official GitHub release API"
  fi
  if [[ "$http_code" != "200" ]]; then
    die "GitHub release API returned HTTP $http_code; no files were changed"
  fi
  metadata="$(python3 - "$json_path" "$requested" <<'PY'
import json, re, sys
with open(sys.argv[1], encoding="utf-8") as f:
    release = json.load(f)
requested = sys.argv[2]
tag = release.get("tag_name", "")
if release.get("draft") or release.get("prerelease"):
    raise SystemExit("refusing draft or prerelease release")
version = tag[1:] if tag.startswith("v") else tag
if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
    raise SystemExit("release tag is not a stable MAJOR.MINOR.PATCH version")
if requested and version != requested:
    raise SystemExit("release tag does not match requested version")
wheel = f"llm_first_loop-{version}-py3-none-any.whl"
assets = {a.get("name"): a.get("browser_download_url", "") for a in release.get("assets", [])}
base = f"https://github.com/deyi2026/llm-first-loop/releases/download/{tag}/"
wheel_url, sums_url = assets.get(wheel, ""), assets.get("SHA256SUMS", "")
if not wheel_url.startswith(base) or not sums_url.startswith(base):
    raise SystemExit("official release is missing the expected wheel or SHA256SUMS asset")
print("\t".join((version, wheel_url, sums_url)))
PY
)" || die "release metadata is invalid or missing the expected wheel/SHA256SUMS"
  IFS=$'\t' read -r RELEASE_VERSION WHEEL_URL SUMS_URL <<< "$metadata"
  [[ -n "$RELEASE_VERSION" && -n "$WHEEL_URL" && -n "$SUMS_URL" ]] || die "could not parse official release metadata"
  WHEEL_NAME="llm_first_loop-${RELEASE_VERSION}-py3-none-any.whl"
  fetch_small checksum "$SUMS_URL" "$TMP_DIR/SHA256SUMS" || die "could not download release SHA256SUMS"
  EXPECTED_SHA="$(python3 - "$TMP_DIR/SHA256SUMS" "$WHEEL_NAME" <<'PY'
import re, sys
matches = []
for line in open(sys.argv[1], encoding="utf-8"):
    match = re.fullmatch(r"([0-9a-fA-F]{64})\s+\*?(.+?)\s*", line.rstrip("\n"))
    if match and match.group(2) == sys.argv[2]:
        matches.append(match.group(1).lower())
if len(matches) != 1:
    raise SystemExit("SHA256SUMS must contain exactly one entry for the release wheel")
print(matches[0])
PY
)" || die "could not read the release wheel checksum"
  WHEEL_PATH="$TMP_DIR/$WHEEL_NAME"
  if ! fetch_large_asset "$WHEEL_URL" "$WHEEL_PATH" "$EXPECTED_SHA" "the release wheel"; then
    case "$FETCH_ERROR" in
      checksum) die "release wheel SHA-256 mismatch; no active version was changed" ;;
      *) die "could not download release wheel" ;;
    esac
  fi
  SOURCE_DESCRIPTION="release:$RELEASE_VERSION"
}

bootstrap_uv() {
  local uv_bin asset asset_dir metadata http_code expected actual uv_tmp uv_api_failed=0
  uv_bin="$(command -v uv || true)"
  if [[ -n "$uv_bin" ]]; then
    printf '%s' "$uv_bin"
    return 0
  fi
  if [[ -x "$ROOT/.tools/uv" && ! -L "$ROOT/.tools/uv" ]]; then
    printf '%s' "$ROOT/.tools/uv"
    return 0
  fi
  command -v curl >/dev/null 2>&1 || die "curl is required to download the official uv runtime"
  [[ ! -e "$ROOT/.tools/uv" && ! -L "$ROOT/.tools/uv" ]] || die "refusing to overwrite an unsafe existing uv bootstrap"
  case "$(uname -m)" in
    x86_64) asset="uv-x86_64-unknown-linux-gnu.tar.gz"; asset_dir="uv-x86_64-unknown-linux-gnu" ;;
    aarch64) asset="uv-aarch64-unknown-linux-gnu.tar.gz"; asset_dir="uv-aarch64-unknown-linux-gnu" ;;
    *) die "cannot bootstrap uv for architecture $(uname -m)" ;;
  esac
  fetch_small api "https://api.github.com/repos/astral-sh/uv/releases/latest" "$TMP_DIR/uv-release.json" || uv_api_failed=1
  http_code="$CURL_HTTP_CODE"
  if [[ "$uv_api_failed" == "1" ]]; then
    if [[ "$http_code" =~ ^[0-9]{3}$ && "$http_code" != "000" ]]; then
      die "official uv release API returned HTTP $http_code"
    fi
    die "could not reach the official uv release API"
  fi
  [[ "$http_code" == "200" ]] || die "official uv release API returned HTTP $http_code"
  metadata="$(python3 - "$TMP_DIR/uv-release.json" "$asset" <<'PY'
import json, sys
with open(sys.argv[1], encoding="utf-8") as f:
    release = json.load(f)
tag = release.get("tag_name", "")
base = f"https://github.com/astral-sh/uv/releases/download/{tag}/"
assets = {a.get("name"): a.get("browser_download_url", "") for a in release.get("assets", [])}
name = sys.argv[2]
archive, checksum = assets.get(name, ""), assets.get(name + ".sha256", "")
if not archive.startswith(base) or not checksum.startswith(base):
    raise SystemExit("official uv release is missing the archive or SHA-256 asset")
print("\t".join((archive, checksum)))
PY
)" || die "could not resolve the official uv Linux binary"
  IFS=$'\t' read -r archive_url checksum_url <<< "$metadata"
  fetch_small checksum "$checksum_url" "$TMP_DIR/uv.sha256" || die "could not download uv checksum"
  expected="$(python3 - "$TMP_DIR/uv.sha256" <<'PY'
import re, sys
text = open(sys.argv[1], encoding="utf-8").read()
match = re.search(r"\b([0-9a-fA-F]{64})\b", text)
if not match:
    raise SystemExit("uv checksum asset did not contain a SHA-256 digest")
print(match.group(1).lower())
PY
)" || die "could not parse uv checksum"
  if ! fetch_large_asset "$archive_url" "$TMP_DIR/uv.tar.gz" "$expected" "the official uv archive"; then
    case "$FETCH_ERROR" in
      checksum) die "official uv archive checksum mismatch" ;;
      *) die "could not download the official uv binary" ;;
    esac
  fi
  actual="$(sha256sum "$TMP_DIR/uv.tar.gz" | awk '{print $1}')"
  [[ "$actual" == "$expected" ]] || die "official uv archive checksum mismatch"
  if [[ -e "$ROOT/.tools" || -L "$ROOT/.tools" ]]; then
    [[ -d "$ROOT/.tools" && ! -L "$ROOT/.tools" ]] || die "refusing to write uv into an unsafe .tools path"
  else
    mkdir -m 700 -- "$ROOT/.tools"
  fi
  [[ ! -e "$ROOT/.tools/uv" && ! -L "$ROOT/.tools/uv" ]] || die "uv destination already exists; refusing to overwrite it"
  uv_tmp="$TMP_DIR/uv.new"
  tar -xOzf "$TMP_DIR/uv.tar.gz" "$asset_dir/uv" > "$uv_tmp" || die "could not extract the uv executable"
  chmod 755 "$uv_tmp"
  mv -- "$uv_tmp" "$ROOT/.tools/uv"
  printf '%s' "$ROOT/.tools/uv"
}

install_launcher() {
  local launcher_temp
  if [[ "$LAUNCHER_KIND" == "managed" ]]; then
    return 0
  fi
  mkdir -p -- "$BIN_DIR"
  if [[ "$LAUNCHER_KIND" == "legacy-uv" ]]; then
    [[ ! -e "$LEGACY_LAUNCHER" && ! -L "$LEGACY_LAUNCHER" ]] || die "legacy launcher backup already exists; refusing to overwrite it"
    "$LAUNCHER" --version >/dev/null 2>&1 || die "existing uv tool launcher does not run; refusing automatic migration"
    "$LAUNCHER" check-install >/dev/null 2>&1 || die "existing uv tool installation failed check-install; refusing automatic migration"
    cp -P -- "$LAUNCHER" "$LEGACY_LAUNCHER"
    LEGACY_BACKUP_CREATED="1"
  fi
  launcher_temp="$BIN_DIR/.lfl-installer-$$"
  python3 - "$ROOT" "$launcher_temp" <<'PY'
import os, shlex, sys
root, path = sys.argv[1:]
quoted = shlex.quote(root)
text = f'''#!/bin/sh
# LFL_LINUX_LAUNCHER_V1
# LFL_LINUX_INSTALL_ROOT: {root}
set -eu
INSTALL_ROOT={quoted}
ACTIVE_FILE="$INSTALL_ROOT/.LFL-active-version"
if [ ! -f "$ACTIVE_FILE" ]; then
  echo "LFL is not fully installed. Re-run the official Linux installer." >&2
  exit 1
fi
IFS= read -r VERSION < "$ACTIVE_FILE" || true
case "$VERSION" in
  ''|*[!0-9.]* ) echo "LFL active-version pointer is invalid." >&2; exit 1 ;;
esac
APP="$INSTALL_ROOT/releases/LFL-$VERSION"
if [ ! -x "$APP/venv/bin/lfl" ]; then
  echo "LFL release $VERSION is incomplete. Use the official installer or --rollback." >&2
  exit 1
fi
exec "$APP/venv/bin/lfl" "$@"
'''
with open(path, "w", encoding="utf-8") as f:
    f.write(text)
os.chmod(path, 0o755)
PY
  mv -f -- "$launcher_temp" "$LAUNCHER"
  if [[ "$LAUNCHER_KIND" == "none" ]]; then
    LAUNCHER_CREATED="1"
  fi
}

install_system_units() {
  # DESIGN-20261107 §4.1/§4.2（v0.2）：三服务 systemd user units 与稳定启动器
  # LFL_HOME/bin/lfl-service。systemd --user 不可用时跳过 units（不视为安装失败）；
  # 生成后由 Python 侧 systemd-analyze --user verify 校验，失败即 fail-closed。
  local output
  local start_args=()
  [[ "$NO_START" != "1" ]] || start_args=(--no-start)
  command -v systemctl >/dev/null 2>&1 || {
    printf 'LFL installer: systemctl not found; skipping systemd user units.\n'
    return 0
  }
  systemctl --user show-environment >/dev/null 2>&1 || {
    printf 'LFL installer: systemd --user manager unavailable; skipping user units.\n'
    return 0
  }
  output="$(env LFL_HOME="$ROOT" PYTHONNOUSERSITE=1 \
    "$RELEASE_DIR/venv/bin/python" -m llm_loop.runtime.installation \
    install-units --lfl-home "$ROOT" --home "$HOME" "${start_args[@]}" 2>&1)" \
    || die "systemd user unit installation failed: $output"
  printf '%s\n' "$output"
}

# ---------------------------------------------------------------------------
# 开发工作区实现（仅 --dev / --enable-dev 调用；生产安装状态只读）
# ---------------------------------------------------------------------------
DEV_ROOT=""
DEV_SRC=""
DEV_VENV=""
DEV_HOME_DIR=""
DEV_LAUNCHER=""
DEV_RECORD=""

dev_paths_init() {
  DEV_ROOT="$ROOT/dev"
  DEV_SRC="$DEV_ROOT/src"
  DEV_VENV="$DEV_ROOT/venv"
  DEV_HOME_DIR="$DEV_ROOT/home"
  DEV_LAUNCHER="$DEV_ROOT/bin/lfl"
  DEV_RECORD="$DEV_ROOT/.lfl-dev-source.json"
}

dev_ensure_private_dir() {
  python3 - "$1" <<'PY'
import os, stat, sys

path = os.path.abspath(sys.argv[1])
if os.path.islink(path):
    raise SystemExit("refusing a symlinked development path: " + path)
if not os.path.exists(path):
    os.makedirs(path, mode=0o700, exist_ok=True)
st = os.lstat(path)
if not stat.S_ISDIR(st.st_mode):
    raise SystemExit("development path is not a directory: " + path)
if st.st_uid != os.getuid():
    raise SystemExit("development path is not owned by the current user: " + path)
os.chmod(path, 0o700)
PY
}

dev_read_record() {
  python3 - "$DEV_RECORD" <<'PY'
import json, os, sys

path = sys.argv[1]
if os.path.islink(path) or not os.path.isfile(path):
    raise SystemExit(1)
with open(path, encoding="utf-8") as stream:
    record = json.load(stream)
print(chr(9).join(str(record.get(key, "")) for key in ("source_url", "ref", "commit")))
PY
}

# 失败时只撤销本次运行自己创建的路径（由 dev_note_created 记录）；已有安装的源码树、
# 虚拟环境、开发数据与来源记录永不删除。
DEV_CREATED_PATHS=()

dev_note_created() {
  [[ -e "$1" || -L "$1" ]] || DEV_CREATED_PATHS+=("$1")
}

dev_cleanup_created_source() {
  python3 - "$DEV_ROOT" "${DEV_CREATED_PATHS[@]}" <<'PY'
import os, shutil, stat, sys

root = os.path.abspath(sys.argv[1])
failed = False
for raw in sys.argv[2:]:
    path = os.path.abspath(raw)
    if path == root or os.path.commonpath((root, path)) != root:
        continue
    try:
        st = os.lstat(path)
    except OSError:
        continue
    # 只删除本人属主的真实目录/普通文件；符号链接与他人属主的路径一律不碰。
    if stat.S_ISLNK(st.st_mode) or st.st_uid != os.getuid():
        continue
    try:
        if stat.S_ISDIR(st.st_mode):
            shutil.rmtree(path)
        elif stat.S_ISREG(st.st_mode):
            os.unlink(path)
    except OSError:
        failed = True
try:
    if os.path.isdir(root) and not os.path.islink(root) and not os.listdir(root):
        os.rmdir(root)
except OSError:
    pass
raise SystemExit(1 if failed else 0)
PY
}

dev_fail() {
  if ((${#DEV_CREATED_PATHS[@]})); then
    dev_cleanup_created_source \
      || printf 'LFL installer: warning: could not fully revoke the development workspace created by this run\n' >&2
  fi
  die "$@"
}

dev_verify_source_project() {
  python3 - "$DEV_SRC/pyproject.toml" "$1" <<'PY'
import re, sys

path, expected = sys.argv[1], sys.argv[2]
try:
    text = open(path, encoding="utf-8").read()
except OSError:
    raise SystemExit("the development source checkout has no pyproject.toml; refusing to install it")
name = re.search('^name[ ]*=[ ]*"([^"]+)"', text, re.M)
version = re.search('^version[ ]*=[ ]*"([^"]+)"', text, re.M)
if not name or name.group(1).lower().replace("_", "-") != "llm-first-loop":
    raise SystemExit("the development source checkout is not the llm-first-loop project; refusing to install it")
if not version:
    raise SystemExit("the development source checkout declares no version; refusing to install it")
declared = version.group(1)
if expected and declared != expected:
    raise SystemExit(
        "the development source checkout declares version " + declared
        + " but the pinned ref expects " + expected + "; refusing to install it"
    )
print(declared)
PY
}

dev_write_launcher() {
  python3 - "$DEV_LAUNCHER" "$DEV_VENV/bin/lfl" "$DEV_HOME_DIR" <<'PY'
import os, shlex, sys

path, target, dev_home = sys.argv[1:]
text = (
    "#!/bin/sh\n"
    "# LFL_LINUX_DEV_LAUNCHER_V1\n"
    "set -eu\n"
    "export LFL_HOME=" + shlex.quote(dev_home) + "\n"
    "export PYTHONNOUSERSITE=1\n"
    "exec " + shlex.quote(target) + " \"$@\"\n"
)
with open(path, "w", encoding="utf-8") as stream:
    stream.write(text)
os.chmod(path, 0o755)
PY
}

dev_write_record() {
  python3 - "$DEV_RECORD" "$DEV_SOURCE_URL" "$1" "$2" "$3" "$DEV_VENV" "$DEV_HOME_DIR" "$DEV_LAUNCHER" <<'PY'
import json, os, sys, tempfile

path, url, ref, commit, version, venv, home, launcher = sys.argv[1:]
payload = {
    "source_url": url,
    "ref": ref,
    "commit": commit,
    "source_version": version,
    "dev_venv": venv,
    "dev_home": home,
    "dev_launcher": launcher,
}
directory = os.path.dirname(os.path.abspath(path))
fd, temporary = tempfile.mkstemp(prefix=".dev-source.", dir=directory)
try:
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        json.dump(payload, stream, ensure_ascii=False, indent=2, sort_keys=True)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)
finally:
    if os.path.exists(temporary):
        os.unlink(temporary)
PY
}

setup_dev_workspace() {
  local version="$1" ref expected_version head_commit status_line existing_url
  local record_line record_url record_ref record_commit uv_bin source_version
  dev_paths_init
  dev_ensure_private_dir "$DEV_ROOT" \
    || die "refusing to use an unsafe development root at $DEV_ROOT; the production install is unchanged"
  ref="${DEV_SOURCE_REF_INPUT:-v$version}"
  validate_dev_ref "$ref" || die "invalid development source ref; the production install is unchanged"
  if [[ -n "$DEV_SOURCE_REF_INPUT" ]]; then expected_version=""; else expected_version="$version"; fi
  export GIT_TERMINAL_PROMPT=0

  # 幂等：来源、ref、提交与开发入口都一致且工作区干净时不再联网。
  if [[ -f "$DEV_RECORD" && -d "$DEV_SRC" && -x "$DEV_VENV/bin/python" && -x "$DEV_LAUNCHER" ]]; then
    record_line="$(dev_read_record 2>/dev/null || true)"
    if [[ -n "$record_line" ]]; then
      IFS=$'\t' read -r record_url record_ref record_commit <<< "$record_line"
      if [[ "$record_url" == "$DEV_SOURCE_URL" && "$record_ref" == "$ref" && "$record_commit" =~ ^[0-9a-f]{40}$ ]]; then
        head_commit="$(git -C "$DEV_SRC" rev-parse HEAD 2>/dev/null || true)"
        status_line="$(git -C "$DEV_SRC" status --porcelain 2>/dev/null || true)"
        if [[ "$head_commit" == "$record_commit" && -z "$status_line" ]]; then
          printf 'LFL development workspace is already set up at %s (ref %s, commit %s); nothing to do.\n' \
            "$DEV_ROOT" "$ref" "$record_commit"
          return 0
        fi
      fi
    fi
  fi

  if [[ -e "$DEV_SRC" || -L "$DEV_SRC" ]]; then
    [[ -d "$DEV_SRC" && ! -L "$DEV_SRC" ]] || die "refusing to use an unsafe development source path: $DEV_SRC"
    git -C "$DEV_SRC" rev-parse --git-dir >/dev/null 2>&1 \
      || die "refusing to overwrite a non-git directory at $DEV_SRC"
    status_line="$(git -C "$DEV_SRC" status --porcelain)" \
      || die "could not inspect the development source workspace at $DEV_SRC"
    [[ -z "$status_line" ]] \
      || die "refusing to overwrite uncommitted changes in $DEV_SRC; commit or stash them first"
    existing_url="$(git -C "$DEV_SRC" remote get-url origin 2>/dev/null || true)"
    [[ "$existing_url" == "$DEV_SOURCE_URL" ]] \
      || die "the development source workspace at $DEV_SRC tracks a different remote; remove it or point LFL_DEV_SOURCE_URL at that remote"
  else
    dev_ensure_private_dir "$DEV_ROOT" || die "could not prepare the development root at $DEV_ROOT"
    dev_note_created "$DEV_SRC"
    git init --quiet "$DEV_SRC" || dev_fail "could not create the development source workspace at $DEV_SRC"
    git -C "$DEV_SRC" remote add origin "$DEV_SOURCE_URL" \
      || dev_fail "could not configure the development source remote"
  fi

  if ! git -C "$DEV_SRC" fetch --depth 1 origin "$ref"; then
    dev_fail "could not fetch $ref from the development source remote; the production install is unchanged. Retry with --enable-dev once the source is reachable"
  fi
  if ! git -C "$DEV_SRC" checkout --detach FETCH_HEAD; then
    dev_fail "could not check out $ref in the development source workspace; the production install is unchanged. Retry with --enable-dev"
  fi
  head_commit="$(git -C "$DEV_SRC" rev-parse HEAD 2>/dev/null || true)"
  status_line="$(git -C "$DEV_SRC" status --porcelain 2>/dev/null || true)"
  if [[ ! "$head_commit" =~ ^[0-9a-f]{40}$ || -n "$status_line" ]]; then
    dev_fail "the development source checkout is not a clean verifiable commit; the production install is unchanged"
  fi
  if ! source_version="$(dev_verify_source_project "$expected_version")"; then
    dev_fail "the development source checkout failed verification; the production install is unchanged. Retry with --enable-dev"
  fi

  export_uv_network_policy
  if ! uv_bin="$(bootstrap_uv)"; then
    dev_fail "could not bootstrap uv for the development workspace; the production install is unchanged"
  fi
  [[ -x "$uv_bin" ]] || dev_fail "uv executable not found after bootstrap; the production install is unchanged"
  if [[ ! -x "$DEV_VENV/bin/python" ]]; then
    dev_note_created "$DEV_VENV"
    "$uv_bin" venv --python 3.13 "$DEV_VENV" \
      || dev_fail "could not create the development virtual environment; the production install is unchanged"
  fi
  if ! (cd "$DEV_SRC" && "$uv_bin" pip install --python "$DEV_VENV/bin/python" -e ".[dev]"); then
    dev_fail "could not install the development dependencies; the production install is unchanged. Retry with --enable-dev"
  fi
  "$uv_bin" pip check --python "$DEV_VENV/bin/python" \
    || dev_fail "the development environment failed uv pip check; the production install is unchanged"

  dev_ensure_private_dir "$DEV_ROOT" || dev_fail "could not prepare the development root at $DEV_ROOT"
  dev_note_created "$DEV_HOME_DIR"
  dev_ensure_private_dir "$DEV_HOME_DIR" || dev_fail "could not prepare the development data directory"
  dev_note_created "$DEV_ROOT/bin"
  dev_ensure_private_dir "$DEV_ROOT/bin" || dev_fail "could not prepare the development bin directory"
  dev_note_created "$DEV_LAUNCHER"
  dev_write_launcher || dev_fail "could not write the development launcher"
  dev_write_record "$ref" "$head_commit" "$source_version" \
    || dev_fail "could not record the development source provenance"

  printf 'LFL development workspace is ready at %s\n' "$DEV_ROOT"
  printf '  source: %s @ %s (%s)\n' "$DEV_SOURCE_URL" "$ref" "$head_commit"
  printf '  development entry: %s (runs with LFL_HOME=%s; production data is untouched)\n' \
    "$DEV_LAUNCHER" "$DEV_HOME_DIR"
  printf '  the production release, version pointers, launcher and systemd units were not modified by this step.\n'
  printf '  Host-side components (task lease issuer, desktop automation) are never installed by this installer.\n'
}

if [[ "$ENABLE_DEV" == "1" ]]; then
  [[ -d "$ROOT" && ! -L "$ROOT" ]] || die "no managed LFL install found at $ROOT; run the installer first"
  CURRENT_VERSION="$(read_pointer "$ACTIVE_FILE" 2>/dev/null || true)"
  [[ -n "$CURRENT_VERSION" ]] || die "no active LFL version is installed; run the installer first"
  [[ -d "$RELEASES/LFL-$CURRENT_VERSION" && ! -L "$RELEASES/LFL-$CURRENT_VERSION" ]] \
    || die "the active LFL release directory is missing; repair the install before enabling development mode"
  prepare_root_and_lock
  setup_dev_workspace "$CURRENT_VERSION"
  exit 0
fi

if [[ "$MODE" == "candidate" ]]; then
  [[ -f "$CANDIDATE" && ! -L "$CANDIDATE" ]] || die "candidate must be a regular non-symlink wheel file"
  CANDIDATE="$(python3 - "$CANDIDATE" <<'PY'
import os, sys
print(os.path.abspath(os.path.expanduser(sys.argv[1])))
PY
)"
  RELEASE_VERSION="$(wheel_version "$CANDIDATE")" || die "candidate wheel metadata is invalid"
  valid_version "$RELEASE_VERSION" || die "candidate wheel version is invalid"
  WHEEL_NAME="llm_first_loop-${RELEASE_VERSION}-py3-none-any.whl"
  WHEEL_PATH="$TMP_DIR/$WHEEL_NAME"
  cp -- "$CANDIDATE" "$WHEEL_PATH"
  EXPECTED_SHA="$(printf '%s' "$EXPECTED_SHA" | tr '[:upper:]' '[:lower:]')"
  ACTUAL_SHA="$(sha256sum "$WHEEL_PATH" | awk '{print $1}')"
  [[ "$ACTUAL_SHA" == "$EXPECTED_SHA" ]] || die "candidate SHA-256 mismatch; no active version was changed"
  SOURCE_DESCRIPTION="local-candidate"
elif [[ "$MODE" == "version" && -d "$RELEASES/LFL-$REQUESTED_VERSION" && -f "$RELEASES/LFL-$REQUESTED_VERSION/.installer-wheel.sha256" ]]; then
  RELEASE_VERSION="$REQUESTED_VERSION"
  WHEEL_NAME="llm_first_loop-${RELEASE_VERSION}-py3-none-any.whl"
  EXPECTED_SHA="$(awk 'NR==1 {print $1}' "$RELEASES/LFL-$RELEASE_VERSION/.installer-wheel.sha256")"
  [[ "$EXPECTED_SHA" =~ ^[0-9a-f]{64}$ ]] || die "retained release checksum is invalid"
  SOURCE_DESCRIPTION="retained-release"
  REUSE_LOCAL_RELEASE="1"
elif [[ "$MODE" == "version" ]]; then
  prepare_root_and_lock
  resolve_release "$API_ROOT/releases/tags/v$REQUESTED_VERSION" "$REQUESTED_VERSION"
  REUSE_LOCAL_RELEASE="0"
elif [[ "$MODE" == "latest" ]]; then
  prepare_root_and_lock
  resolve_release "$API_ROOT/releases/latest" ""
  REUSE_LOCAL_RELEASE="0"
fi

if [[ "$MODE" != "rollback" ]]; then
  valid_version "$RELEASE_VERSION" || die "resolved release version is invalid"
  if [[ "${REUSE_LOCAL_RELEASE:-0}" != "1" ]]; then
    ACTUAL_SHA="$(sha256sum "$WHEEL_PATH" | awk '{print $1}')"
    [[ "$ACTUAL_SHA" == "$EXPECTED_SHA" ]] || die "release wheel SHA-256 mismatch; no active version was changed"
    [[ "$(wheel_version "$WHEEL_PATH")" == "$RELEASE_VERSION" ]] || die "wheel metadata version does not match release tag"
  fi
fi

if [[ "$LOCK_HELD" != "1" ]]; then
  prepare_root_and_lock
fi

if [[ "$MODE" == "rollback" ]]; then
  CURRENT_VERSION="$(read_pointer "$ACTIVE_FILE")" || die "no active LFL version is installed"
  TARGET_VERSION="$(read_pointer "$PREVIOUS_FILE")" || die "no previous LFL version is retained; rollback is unavailable"
  [[ "$CURRENT_VERSION" != "$TARGET_VERSION" ]] || die "active and previous versions are identical"
  # The active release may be the broken version we need to escape. Only the
  # rollback target must pass integrity checks before switching the pointer.
  verify_release_dir "$RELEASES/LFL-$TARGET_VERSION" "$TARGET_VERSION"
  assert_no_managed_lfl_processes
  install_launcher
  OLD_PREVIOUS="$TARGET_VERSION"
  POINTER_TRANSACTION_STARTED="1"
  POINTER_PREVIOUS_ATTEMPTED="1"
  write_pointer "$PREVIOUS_FILE" "$CURRENT_VERSION"
  POINTER_ACTIVE_ATTEMPTED="1"
  write_pointer "$ACTIVE_FILE" "$TARGET_VERSION"
  if ! (verify_release_dir "$RELEASES/LFL-$TARGET_VERSION" "$TARGET_VERSION"); then
    write_pointer "$ACTIVE_FILE" "$CURRENT_VERSION"
    write_pointer "$PREVIOUS_FILE" "$TARGET_VERSION"
    POINTER_TRANSACTION_STARTED="0"
    die "rollback validation failed; restored the previous active pointer"
  fi
  POINTER_TRANSACTION_STARTED="0"
  LAUNCHER_CREATED="0"
  LEGACY_BACKUP_CREATED="0"
  printf 'LFL rolled back: %s -> %s\n' "$CURRENT_VERSION" "$TARGET_VERSION"
  exit 0
fi

if [[ -e "$ACTIVE_FILE" || -L "$ACTIVE_FILE" ]]; then
  CURRENT_VERSION="$(read_pointer "$ACTIVE_FILE")"
else
  CURRENT_VERSION=""
fi
if [[ -e "$PREVIOUS_FILE" || -L "$PREVIOUS_FILE" ]]; then
  OLD_PREVIOUS="$(read_pointer "$PREVIOUS_FILE")"
else
  OLD_PREVIOUS=""
fi
if [[ -z "$CURRENT_VERSION" && "$LAUNCHER_KIND" == "managed" ]]; then
  die "managed launcher exists without an active-version pointer; refusing to guess the install state"
fi
if [[ -z "$CURRENT_VERSION" && -n "$OLD_PREVIOUS" ]]; then
  die "inconsistent install state: previous version exists without an active version"
fi
if [[ ( -n "$CURRENT_VERSION" && "$CURRENT_VERSION" != "$RELEASE_VERSION" ) || "$LAUNCHER_KIND" == "legacy-uv" ]]; then
  assert_no_managed_lfl_processes
fi
if [[ -n "$CURRENT_VERSION" ]]; then
  verify_release_dir "$RELEASES/LFL-$CURRENT_VERSION" "$CURRENT_VERSION"
fi

RELEASE_DIR="$RELEASES/LFL-$RELEASE_VERSION"
[[ ! -L "$RELEASES" ]] || die "releases directory must not be a symlink"
if [[ ! -e "$RELEASES" ]]; then
  mkdir -m 700 -- "$RELEASES"
fi
[[ ! -L "$RELEASES" && -d "$RELEASES" ]] || die "unsafe releases directory"
if [[ -d "$RELEASE_DIR" ]]; then
  if [[ -f "$RELEASE_DIR/.installer-incomplete" ]]; then
    [[ "${REUSE_LOCAL_RELEASE:-0}" != "1" ]] || die "retained release is incomplete; use a published release or a verified local wheel"
    [[ "$CURRENT_VERSION" != "$RELEASE_VERSION" && "$OLD_PREVIOUS" != "$RELEASE_VERSION" ]] || die "active/previous release is marked incomplete; refusing cleanup"
    python3 - "$RELEASE_DIR" "$RELEASES" <<'PY'
import os, shutil, sys
target, parent = map(os.path.abspath, sys.argv[1:])
if os.path.dirname(target) != parent or not os.path.basename(target).startswith("LFL-"):
    raise SystemExit("unsafe incomplete release path")
shutil.rmtree(target)
PY
  elif [[ "${REUSE_LOCAL_RELEASE:-0}" != "1" ]]; then
    [[ -f "$RELEASE_DIR/.installer-wheel.sha256" ]] || die "release directory exists without an installer record; refusing overwrite"
    RECORDED_SHA="$(awk 'NR==1 {print $1}' "$RELEASE_DIR/.installer-wheel.sha256")"
    [[ "$RECORDED_SHA" == "$EXPECTED_SHA" ]] || die "version $RELEASE_VERSION is already installed from different bytes; refusing to overwrite it"
    verify_release_dir "$RELEASE_DIR" "$RELEASE_VERSION"
  else
    verify_release_dir "$RELEASE_DIR" "$RELEASE_VERSION"
  fi
fi

if [[ ! -d "$RELEASE_DIR" ]]; then
  [[ -f "${WHEEL_PATH:-}" ]] || die "wheel file is unavailable for new release $RELEASE_VERSION"
  NEW_RELEASE_DIR="$RELEASE_DIR"
  python3 - "$RELEASES" "$RELEASE_DIR" "$RELEASE_VERSION" "$WHEEL_PATH" "$WHEEL_NAME" "$EXPECTED_SHA" "$SOURCE_DESCRIPTION" <<'PY'
import os, shutil, sys
parent, target, version, source, wheel_name, digest, provenance = sys.argv[1:]
parent, target = map(os.path.abspath, (parent, target))
if os.path.dirname(target) != parent or os.path.basename(target) != "LFL-" + version:
    raise SystemExit("unsafe release path")
os.mkdir(target, 0o700)
with open(os.path.join(target, ".installer-incomplete"), "w", encoding="ascii") as f:
    f.write(version + "\n")
os.chmod(os.path.join(target, ".installer-incomplete"), 0o600)
shutil.copyfile(source, os.path.join(target, wheel_name))
with open(os.path.join(target, ".installer-wheel.sha256"), "w", encoding="ascii") as f:
    f.write(f"{digest}  {wheel_name}\n")
with open(os.path.join(target, ".installer-source"), "w", encoding="utf-8") as f:
    f.write(provenance + "\n")
for name in (wheel_name, ".installer-wheel.sha256", ".installer-source"):
    os.chmod(os.path.join(target, name), 0o600)
PY
fi

if [[ -f "$RELEASE_DIR/.installer-incomplete" ]]; then
  export_uv_network_policy
  UV_BIN="$(bootstrap_uv)"
  [[ -x "$UV_BIN" ]] || die "uv executable not found after bootstrap"
  "$UV_BIN" venv --python 3.13 "$RELEASE_DIR/venv"
  "$UV_BIN" pip install --python "$RELEASE_DIR/venv/bin/python" "$RELEASE_DIR/$WHEEL_NAME"
  "$UV_BIN" pip check --python "$RELEASE_DIR/venv/bin/python"
  verify_release_dir "$RELEASE_DIR" "$RELEASE_VERSION" 1
  python3 - "$RELEASE_DIR/.installer-incomplete" <<'PY'
import os, sys
os.unlink(sys.argv[1])
PY
  NEW_RELEASE_DIR=""
fi

install_launcher
if [[ -n "$CURRENT_VERSION" && "$CURRENT_VERSION" != "$RELEASE_VERSION" ]]; then
  POINTER_TRANSACTION_STARTED="1"
  POINTER_PREVIOUS_ATTEMPTED="1"
  write_pointer "$PREVIOUS_FILE" "$CURRENT_VERSION"
elif [[ -z "$CURRENT_VERSION" ]]; then
  [[ ! -e "$PREVIOUS_FILE" && ! -L "$PREVIOUS_FILE" ]] || die "unexpected previous-version pointer without an active version"
fi
if [[ "$CURRENT_VERSION" != "$RELEASE_VERSION" ]]; then
  POINTER_TRANSACTION_STARTED="1"
  POINTER_ACTIVE_ATTEMPTED="1"
  write_pointer "$ACTIVE_FILE" "$RELEASE_VERSION"
fi

if ! (verify_release_dir "$RELEASE_DIR" "$RELEASE_VERSION"); then
  if [[ -n "$CURRENT_VERSION" ]]; then
    write_pointer "$ACTIVE_FILE" "$CURRENT_VERSION"
  else
    rm -f -- "$ACTIVE_FILE"
  fi
  if [[ -n "$OLD_PREVIOUS" ]]; then
    write_pointer "$PREVIOUS_FILE" "$OLD_PREVIOUS"
  else
    rm -f -- "$PREVIOUS_FILE"
  fi
  POINTER_TRANSACTION_STARTED="0"
  die "post-switch validation failed; the previous active version was restored"
fi
POINTER_TRANSACTION_STARTED="0"

LAUNCHER_CREATED="0"
LEGACY_BACKUP_CREATED="0"

# 三服务 systemd user units 是安装的最后一步：此刻 active 指针已切换且
# post-switch 验证通过（上方 write_pointer + verify_release_dir 已 commit）、
# ~/.local/bin/lfl 启动器已就位。enable --now 会启动服务，必须让 unit
# 解析到刚验证过的新 release（DESIGN-20261107 §4.1/§4.2）。
install_system_units

if [[ "$CURRENT_VERSION" == "$RELEASE_VERSION" ]]; then
  printf 'LFL %s is already installed and active; integrity checks passed.\n' "$RELEASE_VERSION"
else
  printf 'LFL %s is installed and active.\n' "$RELEASE_VERSION"
  if [[ -n "$CURRENT_VERSION" ]]; then
    printf 'Previous version %s was retained. Roll back with: bash install_linux.sh --rollback\n' "$CURRENT_VERSION"
  fi
fi
if [[ ":$PATH:" != *":$BIN_DIR:"* ]]; then
  printf 'NOTICE: %s is not in PATH for this terminal.\n' "$BIN_DIR"
  printf '  Use lfl right now:   export PATH="%s:$PATH"\n' "$BIN_DIR"
  printf '  Make it permanent:   add the same line to ~/.bashrc (or ~/.profile), then open a new terminal.\n'
  printf '  The installer never edits your shell rc files itself.\n'
fi
printf 'Next: lfl start (first run configures and live-checks the model), or lfl doctor --online to verify credentials.\n'

# 开发模式是标准安装完成后的追加步骤：生产 release、指针、启动器与 systemd 单元
# 此时已提交并通过校验；开发步骤失败只报告并保留生产安装，可用 --enable-dev 重试。
if [[ "$DEV_MODE" == "1" ]]; then
  setup_dev_workspace "$RELEASE_VERSION"
fi
