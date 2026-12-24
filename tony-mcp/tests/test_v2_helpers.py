from PIL import Image

from tony_mcp import clipboard, imaging, window
from tony_mcp.memory import TrajectoryStore, keywords


def test_grid_step_is_round():
    assert imaging.grid_step(1920) in imaging.GRID_STEPS
    assert imaging.grid_step(100) == 10


def test_draw_grid_returns_new_image():
    base = Image.new("RGB", (200, 100), "white")
    out = imaging.draw_grid(base, 0, 0, 1.0)
    assert out is not base and base.getpixel((0, 0)) == (255, 255, 255)
    assert out.size == base.size


def test_resize_and_jpeg():
    small = imaging.resize(Image.new("RGB", (100, 50)), 0.5)
    assert small.size == (50, 25)
    assert imaging.to_jpeg(small)[:2] == b"\xff\xd8"


def test_keywords_fold_accents_and_drop_stopwords():
    assert keywords("Como abrir a Câmera?") == {"abrir", "camera"}


def test_recall_ranks_and_skips_failures(tmp_path):
    store = TrajectoryStore(tmp_path)
    store.record_lesson("Open the terminal", ["press ctrl alt t"], True)
    store.record_lesson("Open the terminal fast", ["wrong way"], False)
    store.record_lesson("Search the web in the browser", ["ctrl l"], True, notes="terminal not needed")
    found = store.recall("open terminal")
    assert [item["task_summary"] for item in found] == ["Open the terminal", "Search the web in the browser"]
    assert found[0]["score"] > found[1]["score"]
    assert len(store.recall("open terminal", include_failures=True)) == 3
    assert store.recall("the a of") == []


def test_clipboard_falls_back_to_native_tool(monkeypatch):
    monkeypatch.setattr(clipboard, "_pyperclip", lambda text: False)
    def only_wl_copy(name):
        return "/usr/bin/wl-copy" if name == "wl-copy" else None

    monkeypatch.setattr(clipboard.shutil, "which", only_wl_copy)
    runs = []
    monkeypatch.setattr(clipboard.subprocess, "run", lambda cmd, **kw: runs.append((cmd, kw["input"])))
    assert clipboard.set_text("ação") == "wl-copy"
    assert runs == [(["wl-copy"], "ação")]


def test_clipboard_error_when_nothing_works(monkeypatch):
    monkeypatch.setattr(clipboard, "_pyperclip", lambda text: False)
    monkeypatch.setattr(clipboard.shutil, "which", lambda name: None)
    try:
        clipboard.set_text("x")
    except clipboard.ClipboardError:
        return
    raise AssertionError("expected ClipboardError")


def test_window_parses_dotool_output(monkeypatch):
    outputs = {
        "getactivewindow": "123",
        "getwindowname": "Editor - VS Code",
        "getwindowgeometry": "Window 123\n  Position: 10,20\n  Geometry: 800x600",
    }
    monkeypatch.setattr(window.shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(window, "_run", lambda cmd: outputs[cmd[1]])
    assert window._from_dotool("kdotool") == {
        "title": "Editor - VS Code", "method": "kdotool", "x": 10, "y": 20, "width": 800, "height": 600,
    }
