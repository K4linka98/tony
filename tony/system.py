"""Ações de sistema multiplataforma: comandos, apps, terminal, arquivos."""

from __future__ import annotations

import configparser
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from tony.config import COMMAND_TIMEOUT_SECONDS
from tony.errors import TonyError
from tony.textutil import fold

# Limites: saídas e arquivos grandes são cortados para não estourar o contexto da IA.
MAX_OUTPUT_CHARS = 20_000
MAX_READ_BYTES = 200_000
MAX_LIST_ENTRIES = 500
IS_WINDOWS = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"

# nome falado -> candidatos por sistema
# Nome falado -> executável em cada sistema ("vscode" é "code" no Linux e "Visual Studio Code" no macOS).
APP_ALIASES: dict[str, dict[str, tuple[str, ...]]] = {
    "vscode": {"linux": ("code", "codium", "code-oss"), "mac": ("Visual Studio Code",), "win": ("code",)},
    "visual studio code": {"linux": ("code",), "mac": ("Visual Studio Code",), "win": ("code",)},
    "chrome": {"linux": ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"),
               "mac": ("Google Chrome",), "win": ("chrome",)},
    "firefox": {"linux": ("firefox",), "mac": ("Firefox",), "win": ("firefox",)},
    "calculadora": {"linux": ("gnome-calculator", "kcalc", "galculator", "qalculate-gtk"),
                    "mac": ("Calculator",), "win": ("calc",)},
    "bloco de notas": {"linux": ("gnome-text-editor", "gedit", "kate", "kwrite", "mousepad", "xed"),
                       "mac": ("TextEdit",), "win": ("notepad",)},
    "editor de texto": {"linux": ("gnome-text-editor", "gedit", "kate", "kwrite", "mousepad"),
                        "mac": ("TextEdit",), "win": ("notepad",)},
    "arquivos": {"linux": ("nautilus", "dolphin", "thunar", "nemo", "pcmanfm"), "mac": ("Finder",), "win": ("explorer",)},
    "explorador de arquivos": {"linux": ("nautilus", "dolphin", "thunar", "nemo"), "mac": ("Finder",), "win": ("explorer",)},
    "configuracoes": {"linux": ("gnome-control-center", "systemsettings"), "mac": ("System Settings",),
                      "win": ("ms-settings:",)},
    "paint": {"linux": ("pinta", "kolourpaint", "gimp"), "mac": ("Preview",), "win": ("mspaint",)},
    "spotify": {"linux": ("spotify",), "mac": ("Spotify",), "win": ("spotify",)},
    "discord": {"linux": ("discord",), "mac": ("Discord",), "win": ("discord",)},
    "telegram": {"linux": ("telegram-desktop", "Telegram"), "mac": ("Telegram",), "win": ("telegram",)},
    "steam": {"linux": ("steam",), "mac": ("Steam",), "win": ("steam",)},
}
# Terminais testados em ordem até achar um instalado.
LINUX_TERMINALS = ("x-terminal-emulator", "gnome-terminal", "konsole", "ptyxis", "kgx", "xfce4-terminal",
                   "kitty", "alacritty", "wezterm", "foot", "tilix", "mate-terminal", "lxterminal", "xterm")


def _platform_key() -> str:
    return "win" if IS_WINDOWS else "mac" if IS_MAC else "linux"


# Abre um programa "solto": o Tony não espera ele fechar e ele não morre junto com o Tony.
def _spawn(args: list[str], env: dict[str, str] | None = None) -> None:
    """Abre um programa sem prender o Tony nem herdar o terminal."""
    kwargs: dict[str, Any] = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if IS_WINDOWS:
        kwargs["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen(args, env={**os.environ, **(env or {})}, **kwargs)


# Transforma "~/x" ou um caminho relativo num caminho completo, a partir da pasta atual (cwd).
def resolve_path(path: str, cwd: str | None) -> Path:
    expanded = Path(os.path.expandvars(path.strip().strip("\"'"))).expanduser()
    if not expanded.is_absolute():
        expanded = Path(cwd or Path.home()) / expanded
    return expanded


# ---------------------------------------------------------------- comandos
# "executa ...": roda um comando no terminal com tempo máximo e devolve a saída.
def run_command(command: str, cwd: str | None = None) -> dict[str, Any]:
    if not command.strip():
        raise TonyError("Comando vazio.", 'Ex.: tony \'executa "ls -la"\'')
    workdir = cwd if cwd and Path(cwd).is_dir() else str(Path.home())
    try:
        proc = subprocess.run(
            command, shell=True, cwd=workdir, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=COMMAND_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as exc:
        raise TonyError(f"O comando passou de {COMMAND_TIMEOUT_SECONDS}s e foi interrompido.",
                        "Para programas longos ou interativos use 'abre o terminal'.") from exc
    return {
        "command": command,
        "cwd": workdir,
        "returncode": proc.returncode,
        "stdout": proc.stdout[-MAX_OUTPUT_CHARS:],
        "stderr": proc.stderr[-MAX_OUTPUT_CHARS:],
        "ok": proc.returncode == 0,
    }


# ---------------------------------------------------------------- abrir coisas
def open_path(path: str, cwd: str | None = None) -> dict[str, Any]:
    target = resolve_path(path, cwd)
    if not target.exists():
        raise TonyError(f"Não existe: {target}", "Confira o caminho com 'lista os arquivos da pasta ...'.")
    if IS_WINDOWS:
        os.startfile(str(target))  # type: ignore[attr-defined]
    elif IS_MAC:
        _spawn(["open", str(target)])
    else:
        _spawn(["xdg-open", str(target)])
    return {"opened": str(target)}


def _linux_desktop_entries(name: str) -> Path | None:
    wanted = fold(name)
    dirs = [Path.home() / ".local/share/applications", Path("/usr/share/applications"),
            Path("/var/lib/flatpak/exports/share/applications"),
            Path.home() / ".local/share/flatpak/exports/share/applications", Path("/var/lib/snapd/desktop/applications")]
    best: Path | None = None
    for folder in dirs:
        if not folder.is_dir():
            continue
        for entry in folder.glob("*.desktop"):
            parser = configparser.ConfigParser(interpolation=None, strict=False)
            try:
                parser.read(entry, encoding="utf-8")
                section = parser["Desktop Entry"]
            except (configparser.Error, KeyError, UnicodeDecodeError):
                continue
            if section.get("NoDisplay", "false").lower() == "true":
                continue
            names = [fold(section.get(k, "")) for k in section if k == "name" or k.startswith("name[")]
            names.append(fold(entry.stem))
            if wanted in names:
                return entry
            if best is None and any(wanted in n for n in names if n):
                best = entry
    return best


# Abre um programa: apelidos conhecidos, depois atalhos .desktop, depois o que o Tony aprendeu.
def open_app(name: str) -> dict[str, Any]:
    key = fold(name).strip()
    candidates = APP_ALIASES.get(key, {}).get(_platform_key(), ()) + (name,)
    if IS_MAC:
        for app in candidates:
            if subprocess.run(["open", "-a", app], capture_output=True).returncode == 0:
                return {"opened_app": app}
        raise TonyError(f"Não achei o aplicativo '{name}'.", "Use o nome exato que aparece na pasta Aplicativos.")
    if IS_WINDOWS:
        for app in candidates:
            if app.endswith(":") or shutil.which(app):
                os.startfile(app)  # type: ignore[attr-defined]
                return {"opened_app": app}
        script = ("$n=$env:TONY_APP; $a=Get-StartApps | Where-Object { $_.Name -like \"*$n*\" } | Select-Object -First 1; "
                  "if ($a) { Start-Process ('shell:AppsFolder\\' + $a.AppID); $a.Name } else { exit 3 }")
        proc = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, text=True,
                              env={**os.environ, "TONY_APP": name})
        if proc.returncode == 0:
            return {"opened_app": proc.stdout.strip() or name}
        raise TonyError(f"Não achei o aplicativo '{name}'.", "Use o nome como aparece no Menu Iniciar.")
    for app in candidates:
        if shutil.which(app):
            _spawn([app])
            return {"opened_app": app}
    entry = _linux_desktop_entries(name)
    if entry:
        launcher = shutil.which("gtk-launch")
        _spawn([launcher, entry.stem] if launcher else ["gio", "launch", str(entry)])
        return {"opened_app": entry.stem}
    learned = _learned_app(name)
    if learned:
        return learned
    raise TonyError(f"Não achei o aplicativo '{name}'.", "Confira se está instalado ou use o nome do comando (ex.: 'code').")


# Último recurso: programas e jogos registrados por "tony aprender".
def _learned_app(name: str) -> dict[str, Any] | None:
    """Último recurso: o que o Tony aprendeu com `tony aprender` (jogos da Steam, Minecraft, apps)."""
    from tony import knowledge

    if knowledge.is_stale():
        knowledge.learn()
    data = knowledge.load()
    game = knowledge.find_game(name, data)
    if game and game.get("launch"):
        _spawn(game["launch"])
        return {"opened_app": game["name"], "learned": True}
    app = knowledge.find_app(name, data)
    if app and app.get("source") == "desktop":
        launcher = shutil.which("gtk-launch")
        if launcher:
            _spawn([launcher, app["id"]])
            return {"opened_app": app["name"], "learned": True}
    return None


def open_terminal() -> dict[str, Any]:
    if IS_WINDOWS:
        _spawn(["wt"] if shutil.which("wt") else ["cmd", "/c", "start", "cmd"])
        return {"opened_terminal": True}
    if IS_MAC:
        _spawn(["open", "-a", "Terminal"])
        return {"opened_terminal": "Terminal"}
    for term in LINUX_TERMINALS:
        if shutil.which(term):
            _spawn([term])
            return {"opened_terminal": term}
    raise TonyError("Nenhum terminal encontrado.", "Instale um terminal (ex.: konsole, gnome-terminal, xterm).")


# ---------------------------------------------------------------- arquivos
# Cria ou sobrescreve um arquivo de texto (cria as pastas que faltarem).
def write_file(path: str, content: str, cwd: str | None = None) -> dict[str, Any]:
    target = resolve_path(path, cwd)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return {"written": str(target), "bytes": len(content.encode("utf-8"))}


def make_dir(path: str, cwd: str | None = None) -> dict[str, Any]:
    target = resolve_path(path, cwd)
    target.mkdir(parents=True, exist_ok=True)
    return {"created_dir": str(target)}


# Lê um arquivo de texto (até MAX_READ_BYTES).
def read_file(path: str, cwd: str | None = None) -> dict[str, Any]:
    target = resolve_path(path, cwd)
    if not target.is_file():
        raise TonyError(f"Arquivo não encontrado: {target}", "Confira o nome com 'lista os arquivos'.")
    raw = target.read_bytes()[:MAX_READ_BYTES]
    if b"\x00" in raw[:4096]:
        return {"path": str(target), "binary": True, "size": target.stat().st_size}
    return {"path": str(target), "content": raw.decode("utf-8", errors="replace"),
            "truncated": target.stat().st_size > MAX_READ_BYTES}


# Lista o conteúdo de uma pasta: pastas primeiro, depois arquivos.
def list_files(path: str = ".", cwd: str | None = None) -> dict[str, Any]:
    target = resolve_path(path, cwd)
    if not target.is_dir():
        raise TonyError(f"Pasta não encontrada: {target}", "Confira o caminho.")
    entries = []
    for item in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))[:MAX_LIST_ENTRIES]:
        try:
            stat = item.stat()
        except OSError:
            continue
        entries.append({"name": item.name, "dir": item.is_dir(), "size": stat.st_size,
                        "modified": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds")})
    return {"path": str(target), "count": len(entries), "entries": entries}
