"""Controle do desktop (fora do navegador): teclado, mouse, janelas, print.

Linux X11  -> xdotool / wmctrl
Linux Wayland -> ydotool (teclas/mouse/texto), wtype (wlroots), kdotool (janelas no KDE)
Windows/macOS -> pyautogui (+ pyperclip para texto com acento)
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from tony import wl_keyboard  # teclado virtual nativo do Wayland (não-HID), sem depender de programa externo
from tony.errors import TonyError

# Em qual sistema estamos? Muitas funções abaixo fazem uma coisa diferente em cada um.
IS_WINDOWS = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"
IS_LINUX = sys.platform.startswith("linux")

XDOTOOL_KEYS = {
    "ctrl": "ctrl", "alt": "alt", "altgr": "ISO_Level3_Shift", "shift": "shift", "super": "super", "command": "super",
    "enter": "Return", "tab": "Tab", "escape": "Escape", "space": "space", "backspace": "BackSpace",
    "delete": "Delete", "up": "Up", "down": "Down", "left": "Left", "right": "Right", "home": "Home",
    "end": "End", "pageup": "Prior", "pagedown": "Next", **{f"f{i}": f"F{i}" for i in range(1, 13)},
}
# códigos evdev usados pelo ydotool
_LETTERS = "qwertyuiop", "asdfghjkl", "zxcvbnm"
# Nome da tecla -> código do Linux (evdev), usado pelo teclado virtual no Wayland.
EVDEV_KEYS: dict[str, int] = {
    "ctrl": 29, "shift": 42, "alt": 56, "altgr": 100, "super": 125, "command": 125, "enter": 28, "tab": 15,
    "escape": 1, "space": 57, "backspace": 14, "delete": 111, "up": 103, "down": 108, "left": 105, "right": 106,
    "home": 102, "end": 107, "pageup": 104, "pagedown": 109, "f11": 87, "f12": 88,
    **{f"f{i}": 58 + i for i in range(1, 11)},
    **{c: 16 + i for i, c in enumerate(_LETTERS[0])}, **{c: 30 + i for i, c in enumerate(_LETTERS[1])},
    **{c: 44 + i for i, c in enumerate(_LETTERS[2])},
    **{str(d): d + 1 for d in range(1, 10)}, "0": 11,
}
PYAUTOGUI_KEYS = {"super": "win", "command": "command", "escape": "esc", "pageup": "pageup", "pagedown": "pagedown"}


# Wayland é o sistema de janelas moderno do Linux; nele as ferramentas antigas (xdotool) não funcionam.
def is_wayland() -> bool:
    return IS_LINUX and (os.environ.get("XDG_SESSION_TYPE") == "wayland" or bool(os.environ.get("WAYLAND_DISPLAY")))


def _run(args: list[str]) -> bool:
    try:
        return subprocess.run(args, capture_output=True, timeout=15).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _lines(args: list[str]) -> list[str]:
    """Saída de um programa, linha por linha ([] se ele falhar)."""
    try:
        done = subprocess.run(args, check=False, capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return []
    return [line.strip() for line in done.stdout.splitlines() if line.strip()] if done.returncode == 0 else []


def focus_window_where(name: str, accept) -> dict[str, Any] | None:
    """Foca a primeira janela com `name` no título que passa no teste `accept(título)`.

    Serve para escolher a janela certa quando há várias parecidas (ex.: "Minecraft Launcher" e
    "Minecraft 26.4 - Singleplayer": só a segunda é o jogo). None = nenhuma serviu ou não dá para
    listar janelas aqui; aí quem chamou usa o focus_window comum.
    """
    if not IS_LINUX:
        return None
    tool = "kdotool" if is_wayland() else "xdotool"
    if not shutil.which(tool):
        return None
    for window in _lines([tool, "search", "--name", name]):
        title = " ".join(_lines([tool, "getwindowname", window]))
        if title and accept(title) and _run([tool, "windowactivate", window]):
            return {"focused": title, "method": tool}
    return None


# Carrega o pyautogui só quando precisa (no Linux sem tela ele daria erro ao importar).
def _pyautogui():
    try:
        import pyautogui

        pyautogui.FAILSAFE = True
        return pyautogui
    except Exception as exc:  # ImportError, falta de DISPLAY, etc.
        raise TonyError(f"Controle de desktop indisponível: {exc}", _missing_tool_hint()) from exc


def _missing_tool_hint() -> str:
    if is_wayland():
        return ("Você está no Wayland: instale o ydotool e ative o serviço "
                "(ex.: `sudo pacman -S ydotool` / `sudo apt install ydotool`, depois `systemctl --user enable --now ydotool`). "
                "Veja `tony doctor`.")
    if IS_LINUX:
        return "Instale o xdotool e o wmctrl (ex.: `sudo apt install xdotool wmctrl`). Veja `tony doctor`."
    return "Rode `tony doctor --fix` para instalar o pyautogui."


# ---------------------------------------------------------------- teclado
# Aperta um atalho no desktop: teclado virtual no Wayland, xdotool no X11, pyautogui no Windows/macOS.
def press_keys(keys: list[str]) -> dict[str, Any]:
    if not keys:
        raise TonyError("Nenhuma tecla informada.", "Ex.: tony \"aperta ctrl+c\"")
    if IS_LINUX and not is_wayland() and shutil.which("xdotool"):
        if _run(["xdotool", "key", "+".join(XDOTOOL_KEYS.get(k, k) for k in keys)]):
            return {"pressed": keys, "method": "xdotool"}
    if is_wayland():
        # 1º o teclado NATIVO do Tony (protocolo do compositor, não-HID, sem programa externo): passa pelo
        # Kaspersky. 2º o wtype (mesmo protocolo, mas externo). 3º o ydotool (via /dev/uinput, pode ser bloqueado).
        if wl_keyboard.available() and all(k in wl_keyboard.NAME_CODE for k in keys):
            if wl_keyboard.keys_by_name(keys, True) and wl_keyboard.keys_by_name(list(reversed(keys)), False):
                return {"pressed": keys, "method": "wl_keyboard"}
        if shutil.which("wtype"):
            wmods = {"ctrl": "ctrl", "alt": "alt", "shift": "shift", "super": "logo", "command": "logo", "altgr": "altgr"}
            mods = [k for k in keys if k in wmods]
            main = [k for k in keys if k not in wmods]
            args = ["wtype"] + [a for m in mods for a in ("-M", wmods[m])]
            args += [a for k in main for a in ("-k", XDOTOOL_KEYS.get(k, k))] + [a for m in mods for a in ("-m", wmods[m])]
            if len(args) > 1 and _run(args):
                return {"pressed": keys, "method": "wtype"}
        if shutil.which("ydotool") and all(k in EVDEV_KEYS for k in keys):
            codes = [EVDEV_KEYS[k] for k in keys]
            sequence = [f"{c}:1" for c in codes] + [f"{c}:0" for c in reversed(codes)]
            if _run(["ydotool", "key", *sequence]):
                return {"pressed": keys, "method": "ydotool"}
        raise TonyError("Não consegui apertar teclas no Wayland.", _missing_tool_hint())
    gui = _pyautogui()
    gui.hotkey(*[PYAUTOGUI_KEYS.get(k, k) for k in keys])
    return {"pressed": keys, "method": "pyautogui"}


# Digita texto no desktop: xdotool no X11, wtype/ydotool no Wayland, pyautogui no Windows/macOS.
# Nesses dois, texto com acento é colado pela área de transferência (Ctrl+V), porque digitar acentos falha.
def type_text(text: str) -> dict[str, Any]:
    if IS_LINUX and not is_wayland() and shutil.which("xdotool"):
        if _run(["xdotool", "type", "--delay", "15", "--", text]):
            return {"typed": text, "method": "xdotool"}
    if is_wayland():
        # Texto ASCII pelo teclado nativo (passa pelo Kaspersky); acento/emoji seguem pelo wtype/ydotool.
        if text.isascii() and wl_keyboard.available() and wl_keyboard.type_text(text):
            return {"typed": text, "method": "wl_keyboard"}
        for args in (["wtype", "--", text], ["ydotool", "type", "--", text]):
            if shutil.which(args[0]) and _run(args):
                return {"typed": text, "method": args[0]}
        raise TonyError("Não consegui digitar no Wayland.", _missing_tool_hint())
    gui = _pyautogui()
    if text.isascii():
        gui.write(text, interval=0.02)
        return {"typed": text, "method": "pyautogui"}
    try:
        import pyperclip
    except ImportError as exc:
        raise TonyError("Texto com acento precisa do pyperclip.", "Rode `tony doctor --fix`.") from exc
    pyperclip.copy(text)
    gui.hotkey("command" if IS_MAC else "ctrl", "v")
    return {"typed": text, "method": "clipboard"}


# ---------------------------------------------------------------- mouse
def mouse_click(x: int, y: int, button: str = "left") -> dict[str, Any]:
    if IS_LINUX and not is_wayland() and shutil.which("xdotool"):
        if _run(["xdotool", "mousemove", str(x), str(y), "click", "3" if button == "right" else "1"]):
            return {"clicked": [x, y], "button": button, "method": "xdotool"}
    if is_wayland():
        if wl_keyboard.click(x, y, button):  # mouse nativo (fake_input do KDE): não-HID, passa pelo Kaspersky
            return {"clicked": [x, y], "button": button, "method": "wl_keyboard"}
        if shutil.which("ydotool") and _run(["ydotool", "mousemove", "--absolute", "-x", str(x), "-y", str(y)]):
            time.sleep(0.1)
            if _run(["ydotool", "click", "0xC1" if button == "right" else "0xC0"]):
                return {"clicked": [x, y], "button": button, "method": "ydotool"}
        raise TonyError("Não consegui clicar no Wayland.", _missing_tool_hint())
    _pyautogui().click(x, y, button=button)
    return {"clicked": [x, y], "button": button, "method": "pyautogui"}


def mouse_move(x: int, y: int) -> dict[str, Any]:
    if IS_LINUX and not is_wayland() and shutil.which("xdotool"):
        if _run(["xdotool", "mousemove", str(x), str(y)]):
            return {"moved": [x, y], "method": "xdotool"}
    if is_wayland():
        if wl_keyboard.move_abs(x, y):  # mouse nativo (fake_input do KDE): não-HID, passa pelo Kaspersky
            return {"moved": [x, y], "method": "wl_keyboard"}
        if shutil.which("ydotool") and _run(["ydotool", "mousemove", "--absolute", "-x", str(x), "-y", str(y)]):
            return {"moved": [x, y], "method": "ydotool"}
        raise TonyError("Não consegui mover o mouse no Wayland.", _missing_tool_hint())
    _pyautogui().moveTo(x, y, duration=0.3)
    return {"moved": [x, y], "method": "pyautogui"}


# ---------------------------------------------------------------- janelas
# Traz para a frente a janela cujo título contém o texto pedido.
def focus_window(title: str) -> dict[str, Any]:
    if IS_LINUX:
        attempts = []
        if not is_wayland():
            attempts += [["wmctrl", "-a", title], ["xdotool", "search", "--name", title, "windowactivate"]]
        attempts.append(["kdotool", "search", "--name", title, "windowactivate"])
        for args in attempts:
            if shutil.which(args[0]) and _run(args):
                return {"focused": title, "method": args[0]}
        hint = ("No KDE Wayland instale o kdotool; no GNOME Wayland não há forma genérica de focar janelas."
                if is_wayland() else "Instale o wmctrl ou o xdotool.")
        raise TonyError(f"Não consegui focar a janela '{title}'.", hint)
    if IS_MAC:
        script = ['on run argv', 'tell application "System Events" to set frontmost of '
                  '(first process whose name contains (item 1 of argv)) to true', 'end run']
        args = ["osascript"] + [a for line in script for a in ("-e", line)] + [title]
        if _run(args):
            return {"focused": title, "method": "osascript"}
        raise TonyError(f"Janela '{title}' não encontrada.", "Use o nome do aplicativo.")
    try:
        import pygetwindow
    except ImportError as exc:
        raise TonyError("Foco de janela precisa do pygetwindow.", "Rode `tony doctor --fix`.") from exc
    windows = [w for w in pygetwindow.getAllWindows() if title.lower() in w.title.lower()]
    if not windows:
        raise TonyError(f"Janela '{title}' não encontrada.", "Confira o título da janela.")
    windows[0].activate()
    return {"focused": windows[0].title, "method": "pygetwindow"}


# ---------------------------------------------------------------- print
# Apaga prints SÓ dentro da pasta de prints do Tony: um caminho fora dela é recusado.
def delete_screenshots(folder: Path, path: str | None = None) -> dict[str, Any]:
    """Apaga um print (ou todos os da pasta). Por segurança, só apaga dentro da pasta de prints do Tony.

    É o passo que a IA chama depois de olhar e guardar o print na memória — para nunca acumular imagens.
    """
    folder = folder.resolve()
    if path:
        target = Path(path).expanduser().resolve()
        if folder not in target.parents:
            raise TonyError("Só apago prints dentro da pasta de prints do Tony.", f"Pasta: {folder}")
        existed = target.exists()
        target.unlink(missing_ok=True)
        return {"deleted": [str(target)] if existed else [], "faltou": not existed}
    shots = list(folder.glob("*.png")) if folder.is_dir() else []
    for shot in shots:
        shot.unlink(missing_ok=True)
    return {"deleted": [str(s) for s in shots], "quantos": len(shots)}


# Print da tela inteira salvo na pasta de prints (a IA olha e depois manda apagar).
def screenshot(folder: Path) -> dict[str, Any]:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"desktop_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
    if IS_LINUX:
        tools = [["spectacle", "-b", "-n", "-f", "-o", str(path)], ["gnome-screenshot", "-f", str(path)],
                 ["grim", str(path)], ["scrot", str(path)], ["import", "-window", "root", str(path)]]
        for args in tools:
            if shutil.which(args[0]) and _run(args) and path.exists():
                return {"screenshot": str(path), "method": args[0]}
    try:
        from PIL import ImageGrab

        ImageGrab.grab().save(path)
        return {"screenshot": str(path), "method": "PIL"}
    except Exception as exc:
        raise TonyError(f"Não consegui tirar print da tela: {exc}",
                        "No Linux instale spectacle, gnome-screenshot ou grim; em outros sistemas rode `tony doctor --fix`.") from exc
