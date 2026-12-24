import pytest

from tony_mcp import ocr, server, tools_text
from tony_mcp.ocr import Word


def _line(key, *texts, top=10):
    words, left = [], 0
    for text in texts:
        words.append(Word(text, left, top, 10 * len(text), 12, 90.0, key))
        left += 10 * len(text) + 5
    return words


class FakeGui:
    KEYBOARD_KEYS = ("enter",)

    def __init__(self):
        self.calls = []
        self.cursor = (0, 0)

    def size(self):
        return (1920, 1080)

    def position(self):
        return self.cursor

    def click(self, x=None, y=None, **kwargs):
        self.calls.append(("click", (x, y)))
        self.cursor = (x, y)


def test_fold_ignores_case_accents_and_spaces():
    assert ocr.fold("  Ação  RÁPIDA ") == "acao rapida"


def test_tightest_match_first():
    paragraph = _line((1, 1, 1), "Clique", "em", "Salvar", "para", "guardar", "tudo")
    button = _line((2, 1, 1), "Salvar", top=50)
    found = ocr.find_in_lines("salvar", ocr.group_lines(paragraph + button))
    assert [m["line"] for m in found] == ["Salvar", "Clique em Salvar para guardar tudo"]


def test_multiword_match_box_spans_words():
    lines = ocr.group_lines(_line((1, 1, 1), "Criar", "novo", "mundo"))
    match = ocr.find_in_lines("novo mundo", lines)[0]
    assert match["text"] == "novo mundo"
    assert match["box"][0] == 55  # starts at "novo"


def test_to_screen_divides_by_scale_and_adds_origin():
    match = {"box": [200, 100, 40, 20]}
    screen = ocr.to_screen(match, 1920, 0, 2.0)
    assert screen["box"] == [2020, 50, 20, 10]
    assert (screen["x"], screen["y"]) == (2030, 55)
    assert match["box"] == [200, 100, 40, 20]  # original untouched


def test_no_match_and_empty_query():
    lines = ocr.group_lines(_line((1, 1, 1), "Abrir"))
    assert ocr.find_in_lines("fechar", lines) == []
    assert ocr.find_in_lines("   ", lines) == []


@pytest.fixture()
def fake_gui(monkeypatch, tmp_path):
    fake = FakeGui()
    monkeypatch.setattr(server, "_GUI", fake)
    monkeypatch.setattr(server, "STORE", server.TrajectoryStore(tmp_path))
    return fake


def test_click_text_clicks_center_of_best_match(fake_gui, monkeypatch):
    found = [{"text": "Salvar", "x": 300, "y": 200}]
    monkeypatch.setattr(tools_text, "_matches", lambda text, mon, region=None: found)
    result = server.click_text("salvar")
    assert result["ok"] is True
    assert fake_gui.calls == [("click", (300, 200))]


def test_click_text_not_found_does_not_click(fake_gui, monkeypatch):
    monkeypatch.setattr(tools_text, "_matches", lambda text, mon, region=None: [])
    result = server.click_text("inexistente")
    assert result["ok"] is False and "hint" in result
    assert fake_gui.calls == []


def test_find_text_reports_matches(fake_gui, monkeypatch):
    found = [{"text": "OK", "x": 1, "y": 2}]
    monkeypatch.setattr(tools_text, "_matches", lambda text, mon, region=None: found)
    assert server.find_text("ok")["found"] == 1


def test_missing_tesseract_gives_install_hint(monkeypatch):
    import builtins

    real_import = builtins.__import__

    def no_tesseract(name, *args, **kwargs):
        if name == "pytesseract":
            raise ImportError("missing")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_tesseract)
    with pytest.raises(ocr.OcrUnavailable, match="tesseract"):
        ocr.read_words(None)


# ---------------------------------------------------------------- list_elements (accessibility tree)
def test_filter_elements_exact_name_first():
    from tony_mcp import a11y

    items = [a11y.element("Salvar como...", "menu item", 0, 0, 10, 10),
             a11y.element("Salvar", "push button", 100, 50, 40, 20)]
    found = a11y.filter_elements(items, "salvar", 5)
    assert [e["name"] for e in found] == ["Salvar", "Salvar como..."]
    assert (found[0]["x"], found[0]["y"]) == (120, 60)


def test_to_screen_shifts_by_window_frame_minus_title_bar():
    from tony_mcp import a11y

    items = [a11y.element("Arquivo", "menu item", 0, 0, 68, 30)]
    frame = {"x": 480, "y": 0, "width": 960, "height": 1154}  # compositor rect, 28px title bar
    moved = a11y.to_screen(items, [0, 0, 960, 1126], frame)
    assert moved[0]["box"] == [480, 28, 68, 30] and (moved[0]["x"], moved[0]["y"]) == (514, 43)
    assert items[0]["box"] == [0, 0, 68, 30]  # original untouched


def test_fix_wayland_only_when_window_reports_origin(monkeypatch):
    from tony_mcp import a11y, window

    monkeypatch.setattr(a11y, "_is_wayland", lambda: True)
    monkeypatch.setattr(window, "active_window",
                        lambda: {"x": 640, "y": 323, "width": 640, "height": 538})
    items = [a11y.element("Ok", "push button", 10, 10, 20, 20)]
    shifted = a11y._fix_wayland({"elements": items, "window": [0, 0, 640, 508]})
    assert shifted[0]["box"][:2] == [650, 363]
    real_coords = a11y._fix_wayland({"elements": items, "window": [640, 353, 640, 508]})
    assert real_coords == items  # X11 / already-absolute boxes are left alone
    assert a11y._fix_wayland({"elements": items, "window": None}) == items


def test_list_elements_reports_disabled_tree(fake_gui, monkeypatch):
    from tony_mcp import a11y

    monkeypatch.setattr(a11y, "list_elements", lambda: [])
    result = server.list_elements()
    assert result["ok"] is False and "Accessibility" in result["hint"]


def test_list_elements_unavailable_backend(fake_gui, monkeypatch):
    from tony_mcp import a11y

    def missing():
        raise a11y.A11yUnavailable("no backend")

    monkeypatch.setattr(a11y, "list_elements", missing)
    assert server.list_elements()["error"] == "no backend"


# ---------------------------------------------------------------- faster OCR + wait_for_text
class FakeTess:
    """Returns one word per band, placed at the band's very top (inside the overlap)."""

    class Output:
        DICT = "dict"

    def __init__(self):
        self.calls = 0

    def image_to_data(self, image, lang, output_type):
        self.calls += 1
        return {"text": ["Palavra"], "conf": ["90"], "block_num": [1], "par_num": [1], "line_num": [1],
                "left": [5], "top": [60], "width": [40], "height": [10]}


def test_bands_keep_each_word_once(monkeypatch):
    from PIL import Image

    tess = FakeTess()
    monkeypatch.setattr(ocr, "_tesseract", lambda: tess)
    monkeypatch.setattr(ocr, "languages", lambda t: "eng")
    words = ocr.read_words(Image.new("RGB", (100, 400)), bands=4)
    assert tess.calls == 4
    tops = sorted(w.top for w in words)
    assert len(tops) == len(set(tops))  # no duplicates from the overlapping crops
    assert all(w.line_key[0] in range(4) for w in words)


def test_crop_region_returns_screen_origin():
    from PIL import Image

    image, ox, oy = tools_text._crop(Image.new("RGB", (1920, 1080)), {"left": 0, "top": 0},
                                     [100, 200, 300, 150])
    assert image.size == (300, 150) and (ox, oy) == (100, 200)
    with pytest.raises(ValueError, match="outside"):
        tools_text._crop(Image.new("RGB", (100, 100)), {"left": 0, "top": 0}, [500, 500, 10, 10])


def test_same_screen_is_read_once(monkeypatch):
    from PIL import Image

    calls = []
    monkeypatch.setattr(ocr, "read_words", lambda image, bands=None: calls.append(1) or [])
    tools_text._CACHE.update(key=None, lines=None)
    image = Image.new("RGB", (50, 50))
    tools_text._lines(image, 1.0)
    tools_text._lines(image, 1.0)
    assert len(calls) == 1


def test_wait_for_text_returns_when_text_appears(fake_gui, monkeypatch):
    results = iter([[], [], [{"text": "Pronto", "x": 1, "y": 2}]])
    monkeypatch.setattr(tools_text, "_matches", lambda text, mon, region=None: next(results))
    monkeypatch.setattr(tools_text.time, "sleep", lambda s: None)
    result = server.wait_for_text("pronto", timeout=5)
    assert result["ok"] is True and result["matches"][0]["text"] == "Pronto"


def test_wait_for_text_times_out(fake_gui, monkeypatch):
    monkeypatch.setattr(tools_text, "_matches", lambda text, mon, region=None: [])
    result = server.wait_for_text("nunca", timeout=0)
    assert result["ok"] is False and "did not appear" in result["hint"]


def test_wait_for_text_gone(fake_gui, monkeypatch):
    monkeypatch.setattr(tools_text, "_matches", lambda text, mon, region=None: [])
    assert server.wait_for_text("Carregando", timeout=1, gone=True)["ok"] is True


# ---------------------------------------------------------------- do_steps (batch)
def _fake_tools(monkeypatch, outcomes):
    from tony_mcp import tools_batch

    calls = []

    def make(name):
        def tool(**kwargs):
            calls.append((name, kwargs))
            return outcomes.get(name, {"ok": True})
        return tool

    names = ("press_key", "paste_text", "click_text", "wait_seconds")
    monkeypatch.setattr(tools_batch, "allowed_tools", lambda: {n: make(n) for n in names})
    return calls


def test_do_steps_runs_in_order(fake_gui, monkeypatch):
    calls = _fake_tools(monkeypatch, {})
    result = server.do_steps([
        {"tool": "press_key", "args": {"keys": ["ctrl", "l"]}},
        {"tool": "paste_text", "args": {"text": "x"}},
    ])
    assert result["ok"] and result["completed"] == 2
    assert [c[0] for c in calls] == ["press_key", "paste_text"]


def test_do_steps_stops_at_first_failure(fake_gui, monkeypatch):
    calls = _fake_tools(monkeypatch, {"click_text": {"ok": False, "hint": "not found"}})
    result = server.do_steps([
        {"tool": "click_text", "args": {"text": "Salvar"}},
        {"tool": "press_key", "args": {"keys": ["enter"]}},
    ])
    assert result["ok"] is False and result["failed_step"] == 1
    assert [c[0] for c in calls] == ["click_text"]  # enter was never pressed


def test_do_steps_refuses_terminal_before_acting(fake_gui, monkeypatch):
    calls = _fake_tools(monkeypatch, {})
    with pytest.raises(server.ToolError, match="must be one of"):
        server.do_steps([{"tool": "press_key", "args": {"keys": ["a"]}},
                         {"tool": "run_terminal_command", "args": {"command": "ls"}}])
    assert calls == []  # validation happens before the first action


def test_do_steps_limits(fake_gui):
    with pytest.raises(server.ToolError, match="at most 20"):
        server.do_steps([{"tool": "wait_seconds", "args": {"seconds": 0}}] * 21)


def test_real_allowed_tools_never_include_terminal_or_lessons():
    from tony_mcp import tools_batch

    names = set(tools_batch.allowed_tools())
    assert not names & {"run_terminal_command", "record_skill_lesson", "suggest_lesson"}
