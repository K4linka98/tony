"""Pedidos do dia a dia: volume do som, horas/data e fechar programas.

`everyday(passo, dobrado)` é um handler do parser; as outras funções executam as ações.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from datetime import datetime
from typing import Any

from tony.actions import Action, clean_arg
from tony.errors import TonyError

VOLUME_STEP = 10
TOOL_TIMEOUT_SECONDS = 10
WEEKDAYS = ("segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo")
MONTHS = ("janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro",
          "outubro", "novembro", "dezembro")
# Fechar estes derrubaria a sessão, o terminal da IA ou o próprio Tony.
# Processos do sistema que o Tony se RECUSA a fechar (fechar o kwin, por exemplo, derrubaria a tela).
PROTECTED_PROCESSES = frozenset({
    "systemd", "init", "plasmashell", "kwin", "kwin_wayland", "kwin_x11", "xorg", "xwayland", "sddm", "gdm",
    "gnome-shell", "mutter", "explorer", "explorer.exe", "finder", "dock", "loginwindow", "windowserver",
    "python", "python3", "bash", "zsh", "fish", "sh", "claude", "node", "codex", "gemini", "kimi", "tony",
    "sshd", "dbus-daemon", "pipewire", "wireplumber", "pulseaudio", "networkmanager",
})

_VOLUME = re.compile(r"\b(?:volume|som|audio|mudo)\b")
_CLOSE_VERBS = r"^(?:fecha|feche|fechar|encerra|encerre|encerrar|finaliza|finalize|mata|mate|close|quit|kill)\s+"


# ---------------------------------------------------------------- parser
# Handler do parser para frases do dia a dia (horas, volume, fechar programa).
def everyday(step: str, folded: str) -> Action | None:
    for handler in (_clock, _volume, _close_app):
        action = handler(step, folded)
        if action is not None:
            return action
    return None


def _clock(step: str, folded: str) -> Action | None:
    if re.match(r"^(?:que\s+horas?\s+(?:sao|e|eh)|qual\s+(?:e\s+)?a\s+hora|horas?\s*\??$|what\s+time)", folded):
        return Action("clock")
    if re.match(r"^(?:que\s+dia\s+(?:e|eh)\s+hoje|qual\s+(?:e\s+)?a\s+data(?:\s+de\s+hoje)?|que\s+data\s+e\s+hoje|"
                r"hoje\s+e\s+que\s+dia|what\s+day)", folded):
        return Action("clock")
    return None


def _volume(step: str, folded: str) -> Action | None:
    if not _VOLUME.search(folded) and not re.match(r"^(?:muta|mute|desmuta|unmute|silencia)\b", folded):
        return None
    if re.match(r"^(?:qual|quanto)\b", folded):
        return Action("volume_get")
    if re.search(r"\b(?:desmuta|unmute|tira\s+do\s+mudo|tire\s+do\s+mudo|liga\s+o\s+som|ativa\s+o\s+som)\b", folded):
        return Action("volume_set", {"mute": False})
    if re.search(r"\b(?:muta|mute|silencia|silencie|deixa\s+(?:no\s+)?mudo|desliga\s+o\s+som|tira\s+o\s+som)\b", folded):
        return Action("volume_set", {"mute": True})
    number = re.search(r"(\d{1,3})\s*%?", folded)
    if number and re.search(r"\b(?:em|para|pra|no|a|volume)\s+\d", folded):
        return Action("volume_set", {"level": min(int(number.group(1)), 100)})
    if re.match(r"^(?:aumenta|aumente|sobe|suba|levanta|mais|turn\s+up|raise)\b", folded):
        return Action("volume_set", {"delta": VOLUME_STEP})
    if re.match(r"^(?:abaixa|abaixe|diminui|diminua|baixa|baixe|reduz|reduza|menos|turn\s+down|lower)\b", folded):
        return Action("volume_set", {"delta": -VOLUME_STEP})
    return None


def _close_app(step: str, folded: str) -> Action | None:
    match = re.match(_CLOSE_VERBS + r"(?:o\s+|a\s+)?(?:programa\s+|aplicativo\s+|app\s+)?", folded)
    if not match:
        return None
    rest = folded[match.end():]
    if not rest or re.match(r"^(?:navegador|browser|aba|guia|tab|janela|tudo)\b", rest):
        return None  # o navegador/aba do Tony é tratado em outro lugar; "tudo" é perigoso demais
    name = clean_arg(step[match.end():])
    return Action("close_app", {"name": name}) if name else None


# ---------------------------------------------------------------- execução
# Data e hora por extenso em português (usa as listas WEEKDAYS e MONTHS).
def clock() -> dict[str, Any]:
    now = datetime.now()
    return {"time": now.strftime("%H:%M"), "date": now.strftime("%d/%m/%Y"),
            "text": f"{now:%H:%M} de {WEEKDAYS[now.weekday()]}, {now.day} de {MONTHS[now.month - 1]} de {now.year}"}


def _run(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, capture_output=True, text=True, timeout=TOOL_TIMEOUT_SECONDS)


def _linux_volume() -> tuple[int, bool] | None:
    if shutil.which("wpctl"):
        out = _run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"]).stdout
        found = re.search(r"([\d.]+)", out)
        if found:
            return round(float(found.group(1)) * 100), "MUTED" in out
    if shutil.which("pactl"):
        level = re.search(r"(\d+)%", _run(["pactl", "get-sink-volume", "@DEFAULT_SINK@"]).stdout)
        muted = "yes" in _run(["pactl", "get-sink-mute", "@DEFAULT_SINK@"]).stdout
        if level:
            return int(level.group(1)), muted
    return None


def volume_get() -> dict[str, Any]:
    if sys.platform.startswith("linux"):
        current = _linux_volume()
        if current:
            return {"volume": current[0], "muted": current[1]}
    elif sys.platform == "darwin":
        out = _run(["osascript", "-e", "output volume of (get volume settings)"]).stdout.strip()
        if out.isdigit():
            return {"volume": int(out)}
    raise TonyError("Não consegui ler o volume.", "No Linux instale o wireplumber (wpctl) ou o pactl.")


# Muda o volume: nível exato, subir/descer (delta) ou mudo. Cada sistema tem sua ferramenta (abaixo).
def volume_set(level: int | None = None, delta: int | None = None, mute: bool | None = None) -> dict[str, Any]:
    if sys.platform.startswith("linux"):
        _linux_volume_set(level, delta, mute)
    elif sys.platform == "darwin":
        _mac_volume_set(level, delta, mute)
    elif sys.platform == "win32":
        _windows_volume_set(delta, mute)
        return {"changed": True}
    else:
        raise TonyError(f"Sistema não suportado: {sys.platform}", "")
    return {"changed": True, **volume_get()}


# Linux: usa o wpctl (PipeWire) ou, se não houver, o pactl (PulseAudio).
def _linux_volume_set(level: int | None, delta: int | None, mute: bool | None) -> None:
    if shutil.which("wpctl"):
        sink = "@DEFAULT_AUDIO_SINK@"
        if mute is not None:
            _run(["wpctl", "set-mute", sink, "1" if mute else "0"])
        elif level is not None:
            _run(["wpctl", "set-volume", sink, f"{level}%"])
        elif delta is not None:
            _run(["wpctl", "set-mute", sink, "0"])
            _run(["wpctl", "set-volume", "-l", "1.0", sink, f"{abs(delta)}%{'+' if delta > 0 else '-'}"])
        return
    if shutil.which("pactl"):
        sink = "@DEFAULT_SINK@"
        if mute is not None:
            _run(["pactl", "set-sink-mute", sink, "1" if mute else "0"])
        elif level is not None:
            _run(["pactl", "set-sink-volume", sink, f"{level}%"])
        elif delta is not None:
            current = (_linux_volume() or (50, False))[0]
            _run(["pactl", "set-sink-volume", sink, f"{max(0, min(100, current + delta))}%"])
        return
    raise TonyError("Não achei controle de som.", "Instale o wireplumber (wpctl) ou o pulseaudio-utils (pactl).")


def _mac_volume_set(level: int | None, delta: int | None, mute: bool | None) -> None:
    if mute is not None:
        _run(["osascript", "-e", f"set volume output muted {'true' if mute else 'false'}"])
        return
    if level is None:
        level = max(0, min(100, volume_get()["volume"] + (delta or 0)))
    _run(["osascript", "-e", f"set volume output volume {level}"])


def _windows_volume_set(delta: int | None, mute: bool | None) -> None:
    from tony.desktop import _pyautogui

    gui = _pyautogui()
    if mute is not None:
        gui.press("volumemute")
        return
    if delta is None:
        raise TonyError("No Windows o Tony só aumenta/diminui/muta o volume.", 'Ex.: tony "aumenta o volume".')
    gui.press("volumeup" if delta > 0 else "volumedown", presses=max(1, abs(delta) // 2))


# Pede educadamente para o programa fechar (ele ainda pode perguntar "salvar alterações?").
def close_app(name: str) -> dict[str, Any]:
    """Pede para o programa fechar (SIGTERM / taskkill sem /F): ele ainda pode perguntar se quer salvar."""
    process = re.sub(r"\s+", "-", name.strip().lower())
    if process in PROTECTED_PROCESSES or process.removesuffix(".exe") in PROTECTED_PROCESSES:
        raise TonyError(f"Não fecho '{name}': é parte do sistema ou da própria IA.", "Feche pela janela do programa.")
    if sys.platform == "win32":
        exe = process if process.endswith(".exe") else process + ".exe"
        out = _run(["taskkill", "/IM", exe])
        if out.returncode != 0:
            raise TonyError(f"Não achei o programa '{name}' aberto.", "Use o nome do processo (ex.: chrome, notepad).")
        return {"closed": exe}
    uid = str(os.getuid())  # type: ignore[attr-defined]
    for candidate in (process, process.replace("-", "_"), process.replace("-", "")):
        if _run(["pkill", "-TERM", "-u", uid, "-i", "-x", candidate]).returncode == 0:
            return {"closed": candidate}
    raise TonyError(f"Não achei o programa '{name}' aberto.",
                    "Use o nome do processo (veja com: executa \"ps -u $USER -o comm=\").")
