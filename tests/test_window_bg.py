"""Janela em segundo plano: print pelo KWin, foco relâmpago e frases "... na janela do X"."""

import json
import subprocess
from pathlib import Path

import pytest

from tony import window_bg
from tony.errors import TonyError
from tony.parser import parse

FRAME = (533, 332, 854, 508)  # moldura do Minecraft: 28 px de barra de título, sem bordas.


def _kinds(text):
    return [(a.kind, a.params) for a in parse(text)]


# ---------------------------------------------------------------- frases
@pytest.mark.parametrize("text, expected", [
    ("clica em 531 327 na janela do minecraft",
     [("window_click", {"name": "minecraft", "x": 531, "y": 327, "button": "left"})]),
    ("aperta esc na janela do Minecraft", [("window_keys", {"name": "Minecraft", "keys": ["escape"]})]),
    ("digita /time set day na janela do minecraft",
     [("window_type", {"name": "minecraft", "text": "/time set day"})]),
])
def test_window_phrases(text, expected):
    assert _kinds(text) == expected


def test_window_suffix_leaves_other_phrases_alone():
    assert _kinds("tira um print da janela do minecraft")[0][0] == "game_shot"
    assert _kinds("aperta ctrl+c na janela ativa")[0][0] == "press_keys"
    assert _kinds("clica em Entrar")[0][0] == "click_text"


# ---------------------------------------------------------------- coordenadas
def test_client_box_skips_title_bar():
    assert window_bg.client_box(FRAME, 854, 480) == [533, 360, 854, 480]
    assert window_bg.client_box((100, 50, 820, 640), 800, 600) == [110, 80, 800, 600]  # bordas de 10 px


class FakeKdotool:
    """Simula o kdotool: uma janela 'Minecraft' e um terminal que estava na frente."""

    def __init__(self):
        self.active = "term"
        self.calls = []

    def __call__(self, args):
        self.calls.append(args[1:])
        cmd = args[1]
        if cmd == "search":
            return "mc"
        if cmd == "getwindowname":
            return "Minecraft 26.4 - Singleplayer"
        if cmd == "getwindowgeometry":
            return "Window mc\n  Position: 533,332\n  Geometry: 854x508"
        if cmd == "getactivewindow":
            return self.active
        if cmd == "windowactivate":
            self.active = args[2]
        return None


@pytest.fixture
def kdo(monkeypatch):
    fake = FakeKdotool()
    monkeypatch.setattr(window_bg, "_out", fake)
    monkeypatch.setattr(window_bg.time, "sleep", lambda _s: None)
    window_bg._CLIENT_CACHE.clear()
    window_bg._CLIENT_CACHE[("mc", 854, 508)] = (854, 480)
    return fake


def test_window_click_converts_and_restores_focus(kdo, monkeypatch):
    clicks = []

    def click(x, y, button="left"):
        clicks.append((x, y, button, kdo.active))
        return {"clicked": [x, y]}

    monkeypatch.setattr(window_bg.desktop, "mouse_click", click)
    result = window_bg.window_click("minecraft", 531, 327)
    assert clicks == [(1064, 687, "left", "mc")]  # clicou com o jogo na frente...
    assert kdo.active == "term" and result["focus_restored"]  # ...e devolveu o foco ao terminal.


def test_window_click_refuses_point_outside(kdo):
    with pytest.raises(TonyError, match="fora da janela"):
        window_bg.window_click("minecraft", 900, 10)


def test_window_keys_restores_focus_even_on_error(kdo, monkeypatch):
    def boom(_keys):
        raise TonyError("teclado bloqueado")

    monkeypatch.setattr(window_bg.desktop, "press_keys", boom)
    with pytest.raises(TonyError):
        window_bg.window_keys("minecraft", ["escape"])
    assert kdo.active == "term"


def test_window_not_found(monkeypatch):
    monkeypatch.setattr(window_bg, "_out", lambda args: None)
    with pytest.raises(TonyError, match="Não achei a janela"):
        window_bg.find_window("photoshop")


# ---------------------------------------------------------------- print pelo KWin
def test_capture_builds_png_and_removes_raw(kdo, monkeypatch, tmp_path):
    monkeypatch.setattr(window_bg.desktop, "is_wayland", lambda: True)
    monkeypatch.setattr(window_bg, "SYSTEM_PYTHON", "/bin/sh")  # existe em qualquer Linux

    def fake_run(args, **_kw):
        width, height = 4, 2
        Path(args[-1]).write_bytes(bytes([255, 0, 0, 255]) * width * height)  # RGBA vermelho
        meta = {"width": width, "height": height, "stride": width * 4, "format": 18}
        return subprocess.CompletedProcess(args, 0, json.dumps(meta), "")

    monkeypatch.setattr(window_bg.subprocess, "run", fake_run)
    out = tmp_path / "shot.png"
    result = window_bg.capture("minecraft", str(out))
    from PIL import Image

    assert Image.open(out).getpixel((0, 0)) == (255, 0, 0)
    assert not out.with_suffix(".raw").exists()
    assert result["box"][:2] == [533 + 425, 332 + 506 - 425]  # janela minúscula: bordas calculadas


def test_capture_reports_kwin_error(kdo, monkeypatch, tmp_path):
    monkeypatch.setattr(window_bg.desktop, "is_wayland", lambda: True)
    monkeypatch.setattr(window_bg, "SYSTEM_PYTHON", "/bin/sh")
    monkeypatch.setattr(window_bg.subprocess, "run", lambda args, **_kw: subprocess.CompletedProcess(
        args, 1, json.dumps({"error": "acesso negado"}), ""))
    with pytest.raises(TonyError, match="acesso negado"):
        window_bg.capture("minecraft", str(tmp_path / "x.png"))
