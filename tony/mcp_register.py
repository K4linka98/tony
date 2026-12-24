"""Registra o servidor MCP "Tony Vision & Action" (tony-mcp) nas IAs instaladas.

`tony instalar-mcp` procura as CLIs das IAs e, em cada uma que existir, roda o comando
oficial de adicionar servidor MCP apontando para o executável `tony-mcp`:

- Claude Code: `claude mcp add --scope user tony-vision -- <tony-mcp>`
- Codex (GPT): `codex mcp add tony-vision -- <tony-mcp>`
- Gemini CLI:  `gemini mcp add --scope user tony-vision <tony-mcp>`

Rodar de novo é seguro: "já existe" conta como sucesso. Para outras IAs (Claude Desktop,
Cursor, Kimi...) o resultado traz o JSON pronto para colar na configuração.
O terminal controlado do tony-mcp continua DESLIGADO: só o usuário decide ligá-lo.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

# Nome com que o tony-mcp aparece nas IAs (claude mcp list mostra "tony-vision").
SERVER_NAME = "tony-vision"
TIMEOUT_SECONDS = 60
ALREADY = ("already exists", "already configured", "já existe")


# Acha o programa tony-mcp: primeiro ao lado do Python do Tony, depois no PATH.
def tony_mcp_executable() -> Path | None:
    """O `tony-mcp` instalado ao lado do Python atual (venv do Tony), ou no PATH."""
    scripts = Path(sys.executable).parent
    for name in ("tony-mcp", "tony-mcp.exe"):
        candidate = scripts / name
        if candidate.is_file():
            return candidate
    found = shutil.which("tony-mcp")
    return Path(found) if found else None


# Comandos de registro de cada IA que tem linha de comando (claude, codex...).
def _commands(exe: str) -> list[tuple[str, list[str]]]:
    return [
        ("Claude Code", ["claude", "mcp", "add", "--scope", "user", SERVER_NAME, "--", exe]),
        ("Codex (GPT)", ["codex", "mcp", "add", SERVER_NAME, "--", exe]),
        ("Gemini CLI", ["gemini", "mcp", "add", "--scope", "user", SERVER_NAME, exe]),
    ]


# O bloco JSON para colar nas IAs que só aceitam configuração por arquivo.
def client_json(exe: str) -> dict[str, Any]:
    """Bloco para clientes configurados por JSON (Claude Desktop, Cursor, Kimi...)."""
    return {"mcpServers": {SERVER_NAME: {"command": exe, "args": []}}}


# "tony instalar-mcp": registra o servidor em cada IA instalada; "já existe" conta como sucesso.
def register() -> dict[str, Any]:
    exe = tony_mcp_executable()
    if exe is None:
        return {"ok": False, "error": "tony-mcp não está instalado",
                "hint": "Rode o instalador do Tony de novo, ou: pip install -e <pasta do Tony>/tony-mcp"}
    results = []
    for ai, command in _commands(str(exe)):
        program = shutil.which(command[0])
        if not program:
            continue
        try:
            done = subprocess.run([program, *command[1:]], capture_output=True, text=True,
                                  timeout=TIMEOUT_SECONDS)
        except (OSError, subprocess.SubprocessError) as exc:
            results.append({"ai": ai, "ok": False, "error": str(exc)})
            continue
        output = (done.stdout + done.stderr).lower()
        ok = done.returncode == 0 or any(text in output for text in ALREADY)
        results.append({"ai": ai, "ok": ok, **({} if ok else {"error": output.strip()[-300:]})})
    return {
        "ok": all(item["ok"] for item in results),
        "executable": str(exe),
        "registered": results,
        "other_clients_json": client_json(str(exe)),
        "terminal_tool": "desligado (para ligar: env TONY_MCP_ALLOW_TERMINAL=1 na configuração da IA)",
    }
