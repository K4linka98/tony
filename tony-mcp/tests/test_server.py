import json
import os
import sys

import pytest
from PIL import Image

from tony_mcp import server


class FakeGui:
    KEYBOARD_KEYS = ("enter", "ctrl", "c", "alt", "tab", "a")

    def __init__(self):
        self.calls = []

    def size(self):
        return (1920, 1080)

    cursor = (10, 20)

    def position(self):
        return self.cursor

    def moveTo(self, x, y, **kwargs):
        self.calls.append(("moveTo", (x, y), kwargs))
        self.cursor = (x, y)

    def click(self, x=None, y=None, **kwargs):
        self.calls.append(("click", (x, y), kwargs))
        self.cursor = (x, y)

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)

        def record(*args, **kwargs):
            self.calls.append((name, args, kwargs))

        return record


@pytest.fixture()
def fake_gui(monkeypatch, tmp_path):
    fake = FakeGui()
    monkeypatch.setattr(server, "_GUI", fake)
    monkeypatch.setattr(server, "STORE", server.TrajectoryStore(tmp_path))
    return fake


SCREEN = {"left": 0, "top": 0, "width": 400, "height": 200}


@pytest.fixture()
def fake_screen(monkeypatch):
    image = Image.new("RGB", (400, 200), "white")
    monkeypatch.setattr(server, "list_monitors", lambda: [SCREEN, SCREEN])
    monkeypatch.setattr(server, "grab_monitor", lambda index=0: (image, "fake", SCREEN))
    return image


def test_screen_info(fake_gui, fake_screen):
    info = server.get_screen_info()
    assert info["width"] == 1920 and info["cursor_x"] == 10
    assert info["monitors"][1]["index"] == 1


def test_click_validates_coordinates(fake_gui):
    with pytest.raises(server.ToolError, match="outside the screen"):
        server.click_at(5000, 10)
    assert fake_gui.calls == []
    server.click_at(100, 200, button="right", clicks=2)
    assert fake_gui.calls[-1][0] == "click"


def test_press_key_single_and_hotkey(fake_gui):
    server.press_key(["Enter"])
    server.press_key(["ctrl", "c"])
    assert [c[0] for c in fake_gui.calls] == ["press", "hotkey"]
    with pytest.raises(server.ToolError, match="Unknown key"):
        server.press_key(["banana"])


def test_type_text_is_redacted_in_log(fake_gui):
    server.type_text("senha-super-secreta")
    log = server.STORE.actions_path.read_text()
    assert "senha-super-secreta" not in log
    assert "<REDACTED_TEXT: length=19>" in log


def test_failures_are_logged(fake_gui):
    with pytest.raises(server.ToolError):
        server.move_mouse(-1, 0)
    entry = json.loads(server.STORE.actions_path.read_text().splitlines()[-1])
    assert entry["tool"] == "move_mouse" and entry["success"] is False


def test_scroll_requires_both_coordinates(fake_gui):
    with pytest.raises(server.ToolError):
        server.scroll_screen(-3, x=10)
    server.scroll_screen(-3, x=10, y=10)


def test_take_screenshot_resizes_in_memory(fake_gui, fake_screen):
    image, note = server.take_screenshot(0.5)
    assert image.data[:2] == b"\xff\xd8"  # JPEG bytes, nothing written to disk
    assert json.loads(note)["scale"] == 0.5
    with pytest.raises(server.ToolError):
        server.take_screenshot(2.0)


def test_lesson_tools(fake_gui):
    result = server.record_skill_lesson("Abrir o terminal", ["press_key ['ctrl','alt','t']"], True)
    assert result["ok"]
    assert server.list_skill_lessons(5)["lessons"][0]["task_summary"] == "Abrir o terminal"


HEADLESS = sys.platform == "linux" and not {"DISPLAY", "WAYLAND_DISPLAY"}.intersection(os.environ)


@pytest.mark.skipif(HEADLESS, reason="needs a display (CI covers it under xvfb)")
def test_failsafe_enabled_when_gui_loads(monkeypatch):
    monkeypatch.setattr(server, "_GUI", None)
    gui = server.gui()
    assert gui.FAILSAFE is True


def test_failsafe_abort_is_reported(fake_gui, monkeypatch):
    class FailSafeException(Exception):
        pass

    fake_gui.FailSafeException = FailSafeException

    def boom(*args, **kwargs):
        raise FailSafeException("corner")

    fake_gui.moveTo = boom
    with pytest.raises(server.ToolError, match="fail-safe"):
        server.move_mouse(10, 10)


def test_cursor_that_does_not_move_is_reported(fake_gui, monkeypatch):
    monkeypatch.setattr(fake_gui, "moveTo", lambda *a, **k: None, raising=False)
    result = server.move_mouse(500, 500)
    assert result["ok"] is False and "Wayland" in result["warning"]


def test_cursor_that_moves_is_ok(fake_gui):
    assert server.move_mouse(500, 500)["ok"] is True


def test_screenshot_grid_changes_pixels(fake_gui, fake_screen):
    plain, _ = server.take_screenshot(1.0)
    grid, note = server.take_screenshot(1.0, show_grid=True)
    assert plain.data != grid.data
    assert "SCREEN coordinates" in json.loads(note)["coordinates"]


def test_crop_returns_region_with_origin(fake_gui, fake_screen):
    image, note = server.crop_screenshot(100, 50, 40, 20, zoom=2.0)
    decoded = Image.open(__import__("io").BytesIO(image.data))
    assert decoded.size == (80, 40)
    assert json.loads(note)["origin"] == [100, 50]


def test_crop_rejects_region_outside_screen(fake_gui, fake_screen):
    with pytest.raises(server.ToolError, match="leaves the screen"):
        server.crop_screenshot(390, 190, 40, 40)
    with pytest.raises(server.ToolError):
        server.crop_screenshot(0, 0, 2, 2)


def test_active_window(fake_gui, monkeypatch):
    monkeypatch.setattr(server, "active_window", lambda: {"title": "Konsole", "method": "kdotool"})
    assert server.get_active_window() == {"ok": True, "title": "Konsole", "method": "kdotool"}
    monkeypatch.setattr(server, "active_window", lambda: None)
    assert server.get_active_window()["ok"] is False


def test_paste_text_uses_clipboard_and_is_redacted(fake_gui, monkeypatch):
    copied = []
    monkeypatch.setattr(server.clipboard, "set_text", lambda text: copied.append(text) or "fake")
    result = server.paste_text("Olá, ação")
    assert copied == ["Olá, ação"] and result["pasted_length"] == 9
    assert fake_gui.calls[-1][0] == "hotkey"
    assert "ação" not in server.STORE.actions_path.read_text()


def test_wait_seconds_limits(fake_gui, monkeypatch):
    slept = []
    monkeypatch.setattr(server.time, "sleep", slept.append)
    assert server.wait_seconds(1.5)["ok"]
    assert slept == [1.5]
    with pytest.raises(server.ToolError):
        server.wait_seconds(31)


def test_recall_lessons_tool(fake_gui):
    server.record_skill_lesson("Abrir o terminal no Linux", ["press_key ['ctrl','alt','t']"], True)
    server.record_skill_lesson("Pesquisar no navegador", ["press_key ['ctrl','l']"], True)
    result = server.recall_lessons("como abrir o terminal")
    assert result["found"] == 1
    assert result["lessons"][0]["task_summary"] == "Abrir o terminal no Linux"
