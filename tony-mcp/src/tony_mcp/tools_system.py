"""System tools for Tony: the controlled terminal (see ``terminal.py`` for the safety rules).

Registered on the same MCP server (imported at the end of ``server.py``).
"""

from __future__ import annotations

from typing import Any

from tony_mcp import server as srv
from tony_mcp import terminal


@srv.mcp.tool()
def run_terminal_command(command: str, timeout: int = 15) -> dict[str, Any]:
    """Run ONE shell command and return {"ok", "exit_code", "stdout", "stderr", "timed_out"}.

    Much faster than clicking for files, folders, scripts, git, opening programs, checking status.
    Runs in the user's home folder, max 30 s, no keyboard input (commands that ask for a
    password fail instead of hanging); each output is cut at 4000 characters.
    REFUSED for safety: rm -r/-f, disk format/dd/mkfs, writing to /dev, shutdown/reboot,
    sudo/su/pkexec/runas, curl|sh, Windows del /s, rd /s, reg delete, fork bombs.
    Disabled unless the user set TONY_MCP_ALLOW_TERMINAL=1 — if refused, tell the user how.
    Ask the user before commands that change or delete their files.
    """

    def run() -> dict[str, Any]:
        return terminal.run(command, timeout)

    params = {**terminal.log_summary(command), "timeout": timeout}
    return srv._tracked("run_terminal_command", params, run)
