"""Área de transferência: colar texto funciona em qualquer layout de teclado (ABNT2, US...).

Digitar "/tp" tecla por tecla sai errado num teclado ABNT2; colando, o texto chega exato.
"""

from __future__ import annotations

import shutil
import subprocess
import sys

from tony.errors import TonyError

# Nenhum programa externo pode travar o Tony: cada um tem no máximo 5 segundos.
TIMEOUT_SECONDS = 5


# qdbus conversa com programas do KDE (aqui, o klipper = área de transferência do KDE).
# O nome muda entre distribuições, então testamos os três.
def _qdbus() -> str | None:
    return shutil.which("qdbus6") or shutil.which("qdbus-qt6") or shutil.which("qdbus")


# Roda um programa externo. input= manda texto pela entrada padrão; capture_output guarda a saída.
def _run(args: list[str], stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, input=stdin, capture_output=True, text=True, timeout=TIMEOUT_SECONDS)


# Lê o que está na área de transferência (para devolver depois). Falhar aqui não é grave: devolve None.
def get() -> str | None:
    try:
        if sys.platform.startswith("linux"):
            if shutil.which("wl-paste"):
                return _run(["wl-paste", "--no-newline"]).stdout
            qdbus = _qdbus()
            if qdbus:
                return _run([qdbus, "org.kde.klipper", "/klipper", "getClipboardContents"]).stdout.rstrip("\n")
            if shutil.which("xclip"):
                return _run(["xclip", "-selection", "clipboard", "-o"]).stdout
        import pyperclip

        return pyperclip.paste()
    except Exception:  # noqa: BLE001 — ler o conteúdo antigo é opcional
        return None


# Coloca texto na área de transferência tentando, em ordem, wl-copy (Wayland), klipper (KDE) e xclip (X11).
# No Windows/macOS usa a biblioteca pyperclip.
def set_text(text: str) -> str:
    """Coloca o texto na área de transferência. Devolve o método usado."""
    if sys.platform.startswith("linux"):
        attempts = []
        if shutil.which("wl-copy"):
            attempts.append(("wl-copy", ["wl-copy"], text))
        qdbus = _qdbus()
        if qdbus:
            attempts.append(("klipper", [qdbus, "org.kde.klipper", "/klipper", "setClipboardContents", text], None))
        if shutil.which("xclip"):
            attempts.append(("xclip", ["xclip", "-selection", "clipboard"], text))
        # Cada tentativa é uma tupla (nome, comando, texto). "Desempacotamos" os 3 valores direto no for.
        # returncode == 0 quer dizer que o programa funcionou.
        for method, args, stdin in attempts:
            try:
                if _run(args, stdin).returncode == 0:
                    return method
            except (OSError, subprocess.SubprocessError):
                continue
        raise TonyError("Não consegui usar a área de transferência.", "Instale o wl-clipboard (wl-copy).")
    try:
        import pyperclip

        pyperclip.copy(text)
        return "pyperclip"
    except Exception as exc:  # noqa: BLE001
        raise TonyError("Não consegui usar a área de transferência.", "Rode `tony doctor --fix`.") from exc
