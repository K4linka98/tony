"""Janela em segundo plano: VER e MEXER num programa que não está na frente.

  tira um print da janela do minecraft      (vê mesmo com outra janela por cima)
  clica em 531 327 na janela do minecraft   (x, y = posição NA IMAGEM da janela)
  aperta esc na janela do minecraft
  digita /time set day na janela do minecraft

COMO LER ESTE ARQUIVO (para aprender):
  1) VER: no KDE o KWin fotografa uma janela mesmo coberta (kwin_capture.py faz a conversa
     com o KWin; aqui só montamos o PNG). Fora do KDE, quem chama cai no print comum.
  2) MEXER: no Wayland NENHUM programa consegue mandar teclas para uma janela sem foco
     (é uma proteção do sistema contra programas espiões). Então usamos um "foco
     relâmpago": guarda qual janela estava na frente, traz a janela pedida, age, e
     devolve o foco para a janela antiga — tudo em uma fração de segundo.
  3) COORDENADAS: a IA olha a imagem da janela e diz "clica em 531 327". Nós somamos a
     posição da janela na tela (box) para virar um ponto da tela inteira.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from tony import desktop
from tony.config import load_settings
from tony.errors import TonyError

SYSTEM_PYTHON = "/usr/bin/python3"  # o Python do sistema tem o "gi" (D-Bus); o do .venv não.
HELPER = Path(__file__).with_name("kwin_capture.py")
CAPTURE_TIMEOUT_SECONDS = 20
FOCUS_SETTLE_SECONDS = 0.25  # tempo para o KWin entregar o foco antes de apertar algo.
RESTORE_SETTLE_SECONDS = 0.1  # pausa curta antes de devolver o foco à janela antiga.
SKIP_TITLES = ("launcher",)  # "minecraft" deve achar o jogo, não o launcher.
# Formatos de imagem do Qt (número que o KWin manda) -> como os bytes estão organizados.
QT_FORMATS = {4: "BGRX", 5: "BGRA", 6: "BGRA", 16: "RGBX", 17: "RGBA", 18: "RGBA"}
# Último tamanho visto da área útil de cada janela: evita fotografar a cada clique.
_CLIENT_CACHE: dict[tuple[str, int, int], tuple[int, int]] = {}


# ---------------------------------------------------------------- achar janelas (kdotool)
def _out(args: list[str]) -> str | None:
    if not shutil.which(args[0]):
        return None
    try:
        done = subprocess.run(args, capture_output=True, text=True, timeout=5, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() or None


def _frame(wid: str) -> tuple[int, int, int, int] | None:
    """(x, y, largura, altura) da janela INTEIRA (com barra de título)."""
    geo = _out(["kdotool", "getwindowgeometry", wid]) or ""
    pos = re.search(r"Position:\s*(-?\d+),\s*(-?\d+)", geo)
    size = re.search(r"Geometry:\s*(\d+)x(\d+)", geo)
    if not (pos and size):
        return None
    return int(pos.group(1)), int(pos.group(2)), int(size.group(1)), int(size.group(2))


def find_window(name: str) -> tuple[str, tuple[int, int, int, int]]:
    """Id e moldura da janela cujo título contém `name` (pula launchers)."""
    for wid in (_out(["kdotool", "search", "--name", name]) or "").split():
        title = (_out(["kdotool", "getwindowname", wid]) or "").lower()
        frame = _frame(wid)
        if frame and not any(skip in title for skip in SKIP_TITLES):
            return wid, frame
    raise TonyError(f"Não achei a janela '{name}'.", "O programa está aberto? Confira o nome no título da janela.")


def client_box(frame: tuple[int, int, int, int], width: int, height: int) -> list[int]:
    """Onde fica na TELA a área útil (sem moldura) de largura x altura dentro da moldura.

    Bordas laterais e de baixo têm a mesma espessura; o que sobra em cima é a barra de título.
    """
    x, y, frame_w, frame_h = frame
    border = max(0, (frame_w - width) // 2)
    return [x + border, y + max(0, frame_h - height - border), width, height]


# ---------------------------------------------------------------- VER (KWin)
def _raw_to_png(raw: Path, meta: dict[str, int], out: str) -> None:
    from PIL import Image

    mode = QT_FORMATS.get(meta.get("format", 0))
    if mode is None:
        raise TonyError(f"Formato de imagem do KWin desconhecido ({meta.get('format')}).", "Use o print comum.")
    size = (meta["width"], meta["height"])
    Image.frombuffer("RGBA", size, raw.read_bytes(), "raw", mode, meta["stride"], 1).convert("RGB").save(out)


def capture(name: str, path: str | None = None) -> dict[str, Any]:
    """Print SÓ da janela `name`, mesmo coberta. {"screenshot", "box" [x, y, w, h] na tela}."""
    if not (sys.platform.startswith("linux") and desktop.is_wayland() and Path(SYSTEM_PYTHON).exists()):
        raise TonyError("Print em segundo plano só existe no KDE (Wayland).", "Deixe a janela visível.")
    wid, frame = find_window(name)
    folder = load_settings().screenshots_dir
    folder.mkdir(parents=True, exist_ok=True)
    out = path or str(folder / "window_crop.png")
    raw = Path(out).with_suffix(".raw")
    try:
        done = subprocess.run([SYSTEM_PYTHON, "-I", str(HELPER), wid, str(raw)],
                              capture_output=True, text=True, timeout=CAPTURE_TIMEOUT_SECONDS, check=False)
        meta = json.loads(done.stdout or "{}")
        if done.returncode != 0 or "error" in meta:
            raise TonyError(f"O KWin não fotografou a janela: {meta.get('error', done.stderr.strip())}",
                            "Deixe a janela visível e use o print comum.")
        _raw_to_png(raw, meta, out)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise TonyError(f"Falhou o print em segundo plano: {exc}", "Deixe a janela visível.") from exc
    finally:
        raw.unlink(missing_ok=True)  # nunca acumula arquivos crus.
    _CLIENT_CACHE[(wid, frame[2], frame[3])] = (meta["width"], meta["height"])
    return {"screenshot": out, "box": client_box(frame, meta["width"], meta["height"]),
            "method": "kwin-segundo-plano"}


def _screen_point(name: str, x: int, y: int) -> tuple[int, int]:
    """Ponto (x, y) da imagem da janela -> ponto da tela inteira."""
    wid, frame = find_window(name)
    size = _CLIENT_CACHE.get((wid, frame[2], frame[3]))
    if size is None:  # ainda não sabemos o tamanho da área útil: fotografa uma vez e apaga.
        shot = capture(name)
        Path(shot["screenshot"]).unlink(missing_ok=True)
        size = (shot["box"][2], shot["box"][3])
    box = client_box(frame, *size)
    if not (0 <= x < box[2] and 0 <= y < box[3]):
        raise TonyError(f"O ponto ({x}, {y}) está fora da janela ({box[2]}x{box[3]}).",
                        "Use a posição na imagem da janela (o print dela).")
    return box[0] + x, box[1] + y


# ---------------------------------------------------------------- MEXER (foco relâmpago)
@contextmanager
def focused(name: str) -> Iterator[str]:
    """Traz a janela `name` para a frente só durante o bloco `with`; depois devolve o foco.

    Exemplo:  with focused("minecraft"):  desktop.press_keys(["esc"])
    """
    wid, _ = find_window(name)
    before = (_out(["kdotool", "getactivewindow"]) or "").split()
    previous = before[0] if before else None
    if previous != wid:
        _out(["kdotool", "windowactivate", wid])
        time.sleep(FOCUS_SETTLE_SECONDS)
    try:
        yield wid
    finally:
        if previous and previous != wid:  # devolve o foco para quem estava na frente.
            time.sleep(RESTORE_SETTLE_SECONDS)
            _out(["kdotool", "windowactivate", previous])


def window_click(name: str, x: int, y: int, button: str = "left") -> dict[str, Any]:
    point = _screen_point(name, x, y)
    with focused(name):
        result = desktop.mouse_click(point[0], point[1], button)
    return {**result, "window": name, "in_window": [x, y], "focus_restored": True}


def window_keys(name: str, keys: list[str]) -> dict[str, Any]:
    with focused(name):
        result = desktop.press_keys(keys)
    return {**result, "window": name, "focus_restored": True}


def window_type(name: str, text: str) -> dict[str, Any]:
    with focused(name):
        result = desktop.type_text(text)
    return {**result, "window": name, "focus_restored": True}
