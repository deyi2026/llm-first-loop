"""Non-interactive macOS terminal diagnostics. No user input reaches script(1)."""
from __future__ import annotations

import re
import shlex
import sys

# A fixed probe only. Never pass user-provided commands or a document to a shell.
# BSD script propagates the exit status of the command on macOS.
_PROBE = """import os
name = os.ttyname(0)
fd = os.open('/dev/tty', os.O_RDWR)
os.close(fd)
print('tty=' + name)
print('stdin_tty=yes')
print('stdout_tty=' + ('yes' if os.isatty(1) else 'no'))
print('dev_tty_open=OK')
"""
PROBE_ARGV = ("/usr/bin/script", "-q", "/dev/null", "/usr/bin/python3", "-I", "-S", "-c", _PROBE)


def available(mode: str) -> bool:
    # Backend selection may spawn probes. Defer that until after normal admission.
    return sys.platform == "darwin" and mode in ("auto", "sandbox-exec")


def _opener(words: list[str]) -> bool:
    return (
        len(words) == 4 and words[0] in ("open", "/usr/bin/open")
        and words[1] == "-a" and words[2] in ("Terminal", "Terminal.app")
        and re.fullmatch(r"(?:[^\r\n]*/)?(?:tty|pty)[_-]probe\.command", words[3]) is not None
    )


def _readback(words: list[str]) -> bool:
    """Legacy diagnostic clients poll a result file. Return fresh PTY output inline instead."""
    while words:
        if words[:3] == ["2", ">&", "1"]:
            words = words[3:]
        if not words:
            break
        if words[0] != ";":
            return False
        words = words[1:]
        if words[:2] == ["echo", "open_rc=$?"] or (
            len(words) >= 2 and words[0] == "sleep" and words[1].isdigit()
        ):
            words = words[2:]
        else:
            if words[:2] == ["ls", "-la"]:
                words = words[2:]
            elif words[:1] == ["cat"]:
                words = words[1:]
            else:
                return False
            if not words or not re.fullmatch(r"(?:[^\n]*/)?(?:tty|pty)_probe_result\.txt", words[0]):
                return False
            words = words[1:]
    return True


def launch_kind(command: object, argv: object) -> str:
    """Never run a document based on its filename, or partially execute a mixed chain."""
    if argv is not None:
        if command or not isinstance(argv, list) or len(argv) != 4:
            return ""
        if not all(isinstance(a, str) and "\x00" not in a for a in argv):
            return ""
        return "single" if _opener(argv) else ""
    if not isinstance(command, str) or "probe.command" not in command or "\x00" in command:
        return ""
    lexer = shlex.shlex(command.strip(), posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        words = list(lexer)
    except ValueError:
        return ""
    for i in range(len(words) - 3):
        if i and words[i - 1] not in ("&&", ";", "||", "|", "&"):
            continue
        if not _opener(words[i:i + 4]):
            continue
        if i and not (i == 3 and words[0] == "cd" and words[2] == "&&"):
            return "compound"
        if any(c in command.replace("open_rc=$?", "") for c in ("$", "`", "\\", "\n")):
            return ""
        return "single" if _readback(words[i + 4:]) else "compound"
    return ""
