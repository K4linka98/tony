"""Controlled terminal for Tony: run one shell command with time, size and safety limits.

Safety layers (all must pass):
1. OPT-IN: disabled unless the user sets ``TONY_MCP_ALLOW_TERMINAL=1`` in the MCP
   client config. A shell is the most powerful tool here; it must be a conscious choice.
2. BLOCKED_PATTERNS: refuses destructive or high-risk commands (mass delete, disk
   format/overwrite, shutdown, fork bomb, privilege escalation, piping downloads to a shell,
   Windows registry/recursive delete). This is a guard-rail, NOT a sandbox: a determined
   attacker can phrase a command around any blocklist, so the opt-in above matters.
3. Limits: max 30 s, stdin closed (nothing can wait for a password), output truncated
   to 4000 characters per stream, runs in the user's home folder.

Only the base program name and the argument count are logged — never the full command.
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
from pathlib import Path
from typing import Any

ENV_ALLOW = "TONY_MCP_ALLOW_TERMINAL"
MAX_TIMEOUT = 30
MAX_OUTPUT = 4000
MAX_COMMAND = 2000

_RULES = (
    ("recursive delete (rm -r/-f)", r"\brm\s+(-\S*\s+)*-\S*[rf]|\brm\s+--(recursive|force)"),
    ("format a disk", r"\bformat(\.com)?\s+[a-z]:|\b(mkfs\S*|diskpart|wipefs|fdisk|parted)\b"),
    ("raw disk copy (dd)", r"\bdd\s+.*\b(if|of)="),
    ("write to a device in /dev", r">\s*/dev/(?!null\b)|\bof=/dev/|\bshred\b"),
    (
        "shutdown / reboot",
        r"(^|[;&|(]\s*)(shutdown|reboot|poweroff|halt|init\s+[06])\b"
        r"|\bsystemctl\s+(poweroff|reboot|halt)\b|\bstop-computer\b|\brestart-computer\b",
    ),
    ("fork bomb", r":\(\)\s*\{|\(\)\s*\{\s*:\s*\|\s*:"),
    (
        "Windows recursive delete",
        r"\bdel\s+(/\S+\s+)*/[fsq]|\b(rd|rmdir)\s+(/\S+\s+)*/s|remove-item\b.*-recurse",
    ),
    ("Windows registry change", r"\breg(\.exe)?\s+(delete|add|import)\b|\bremove-itemproperty\b"),
    ("privilege escalation", r"(^|[;&|(]\s*)(sudo|doas|pkexec|su|runas)\b"),
    (
        "download piped to a shell",
        r"\b(curl|wget|iwr|invoke-webrequest)\b.*\|\s*(sudo\s+)?(sh|bash|zsh|iex|python)",
    ),
    ("recursive permission change on /", r"\bch(mod|own)\s+(-\S+\s+)*-\S*r\S*\s+\S+\s+/(\s|$)"),
    ("kill every process", r"\bkill\s+-9\s+-1\b|\bkillall\s+-9\b"),
)
# Matched against the command lowercased with whitespace collapsed.
BLOCKED_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (reason, re.compile(pattern)) for reason, pattern in _RULES
)


class TerminalDisabled(PermissionError):
    """The user has not enabled the terminal tool."""


class CommandBlocked(PermissionError):
    """The command matched a blocked pattern."""


def enabled() -> bool:
    return os.environ.get(ENV_ALLOW, "").strip().lower() in {"1", "true", "yes", "sim"}


def blocked_reason(command: str) -> str | None:
    """Why ``command`` is refused, or None when it may run."""
    normalized = re.sub(r"\s+", " ", command.lower()).strip()
    for reason, pattern in BLOCKED_PATTERNS:
        if pattern.search(normalized):
            return reason
    return None


def log_summary(command: str) -> dict[str, Any]:
    """What may be logged: the program name and how many arguments — never the arguments."""
    try:
        parts = shlex.split(command)
    except ValueError:
        parts = command.split()
    base = Path(parts[0]).name if parts else ""
    return {"program": base, "args_count": max(len(parts) - 1, 0)}


def _truncate(text: str) -> str:
    if len(text) <= MAX_OUTPUT:
        return text
    return text[:MAX_OUTPUT] + f"\n...[truncated {len(text) - MAX_OUTPUT} characters]"


def check(command: str) -> str:
    """Return the stripped command if it may run; raise with a reason the AI can read otherwise."""
    if not enabled():
        raise TerminalDisabled(
            "The terminal tool is disabled. The user can enable it by adding "
            f'"{ENV_ALLOW}": "1" to the "env" of this MCP server in the client config.'
        )
    command = command.strip()
    if not command:
        raise ValueError("command is empty")
    if len(command) > MAX_COMMAND:
        raise ValueError(f"command is longer than {MAX_COMMAND} characters")
    reason = blocked_reason(command)
    if reason:
        raise CommandBlocked(f"Blocked for safety ({reason}). Ask the user to run it themselves if needed.")
    return command


def run(command: str, timeout: int = 15) -> dict[str, Any]:
    """Run ``command`` in a shell after every check. Raises on refusal or bad input."""
    command = check(command)
    seconds = min(max(int(timeout), 1), MAX_TIMEOUT)
    try:
        done = subprocess.run(
            command,
            shell=True,  # a shell is the point of this tool; guarded by check()
            capture_output=True,
            text=True,
            errors="replace",
            timeout=seconds,
            stdin=subprocess.DEVNULL,
            cwd=Path.home(),
        )
    except subprocess.TimeoutExpired as exc:
        partial = exc.stdout if isinstance(exc.stdout, str) else ""
        return {
            "ok": False,
            "exit_code": None,
            "timed_out": True,
            "stdout": _truncate(partial),
            "stderr": f"Timed out after {seconds} s",
        }
    return {
        "ok": done.returncode == 0,
        "exit_code": done.returncode,
        "timed_out": False,
        "stdout": _truncate(done.stdout),
        "stderr": _truncate(done.stderr),
    }
