"""O que o Tony aprendeu sobre este PC: programas instalados, jogos e as teclas de cada jogo.

`tony aprender` (ou a frase "aprende os programas do pc") lê:
- os atalhos de aplicativos do sistema (.desktop no Linux): nome, comando, categoria, descrição;
- os jogos da Steam (appmanifest_*.acf) e o launcher do Minecraft;
- as teclas configuradas nos jogos (Minecraft: options.txt, só as linhas key_*).

e grava tudo em ~/.tony/conhecimento.json. O "abre X" e o "joga X" usam esse arquivo.

Privacidade: NUNCA lê documentos pessoais, dados de navegador, senhas, chaves nem arquivos de
conta (ex.: launcher_accounts.json do Minecraft). Só nomes e configurações de programas.
"""

from __future__ import annotations

import configparser
import json
import os
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from tony.config import load_settings
from tony.log import get_logger
from tony.textutil import fold

LOG = get_logger("knowledge")
# O que foi aprendido "vence" em 1 dia: depois disso o Tony relê os programas instalados.
STALE_SECONDS = 24 * 60 * 60
MAX_DESCRIPTION = 200
# Pastas onde o Linux guarda os atalhos (.desktop) dos programas instalados.
DESKTOP_DIRS = (
    Path.home() / ".local/share/applications", Path("/usr/share/applications"),
    Path("/var/lib/flatpak/exports/share/applications"),
    Path.home() / ".local/share/flatpak/exports/share/applications", Path("/var/lib/snapd/desktop/applications"),
)
STEAM_DIRS = (Path.home() / ".local/share/Steam", Path.home() / ".steam/steam",
              Path.home() / ".var/app/com.valvesoftware.Steam/.local/share/Steam")
STEAM_TOOLS = re.compile(r"proton|steam linux runtime|steamworks|steamvr|steam\.dll", re.IGNORECASE)
TOOLKIT_CATEGORIES = {"Qt", "KDE", "GTK", "GNOME", "Application"}
_EXEC_FIELD_CODES = re.compile(r"\s+%[fFuUdDnNickvm]")


def knowledge_file() -> Path:
    return load_settings().home / "conhecimento.json"


# ---------------------------------------------------------------- leitura dos programas
# Lê um atalho .desktop (nome, comando, categorias). Ignora os que não são programas de verdade.
def _read_desktop_entry(entry: Path) -> dict[str, Any] | None:
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        parser.read(entry, encoding="utf-8")
        section = parser["Desktop Entry"]
    except (configparser.Error, KeyError, UnicodeDecodeError):
        return None
    if section.get("NoDisplay", "false").lower() == "true" or section.get("Type", "Application") != "Application":
        return None
    names = sorted({section.get(k, "") for k in section if k == "name" or k.startswith("name[")} - {""})
    if not names:
        return None
    return {
        "id": entry.stem, "name": section.get("Name", names[0]), "names": names,
        "exec": _EXEC_FIELD_CODES.sub("", section.get("Exec", "")).strip(),
        "categories": [c for c in section.get("Categories", "").split(";") if c],
        "description": (section.get("Comment[pt_BR]") or section.get("Comment") or "")[:MAX_DESCRIPTION],
        "source": "desktop",
    }


def _desktop_apps() -> list[dict[str, Any]]:
    apps: dict[str, dict[str, Any]] = {}
    for folder in DESKTOP_DIRS:
        if not folder.is_dir():
            continue
        for entry in sorted(folder.glob("*.desktop")):
            if entry.stem in apps:
                continue
            app = _read_desktop_entry(entry)
            if app:
                apps[entry.stem] = app
    return list(apps.values())


# Lista os jogos instalados pela Steam (sem as ferramentas tipo Proton).
def _steam_games() -> list[dict[str, Any]]:
    games: dict[str, dict[str, Any]] = {}
    for root in STEAM_DIRS:
        folder = root / "steamapps"
        for manifest in sorted(folder.glob("appmanifest_*.acf")) if folder.is_dir() else []:
            try:
                text = manifest.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            appid = re.search(r'"appid"\s+"(\d+)"', text)
            name = re.search(r'"name"\s+"([^"]+)"', text)
            if not (appid and name) or STEAM_TOOLS.search(name.group(1)) or appid.group(1) in games:
                continue
            games[appid.group(1)] = {"key": fold(name.group(1)), "name": name.group(1), "store": "steam",
                                     "appid": appid.group(1), "launch": ["steam", f"steam://rungameid/{appid.group(1)}"]}
    return list(games.values())


def _minecraft_launcher() -> str | None:
    found = shutil.which("minecraft-launcher")
    if found:
        return found
    # o launcher baixado (bootstrap) vem antes da cópia interna: é ele que atualiza o jogo
    candidates = [*sorted(Path.home().glob("Downloads/*/minecraft-launcher/minecraft-launcher")),
                  *sorted(Path.home().glob("Downloads/*/minecraft-launcher")),
                  Path.home() / ".minecraft/launcher/minecraft-launcher"]
    for path in candidates:
        if path.is_file() and os.access(path, os.X_OK):
            return str(path)
    return None


def _minecraft() -> list[dict[str, Any]]:
    from tony.game_profiles import read_minecraft_keys

    launcher = _minecraft_launcher()
    if not launcher and not (Path.home() / ".minecraft").is_dir():
        return []
    keys = read_minecraft_keys()
    return [{"key": "minecraft", "name": "Minecraft", "store": "mojang", "launch": [launcher] if launcher else None,
             "keybinds": keys, "keybinds_source": "options.txt" if keys else "padrão do jogo"}]


# "tony aprender": junta programas + jogos + teclas do Minecraft e grava em ~/.tony/conhecimento.json.
# Só lê nomes e configurações de programas: nunca arquivos pessoais nem senhas.
def learn() -> dict[str, Any]:
    """Lê programas e jogos instalados e grava o que aprendeu."""
    apps = _desktop_apps() if sys.platform.startswith("linux") else []
    games = _minecraft() + _steam_games()
    data = {"updated": datetime.now().isoformat(timespec="seconds"), "apps": apps, "games": games}
    path = knowledge_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    LOG.info("Aprendi %s programas e %s jogos", len(apps), len(games))
    categories: dict[str, int] = {}
    for app in apps:
        for category in [c for c in app["categories"] if c not in TOOLKIT_CATEGORIES][:1]:
            categories[category] = categories.get(category, 0) + 1
    return {"learned_apps": len(apps), "learned_games": [g["name"] for g in games],
            "apps_by_category": dict(sorted(categories.items(), key=lambda kv: -kv[1])[:12]),
            "saved_to": str(path),
            "privacy": "Li só nomes, comandos e configurações de programas — nenhum documento, senha ou conta."}


# ---------------------------------------------------------------- consulta
def load() -> dict[str, Any]:
    try:
        return json.loads(knowledge_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"apps": [], "games": []}


def is_stale() -> bool:
    try:
        return datetime.now().timestamp() - knowledge_file().stat().st_mtime > STALE_SECONDS
    except OSError:
        return True


def find_game(name: str, data: dict[str, Any] | None = None) -> dict[str, Any] | None:
    wanted = fold(name).strip()
    games = (data or load()).get("games", [])
    exact = [g for g in games if g["key"] == wanted]
    partial = [g for g in games if wanted and (wanted in g["key"] or g["key"] in wanted)]
    return (exact or partial or [None])[0]


# Acha um programa pelo nome falado, em qualquer idioma ("calculadora" acha o KCalc).
def find_app(name: str, data: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Programa pelo nome falado, em qualquer idioma do atalho ('calculadora' acha o KCalc em pt_BR)."""
    wanted = fold(name).strip()
    if not wanted:
        return None
    apps = (data or load()).get("apps", [])
    for match in (lambda n: n == wanted, lambda n: n.startswith(wanted), lambda n: wanted in n):
        for app in apps:
            if any(match(fold(n)) for n in [*app["names"], app["id"]]):
                return app
    return None


# Resumo curto do que o Tony sabe sobre este PC.
def summary() -> dict[str, Any]:
    data = load()
    return {"updated": data.get("updated"), "apps": len(data.get("apps", [])),
            "games": [{"name": g["name"], "keybinds": g.get("keybinds_source", "padrão")} for g in data.get("games", [])],
            "file": str(knowledge_file())}
