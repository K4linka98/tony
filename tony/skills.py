"""Instala o SKILL.md do Tony nas pastas de skills de cada IA encontrada.

Padrão aberto "Agent Skills": uma pasta com SKILL.md (frontmatter name/description).
- Claude Code:  ~/.claude/skills/tony/
- Codex (GPT):  ~/.codex/skills/tony/   (ou $CODEX_HOME/skills)
- Kimi Code:    ~/.kimi-code/skills/tony/ ($KIMI_CODE_HOME) e ~/.kimi/skills/tony/ (versões antigas)
- Gemini CLI:   ~/.gemini/skills/tony/
- Padrão comum: ~/.agents/skills/tony/  (lido por Codex, Kimi, Gemini e outros)

Também instala o slash-command /games nas pastas de comandos das IAs (ex.: ~/.claude/commands/games.md),
para o usuário só digitar `/games` e a IA controlar um jogo pelo Tony.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any

from tony.config import package_root

SKILL_NAME = "tony"
COMMAND_NAME = "games"  # slash-command /games instalado junto com a skill


# Pasta skill/ dentro do projeto: é ela que vai ser copiada para cada IA.
def skill_source() -> Path:
    return package_root() / "skill"


def command_source() -> Path:
    """Arquivo do slash-command /games (markdown), instalado nas pastas de comandos das IAs."""
    return package_root() / "skill" / "commands" / f"{COMMAND_NAME}.md"


# Lista de tuplas (nome, pasta, sempre?). Path(...) / "x" junta caminhos do jeito certo em qualquer sistema.
# os.environ.get("CODEX_HOME", padrão) usa a variável de ambiente se existir, senão o padrão.
def _command_targets() -> list[tuple[str, Path, bool]]:
    """(nome da IA, pasta de comandos/slash-commands, instalar mesmo que a IA não esteja instalada?)

    Cada IA lê slash-commands em markdown de uma pasta própria. Instalamos só onde a IA existe
    (a pasta-mãe existe), do mesmo jeito que a skill.
    """
    home = Path.home()
    return [
        ("Claude Code", home / ".claude" / "commands", False),
        ("Codex (GPT)", Path(os.environ.get("CODEX_HOME", home / ".codex")) / "prompts", False),
        ("Kimi Code", Path(os.environ.get("KIMI_CODE_HOME", home / ".kimi-code")) / "commands", False),
        ("Kimi CLI", home / ".kimi" / "commands", False),
    ]


def _targets() -> list[tuple[str, Path, bool]]:
    """(nome da IA, pasta de skills, instalar mesmo que a IA não esteja instalada?)"""
    home = Path.home()
    return [
        ("Claude Code", home / ".claude" / "skills", False),
        ("Codex (GPT)", Path(os.environ.get("CODEX_HOME", home / ".codex")) / "skills", False),
        ("Kimi Code", Path(os.environ.get("KIMI_CODE_HOME", home / ".kimi-code")) / "skills", False),
        ("Kimi CLI", home / ".kimi" / "skills", False),
        ("Gemini CLI", home / ".gemini" / "skills", False),
        ("Padrão Agent Skills", home / ".agents" / "skills", True),
    ]


# Copia a skill para cada IA instalada. "IA instalada" = a pasta dela existe (ex.: ~/.claude).
def install_skills() -> list[dict[str, Any]]:
    source = skill_source()
    if not (source / "SKILL.md").is_file():
        raise FileNotFoundError(f"SKILL.md não encontrado em {source}")
    installed = []
    for name, skills_dir, always in _targets():
        if not always and not skills_dir.parent.is_dir():
            continue  # essa IA não está instalada neste PC
        dest = skills_dir / SKILL_NAME
        dest.mkdir(parents=True, exist_ok=True)
        # iterdir() lista o conteúdo da pasta; copiamos só arquivos (a subpasta commands/ fica de fora de propósito).
        for item in source.iterdir():
            if item.is_file():
                shutil.copy2(item, dest / item.name)
        installed.append({"ai": name, "path": str(dest)})
    # comando /games: instala o markdown nas pastas de slash-commands das IAs presentes
    command = command_source()
    if command.is_file():
        for name, commands_dir, always in _command_targets():
            if not always and not commands_dir.parent.is_dir():
                continue  # essa IA não está instalada neste PC
            commands_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(command, commands_dir / command.name)
            installed.append({"ai": name, "command": str(commands_dir / command.name)})
    return installed


# Desfaz install_skills: apaga a pasta da skill e o comando /games de cada IA.
def uninstall_skills() -> list[str]:
    removed = []
    for _, skills_dir, _ in _targets():
        dest = skills_dir / SKILL_NAME
        if (dest / "SKILL.md").is_file():
            shutil.rmtree(dest)
            removed.append(str(dest))
    for _, commands_dir, _ in _command_targets():  # remove também o comando /games
        command = commands_dir / f"{COMMAND_NAME}.md"
        if command.is_file():
            command.unlink()
            removed.append(str(command))
    return removed


# Onde a skill está instalada agora (list comprehension com filtro "if").
def installed_skills() -> list[str]:
    return [str(d / SKILL_NAME) for _, d, _ in _targets() if (d / SKILL_NAME / "SKILL.md").is_file()]
