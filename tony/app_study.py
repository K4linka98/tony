"""Estudar um programa ou jogo: achar onde está, ler os arquivos dele e aprender os comandos/atalhos.

  tony "analisa o minecraft" · "estuda o gimp" · "aprende a usar o kdenlive"

Lê: pasta de instalação e de configuração, arquivos de atalhos/teclas/opções (texto, até 200 KB),
manual (man) e uma "cola" embutida de comandos para programas conhecidos.
Guarda em ~/.tony/apps/<programa>.json para consultar depois sem reler tudo.
NUNCA lê arquivos de conta, senha, token, cookie, chave ou histórico.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any

from tony import knowledge
from tony.config import load_settings
from tony.errors import TonyError
from tony.textutil import fold

# Limites para o estudo nunca demorar demais nem ler arquivos gigantes.
MAX_FILES = 4000
MAX_DEPTH = 5
MAX_TEXT_BYTES = 200_000
MAX_CONTROLS = 400
MAN_LINES = 80
# Arquivos com estes nomes (senha, token, cookie, conta...) NUNCA são lidos: privacidade.
SECRET_NAMES = re.compile(r"pass|token|secret|cookie|credential|account|auth|session|wallet|login|history|"
                          r"\.pem$|id_rsa|\.key$|keyring|\.kdbx$", re.IGNORECASE)
# Nomes de arquivo que costumam guardar atalhos e teclas (keybind, shortcuts, options.txt...).
CONTROL_FILE = re.compile(r"short|keys?bind|keymap|hotkey|binding|options\.txt$|controls?|input|menurc|"
                          r"kxmlgui|\.rc$|accels?|settings|config|\.ini$|\.cfg$", re.IGNORECASE)
SYSTEM_BIN_DIRS = {Path(p) for p in ("/usr/bin", "/bin", "/usr/sbin", "/sbin", "/usr/local/bin", "/usr/games")}
_KEYISH_NAME = re.compile(r"key|short|bind|hotkey|accel|button|control", re.IGNORECASE)
TEXT_SUFFIXES = {".txt", ".ini", ".cfg", ".conf", ".json", ".xml", ".rc", ".toml", ".yaml", ".yml", ".properties", ""}
_COMBO = re.compile(r"(?:(?:ctrl|control|alt|shift|meta|super|<primary>|<control>|<alt>|<shift>)\s*[+-]?\s*)+"
                    r"[\w.<>]+|^[a-z0-9]$|^f\d{1,2}$|key\.(?:keyboard|mouse)\.[\w.]+", re.IGNORECASE)
# Colas prontas para jogos/programas conhecidos (comandos úteis que não estão em arquivo nenhum).
CHEATSHEETS: dict[str, list[str]] = {
    "minecraft": [
        "/gamemode survival|creative|spectator", "/time set day|night", "/weather clear",
        "/tp @s X Y Z [yaw pitch]", "/give @s minecraft:ITEM [quantidade]", "/fill X1 Y1 Z1 X2 Y2 Z2 BLOCO",
        "/locate structure minecraft:village_plains", "/spreadplayers X Z 0 1 false @s",
        "/clear @s ITEM 0 (conta itens)", "F3 = coordenadas e direção", "T = chat", "E = inventário",
    ],
    "gimp": ["ctrl+n novo", "ctrl+o abrir", "ctrl+s salvar (xcf)", "ctrl+shift+e exportar", "ctrl+z desfazer",
             "m seleção retangular", "p pincel", "shift+e borracha", "t texto", "ctrl+shift+c recortar para seleção"],
    "kdenlive": ["ctrl+n projeto novo", "ctrl+o abrir", "ctrl+s salvar", "space play/pause", "shift+r cortar no cursor",
                 "ctrl+enter renderizar", "i/o marcar entrada/saída", "ctrl+z desfazer"],
    "krita": ["ctrl+n novo", "ctrl+s salvar", "b pincel", "e borracha", "ctrl+shift+e exportar", "ctrl+z desfazer"],
    "shotcut": ["ctrl+o abrir", "space play/pause", "s dividir no cursor", "ctrl+e exportar", "ctrl+z desfazer"],
}


# Pastas onde o programa guarda configuração (~/.config/<nome>, ~/.local/share/<nome>...).
def _dirs_for(name: str, app: dict[str, Any] | None, game: dict[str, Any] | None) -> list[Path]:
    home = Path.home()
    keys = {fold(name).replace(" ", ""), fold(name).replace(" ", "-"), fold(name)}
    if app:
        keys |= {app["id"], app["id"].split(".")[-1].lower()}
    dirs = []
    for key in keys:
        dirs += [home / ".config" / key, home / ".local/share" / key, home / f".{key}", home / ".var/app" / key]
    if app and app.get("id", "").count(".") >= 2:
        dirs += [home / ".var/app" / app["id"] / "config", Path("/var/lib/flatpak/app") / app["id"] / "current/active/files"]
    if game and game.get("store") == "steam":
        for root in knowledge.STEAM_DIRS:
            dirs += list((root / "steamapps/common").glob("*" + game["name"].split(":")[0][:20] + "*"))
    program = (app or {}).get("exec", "").split()[:1] or ((game or {}).get("launch") or [None])[:1]
    if program and program[0]:
        found = shutil.which(program[0]) or program[0]
        if os.path.isabs(found) and Path(found).resolve().parent not in SYSTEM_BIN_DIRS:
            dirs.append(Path(found).resolve().parent)  # pasta própria do programa, nunca a /usr/bin inteira
    for key in keys:  # KDE: atalhos ficam no kxmlgui5 (padrão do programa e os do usuário)
        dirs += [home / ".local/share/kxmlgui5" / key, Path("/usr/share/kxmlgui5") / key]
    seen, result = set(), []
    for folder in dirs:
        if folder.is_dir() and folder.resolve() not in seen and folder.resolve() != home:
            seen.add(folder.resolve())
            result.append(folder)
    return result


def _config_files(name: str, app: dict[str, Any] | None) -> list[Path]:
    """Arquivos soltos de configuração: ~/.config/<programa>rc (KDE), ~/.config/<programa>.conf etc."""
    keys = {fold(name).replace(" ", "")} | ({app["id"].split(".")[-1].lower()} if app else set())
    config = Path.home() / ".config"
    return [p for key in keys for p in (config / f"{key}rc", config / f"{key}.conf", config / f"{key}.ini") if p.is_file()]


# Percorre as pastas com limite de profundidade e de quantidade de arquivos.
def _walk(folders: list[Path]) -> tuple[list[Path], dict[str, int]]:
    files, kinds = [], {}
    for folder in folders:
        base_depth = len(folder.parts)
        for root, subdirs, names in os.walk(folder):
            if len(Path(root).parts) - base_depth >= MAX_DEPTH:
                subdirs[:] = []
            subdirs[:] = [d for d in subdirs if not d.startswith((".git", "cache", "Cache", "logs"))]
            for name in names:
                path = Path(root) / name
                files.append(path)
                kinds[path.suffix.lower() or "(sem)"] = kinds.get(path.suffix.lower() or "(sem)", 0) + 1
                if len(files) >= MAX_FILES:
                    return files, kinds
    return files, kinds


# Decide se um par (ação, teclas) é um atalho de verdade ou só um texto qualquer.
def _is_shortcut(action: str, keys: str) -> bool:
    """Tecla de verdade: combinação com modificador, 'key.keyboard.x', ou tecla solta num item com nome de tecla."""
    if re.search(r"ctrl|control|alt|shift|meta|super|<primary>|key\.(?:keyboard|mouse)", keys, re.IGNORECASE):
        return bool(_COMBO.search(keys))
    return bool(_KEYISH_NAME.search(action)) and bool(re.fullmatch(r"[a-z0-9]|f\d{1,2}|space|tab|esc(?:ape)?|enter",
                                                                    keys, re.IGNORECASE))


def _controls_from(path: Path) -> list[dict[str, str]]:
    if SECRET_NAMES.search(path.name) or path.suffix.lower() not in TEXT_SUFFIXES:
        return []
    try:
        if path.stat().st_size > MAX_TEXT_BYTES:
            return []
        text = path.read_text(encoding="utf-8", errors="strict")
    except (OSError, UnicodeDecodeError):
        return []
    found = []
    for match in re.finditer(r'(?:action\s+"([^"]+)"\s+"([^"]+)")|(?:<Action\s+name="([^"]+)"[^>]*shortcut="([^"]+)")|'
                             r'(?:^\s*([\w.\- ]{2,60})\s*[=:]\s*"?([^"\n]{1,40})"?\s*$)', text, re.MULTILINE):
        action = match.group(1) or match.group(3) or match.group(5)
        keys = match.group(2) or match.group(4) or match.group(6)
        if action and keys and _is_shortcut(action, keys.strip()):
            found.append({"action": action.strip(), "keys": keys.strip(), "file": path.name})
    return found


# Primeiras linhas do manual (man) ou do --help do programa.
def _manual(name: str, app: dict[str, Any] | None) -> list[str]:
    program = ((app or {}).get("exec") or name).split()[0]
    if not shutil.which("man"):
        return []
    try:
        out = subprocess.run(["man", "-P", "cat", Path(program).name], capture_output=True, text=True, timeout=10,
                             env={**os.environ, "MANWIDTH": "100"})
    except (OSError, subprocess.SubprocessError):
        return []
    return [line for line in out.stdout.splitlines() if line.strip()][:MAN_LINES]


# "estuda o X": acha o programa, lê atalhos e manual e guarda tudo em ~/.tony/apps/<nome>.json.
def study(name: str) -> dict[str, Any]:
    """Acha o programa, lê o que dá para aprender e guarda em ~/.tony/apps/<nome>.json."""
    if knowledge.is_stale():
        knowledge.learn()
    data = knowledge.load()
    game = knowledge.find_game(name, data)
    app = None if game else knowledge.find_app(name, data)
    folders = _dirs_for(name, app, game)
    if not (app or game or folders):
        raise TonyError(f"Não achei o programa '{name}' neste PC.", "Confira o nome ou instale; depois `tony aprender`.")
    files, kinds = _walk(folders)
    files = _config_files(name, app) + files
    controls: list[dict[str, str]] = []
    if game and game.get("key") == "minecraft":
        controls += [{"action": k, "keys": v, "file": "options.txt"} for k, v in (game.get("keybinds") or {}).items()]
    for path in files:
        if CONTROL_FILE.search(path.name) and len(controls) < MAX_CONTROLS:
            controls += _controls_from(path)
    key = fold((game or app or {}).get("name", name)).split(":")[0].strip()
    result = {
        "program": (game or app or {}).get("name", name), "studied": datetime.now().isoformat(timespec="seconds"),
        "launch": (game or {}).get("launch") or (app or {}).get("exec"), "folders": [str(f) for f in folders],
        "files_seen": len(files), "file_types": dict(sorted(kinds.items(), key=lambda kv: -kv[1])[:12]),
        "controls": controls[:MAX_CONTROLS], "cheatsheet": next((v for k, v in CHEATSHEETS.items() if k in key), []),
        "manual": _manual(name, app),
        "privacy": "Arquivos de conta/senha/token/cookie/chave/histórico foram pulados.",
    }
    out_dir = load_settings().home / "apps"
    out_dir.mkdir(parents=True, exist_ok=True)
    saved = out_dir / f"{re.sub(r'[^a-z0-9]+', '-', key) or 'programa'}.json"
    saved.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return {**{k: v for k, v in result.items() if k not in ("controls", "manual")},
            "controls_found": len(result["controls"]), "controls_sample": result["controls"][:25],
            "manual_lines": len(result["manual"]), "saved_to": str(saved)}
