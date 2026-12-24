"""Visão da tela: print + OCR com a posição de cada linha, achar/clicar texto, esperar texto aparecer.

Serve para qualquer programa (jogo, editor de foto/vídeo, instalador): a IA (ou uma rotina do Tony)
olha a tela, acha o botão pelo texto e clica — com conferência e alternativas.
"""

from __future__ import annotations

import difflib
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from tony import desktop
from tony.config import load_settings
from tony.errors import TonyError
from tony.log import get_logger
from tony.textutil import fold

LOG = get_logger("screen")
# OCR = ler texto de uma imagem (tesseract). Janelas pequenas são ampliadas 2x antes: o texto fica mais legível.
OCR_SCALE_SMALL = 2   # janela pequena: amplia para ler fontes miúdas
OCR_SCALE_LARGE = 1   # janela grande (jogo em tela cheia): não amplia -> OCR ~4x mais rápido
LARGE_WIDTH = 1100
# Palavras com confiança abaixo de 40% são descartadas (geralmente são lixo do OCR).
MIN_CONFIDENCE = 40
# Semelhança mínima para "achar" um texto mesmo com pequenos erros de leitura (0.72 = 72%).
MATCH_CUTOFF = 0.72
MENU_READ_TRIES = 4       # relê alguns quadros: o OCR de fonte de jogo varia entre quadros
MENU_RETRY_SLEEP = 0.35   # espera curta entre releituras (rápido; o quadro muda o bastante)
MENU_SCALE = 2            # amplia o menu em tela cheia para ler a fonte estilizada
POINTER_TOLERANCE_PX = 4
POINTER_MAX_TRIES = 80
POINTER_STEP_PX = 60  # passo máximo por vez: movimentos pequenos são ~1:1 (a aceleração distorce os grandes)
POINTER_SETTLE_SECONDS = 0.08  # dá tempo de o cursor assentar antes de reler (0.05 lia posição velha)
FAST_SETTLE_SECONDS = 0.03  # ponteiro absoluto é instantâneo; só um respiro para o clique seguinte
WAIT_POLL_SECONDS = 1.5
_LANGS: str | None = None


# Usa português+inglês se o pacote de português do tesseract estiver instalado.
def ocr_langs() -> str:
    """'por+eng' se o português estiver instalado no tesseract; senão 'eng' (antes quebrava o OCR)."""
    global _LANGS
    if _LANGS is None:
        try:
            import pytesseract

            available = set(pytesseract.get_languages(config=""))
        except Exception:  # noqa: BLE001 — sem tesseract, quem chamar recebe o erro do OCR
            available = {"eng"}
        _LANGS = "+".join(lang for lang in ("por", "eng") if lang in available) or "eng"
    return _LANGS


def _pytesseract():
    try:
        import pytesseract
        from PIL import Image
    except ImportError as exc:
        raise TonyError("OCR não instalado.", "Rode `tony doctor --fix` e instale o tesseract-ocr.") from exc
    return pytesseract, Image


def image_text(path: str | Path) -> str:
    pytesseract, image_cls = _pytesseract()
    with image_cls.open(path) as image:
        return pytesseract.image_to_string(image, lang=ocr_langs())


# Retângulo da janela da frente, para ler só ela (mais rápido e sem pegar outras janelas).
def active_window_box() -> tuple[int, int, int, int] | None:
    """Retângulo (left, top, right, bottom) da janela em primeiro plano, via kdotool (KDE Wayland)."""
    wid = _run_out(["kdotool", "getactivewindow"])
    if not wid:
        return None
    geo = _run_out(["kdotool", "getwindowgeometry", wid.split()[0]])
    if not geo:
        return None
    pos = re.search(r"Position:\s*(-?\d+),\s*(-?\d+)", geo)
    size = re.search(r"Geometry:\s*(\d+)x(\d+)", geo)
    if not (pos and size):
        return None
    x, y, w, h = int(pos.group(1)), int(pos.group(2)), int(size.group(1)), int(size.group(2))
    return (max(0, x), max(0, y), x + w, y + h)


def _run_out(args: list[str]) -> str | None:
    if not shutil.which(args[0]):
        return None
    try:
        out = subprocess.run(args, capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None


def _is_game_window(title: str | None) -> bool:
    """A janela da frente é um jogo conhecido (não uma aba de wiki)? Decide se o OCR amplia o menu."""
    if not title:
        return False
    from tony.game_profiles import profile_by_window

    return profile_by_window(title) is not None


# O tesseract devolve palavra por palavra; aqui juntamos as palavras de cada linha e calculamos o centro.
def _group_lines(data: dict[str, list], offset: tuple[int, int], scale: int = 1) -> list[dict[str, Any]]:
    groups: dict[tuple[int, int, int], list[int]] = {}
    for i, word in enumerate(data["text"]):
        if word.strip() and float(data["conf"][i]) >= MIN_CONFIDENCE:
            groups.setdefault((data["block_num"][i], data["par_num"][i], data["line_num"][i]), []).append(i)
    lines = []
    for idx in groups.values():
        left = min(data["left"][i] for i in idx) // scale
        top = min(data["top"][i] for i in idx) // scale
        right = max(data["left"][i] + data["width"][i] for i in idx) // scale
        bottom = max(data["top"][i] + data["height"][i] for i in idx) // scale
        lines.append({"text": " ".join(data["text"][i] for i in idx), "x": offset[0] + (left + right) // 2,
                      "y": offset[1] + (top + bottom) // 2, "w": right - left, "h": bottom - top})
    lines.sort(key=lambda line: (line["y"], line["x"]))
    return lines


def _lines(path: str | Path, crop: tuple[int, int, int, int] | None,
           scale: int | None = None) -> tuple[list[dict[str, Any]], list[int]]:
    pytesseract, image_cls = _pytesseract()
    with image_cls.open(path) as original:
        size = list(original.size)
        image = original.crop(crop) if crop else original
        if scale is None:
            scale = OCR_SCALE_LARGE if image.width >= LARGE_WIDTH else OCR_SCALE_SMALL
        grey = image.convert("L")
        big = grey.resize((grey.width * scale, grey.height * scale)) if scale != 1 else grey
        data = pytesseract.image_to_data(big, lang=ocr_langs(), output_type=pytesseract.Output.DICT)
    return _group_lines(data, (crop[0], crop[1]) if crop else (0, 0), scale), size


# "o que está escrito na tela": print -> OCR -> lista de linhas com posição. O print é apagado depois.
def scan(keep: bool = True, crop: tuple[int, int, int, int] | None = None, window: bool = False,
         scale: int | None = None) -> dict[str, Any]:
    """Tudo que está escrito na tela, linha a linha, com a posição (centro) de cada linha.

    window=True: lê SÓ a janela em primeiro plano (não o que está atrás) — mais correto e mais rápido.
    scale: força a ampliação do OCR (ex.: menus de jogo em tela cheia, com fonte estilizada).
    """
    from tony.game_input import active_window_title

    if window and crop is None:
        crop = active_window_box()
    if scale is None and window and _is_game_window(active_window_title()):
        scale = MENU_SCALE  # fonte estilizada de jogo em tela cheia: amplia para o OCR ler
    shot = desktop.screenshot(load_settings().screenshots_dir)["screenshot"]
    try:
        lines, size = _lines(shot, crop, scale)
    finally:
        if not keep:
            Path(shot).unlink(missing_ok=True)
    result = {"window": active_window_title(), "size": size, "lines": lines,
              "text": "\n".join(line["text"] for line in lines)[:20000]}
    if keep:
        result["screenshot"] = shot
    return result


# Acha a linha com o texto pedido, tolerando erros pequenos (difflib); prefere a linha mais curta (o botão).
def find(wanted: str, lines: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Linha que contém (ou quase) o texto pedido; prefere a linha mais "justa" (o botão, não o parágrafo)."""
    target = fold(wanted).strip()
    best, best_score = None, 0.0
    for line in lines:
        text = fold(line["text"]).strip()
        if target and target in text:
            score = 1.0 + len(target) / max(len(text), 1)
        else:
            score = difflib.SequenceMatcher(None, target, text).ratio()
        if score > best_score:
            best, best_score = line, score
    return best if best_score >= MATCH_CUTOFF else None


# ---------------------------------------------------------------- mouse com conferência
def _pointer() -> tuple[int, int] | None:
    if not shutil.which("kdotool"):
        return None
    try:
        out = subprocess.run(["kdotool", "getmouselocation"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    parts = dict(p.split(":", 1) for p in out.split() if ":" in p)
    try:
        return int(parts["x"]), int(parts["y"])
    except (KeyError, ValueError):
        return None


_screen_size_cache: tuple[int, int] | None = None


def _screen_size() -> tuple[int, int] | None:
    """Tamanho da tela (px), em cache. Usa xrandr (via XWayland); None se não achar."""
    global _screen_size_cache
    if _screen_size_cache is not None:
        return _screen_size_cache
    if not shutil.which("xrandr"):
        return None
    try:
        out = subprocess.run(["xrandr", "--listmonitors"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r"(\d+)/\d+x(\d+)/\d+", out)  # ex.: 1920/344x1200/215+0+0
    if not m:
        return None
    _screen_size_cache = (int(m.group(1)), int(m.group(2)))
    return _screen_size_cache


# Caminho rápido: o ponteiro absoluto do uinput salta direto para o pixel.
def _fast_move(x: int, y: int) -> dict[str, Any] | None:
    """Caminho rápido: ponteiro absoluto do uinput salta direto no pixel (sem loop nem
    conferência). O dispositivo absoluto mapeia 0..65535 na tela, então acerta ~1px — por
    isso não gastamos ~0,8s chamando o kdotool para conferir a posição."""
    from tony import uinput

    size = _screen_size()
    if size is None or not uinput.available():
        return None
    try:
        uinput.move_abs(x, y, size[0], size[1])
    except OSError:
        return None
    time.sleep(FAST_SETTLE_SECONDS)
    return {"moved": [x, y], "tries": 1, "method": "uinput-abs"}


def _named_window_box(name: str, skip: tuple[str, ...] = ("launcher",)) -> tuple[int, int, int, int] | None:
    """Caixa (x, y, largura, altura) da janela cujo título contém `name`, via kdotool.
    Pula títulos que contenham algum termo de `skip` (padrão: "launcher", para pegar o jogo e
    não o launcher). Serve para qualquer programa, não só jogos."""
    out = _run_out(["kdotool", "search", "--name", name])
    if not out:
        return None
    for wid in out.split():
        title = (_run_out(["kdotool", "getwindowname", wid]) or "").lower()
        if any(s in title for s in skip):
            continue
        geo = _run_out(["kdotool", "getwindowgeometry", wid])
        if not geo:
            continue
        pos = re.search(r"Position:\s*(-?\d+),\s*(-?\d+)", geo)
        size = re.search(r"Geometry:\s*(\d+)x(\d+)", geo)
        if pos and size:
            return (max(0, int(pos.group(1))), max(0, int(pos.group(2))), int(size.group(1)), int(size.group(2)))
    return None


# Print recortado só na janela de um programa (ou na janela ativa).
def window_shot(name: str | None = None, path: str | None = None) -> dict[str, Any]:
    """Recorta a janela de UM programa qualquer (por nome) ou a janela ativa (name=None), para a
    IA enxergar sem o fundo do desktop. Vale para jogo, editor de foto/vídeo, navegador — qualquer
    programa. Tira o print cheio, recorta pela geometria e apaga o print cheio (sem acúmulo).
    Retorna {"screenshot": caminho, "box": [x, y, w, h]}."""
    if name:
        # 1º tenta o print em segundo plano do KWin (vale mesmo com a janela coberta por outras).
        from tony import window_bg  # import aqui dentro: window_bg é opcional (só KDE).

        try:
            return window_bg.capture(name, path)
        except TonyError:
            pass  # fora do KDE (ou se o KWin recusar): segue para o print comum abaixo.
        box = _named_window_box(name)
    else:
        active = active_window_box()  # (left, top, right, bottom)
        box = (active[0], active[1], active[2] - active[0], active[3] - active[1]) if active else None
    if box is None:
        raise TonyError(f"Não achei a janela ({name or 'ativa'}).", "O programa está aberto e visível?")
    folder = load_settings().screenshots_dir
    out = path or str(folder / "window_crop.png")
    full = desktop.screenshot(folder)["screenshot"]
    try:
        from PIL import Image

        x, y, w, h = box
        Image.open(full).convert("RGB").crop((x, y, x + w, y + h)).save(out)
    finally:
        Path(full).unlink(missing_ok=True)
    return {"screenshot": out, "box": list(box)}


def game_shot(path: str | None = None, window_name: str = "Minecraft") -> dict[str, Any]:
    """Atalho: recorta a janela do jogo (usa window_shot por baixo)."""
    return window_shot(name=window_name, path=path)


# Plano B no Wayland: mede onde o cursor está, anda em passos pequenos e mede de novo até chegar
# (a aceleração do mouse faz passos grandes errarem). Desiste se o cursor parar de andar.
def move_to(x: int, y: int) -> dict[str, Any]:
    """Leva o mouse até (x, y). No Wayland/KDE confere a posição e corrige (a aceleração engana o ydotool)."""
    from tony.game_input import look

    fast = _fast_move(x, y)
    if fast is not None:
        return fast
    if desktop.is_wayland() and _pointer() is not None:
        stuck = 0
        for attempt in range(POINTER_MAX_TRIES):
            current = _pointer()
            if current is None:
                break
            dx, dy = x - current[0], y - current[1]
            if abs(dx) <= POINTER_TOLERANCE_PX and abs(dy) <= POINTER_TOLERANCE_PX:
                return {"moved": [x, y], "tries": attempt, "method": "ydotool+kdotool"}
            step_x = max(-POINTER_STEP_PX, min(POINTER_STEP_PX, dx))  # passos pequenos convergem; grandes a aceleração distorce
            step_y = max(-POINTER_STEP_PX, min(POINTER_STEP_PX, dy))
            look(step_x, step_y)
            time.sleep(POINTER_SETTLE_SECONDS)
            moved = _pointer()
            stuck = stuck + 1 if moved and abs(moved[0] - current[0]) + abs(moved[1] - current[1]) <= 1 else 0
            if stuck >= 3:  # bateu numa borda ou travou: não adianta insistir
                break
        raise TonyError(f"Não consegui levar o mouse até {x}, {y}.", "Tente de novo ou use as teclas (Tab/Enter).")
    return desktop.mouse_move(x, y)


def click_at(x: int, y: int, button: str = "left") -> dict[str, Any]:
    if not desktop.is_wayland():
        return desktop.mouse_click(x, y, button)
    from tony.game_input import hold

    moved = move_to(x, y)
    hold(["mouse_right" if button == "right" else "mouse_left"], 0)
    return {"clicked": [x, y], "button": button, **moved}


# Lê a tela, acha o texto e clica no centro dele. Tenta as alternativas (ex.: português e inglês).
def click_text(wanted: str, alternatives: tuple[str, ...] = (), window: bool = False,
               tries: int = MENU_READ_TRIES, scale: int | None = None) -> dict[str, Any]:
    """Clica no texto visível na tela; tenta as alternativas (ex.: português/inglês) se não achar.

    Relê alguns quadros (tries) porque o OCR de fonte estilizada varia de um quadro para o outro.
    """
    seen: list[str] = []
    for attempt in range(max(1, tries)):
        screen = scan(keep=False, window=window, scale=scale)
        for option in (wanted, *alternatives):
            line = find(option, screen["lines"])
            if line:
                return {"text": line["text"], "asked": option, **click_at(line["x"], line["y"])}
        seen = [line["text"] for line in screen["lines"]][:40]
        if attempt + 1 < max(1, tries):
            time.sleep(MENU_RETRY_SLEEP)
    raise TonyError(f"Não achei '{wanted}' na tela.", f"Textos visíveis agora: {seen}")


# Lê a tela de tempos em tempos até um dos textos aparecer ou o tempo acabar.
def wait_text(options: tuple[str, ...], timeout: float, window: bool = False,
              scale: int | None = None) -> dict[str, Any] | None:
    """Espera algum dos textos aparecer na tela. Devolve a linha achada ou None ao esgotar o tempo."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        lines = scan(keep=False, window=window, scale=scale)["lines"]
        for option in options:
            line = find(option, lines)
            if line:
                return {**line, "matched": option}
        time.sleep(WAIT_POLL_SECONDS)
    return None
