import pytest

from tony_mcp import server, uinput_backend


class FakeDevices(uinput_backend.UinputGui):
    """UinputGui that records events instead of writing to /dev/uinput."""

    def __init__(self, position=(500, 500)):
        self.pasted = []
        super().__init__((1920, 1080), self.pasted.append)
        self.events = []
        self._fake_position = position
        self._wtype_ok = False     # estes testes exercitam o caminho /dev/uinput, não o wtype
        self._native_ok = False    # nem o nativo do Wayland

    def _pointer_fd(self):
        return 1

    def _keyboard_fd(self):
        return 2

    def _emit(self, fd, events):
        self.events.append((fd, events))

    def position(self):
        return self._fake_position


def test_move_maps_pixels_to_absolute_range():
    gui = FakeDevices()
    gui.moveTo(1919, 0)
    fd, events = gui.events[-1]
    assert fd == 1
    ev_abs = uinput_backend.EV_ABS
    assert events == [(ev_abs, uinput_backend.ABS_X, 65535), (ev_abs, uinput_backend.ABS_Y, 0)]


def test_double_click_presses_and_releases_twice():
    gui = FakeDevices()
    gui.click(10, 10, button="right", clicks=2, interval=0)
    buttons = [ev for _fd, evs in gui.events for ev in evs if ev[0] == uinput_backend.EV_KEY]
    assert buttons == [(1, 0x111, 1), (1, 0x111, 0)] * 2


def test_hotkey_releases_in_reverse_order():
    gui = FakeDevices()
    gui.hotkey("ctrl", "shift", "t")
    codes = [evs[0][1:] for _fd, evs in gui.events]
    assert codes == [(29, 1), (42, 1), (20, 1), (20, 0), (42, 0), (29, 0)]


def test_write_pastes_instead_of_typing():
    gui = FakeDevices()
    gui.write("ação ç")
    assert gui.pasted == ["ação ç"]
    assert [evs[0][1] for _fd, evs in gui.events][:2] == [29, 47]  # ctrl, v


def test_failsafe_in_corner():
    gui = FakeDevices(position=(0, 0))
    with pytest.raises(uinput_backend.FailSafeException):
        gui.moveTo(10, 10)


def test_unknown_key_is_rejected():
    with pytest.raises(ValueError):
        FakeDevices().hotkey("banana")


def test_scroll_uses_wheel():
    gui = FakeDevices()
    gui.scroll(-3)
    assert gui.events[-1] == (2, [(uinput_backend.EV_REL, uinput_backend.REL_WHEEL, -3)])


def test_wtype_hotkey_builds_command(monkeypatch):
    # Com o /dev/uinput bloqueado, um atalho vai pelo wtype (-M segura o modificador, -k toca, -m solta)
    # e NADA é emitido no /dev/uinput.
    calls = []
    monkeypatch.setattr(uinput_backend, "_run_wtype", lambda args: calls.append(args) or True)
    gui = FakeDevices()
    gui._wtype_ok = True
    gui._kbd_blocked = True  # finge que o teste do Caps Lock acusou bloqueio
    gui.hotkey("ctrl", "c")
    assert calls == [["wtype", "-M", "ctrl", "-k", "c", "-m", "ctrl"]]
    assert gui.events == []  # nenhum evento HID


def test_wtype_write_types_directly(monkeypatch):
    # Bloqueado, write() digita pelo wtype (mantém acentos) em vez de colar pela área de transferência.
    calls = []
    monkeypatch.setattr(uinput_backend, "_run_wtype", lambda args: calls.append(args) or True)
    gui = FakeDevices()
    gui._wtype_ok = True
    gui._kbd_blocked = True
    gui.write("ação ç")
    assert calls == [["wtype", "--", "ação ç"]]
    assert gui.pasted == []  # não caiu no colar


def test_wtype_unmappable_key_falls_back_to_uinput(monkeypatch):
    # Tecla sem nome XKB conhecido (ex.: ";"): o wtype devolve False e o atalho volta ao /dev/uinput.
    monkeypatch.setattr(uinput_backend, "_run_wtype", lambda args: pytest.fail("não deveria chamar o wtype"))
    gui = FakeDevices()
    gui._wtype_ok = True
    gui._kbd_blocked = True
    gui.hotkey("ctrl", ";")
    codes = [evs[0][1:] for _fd, evs in gui.events]
    assert codes == [(29, 1), (39, 1), (39, 0), (29, 0)]  # ctrl, ';' pelo uinput


def test_native_hotkey_routes_to_wl_input(monkeypatch):
    # Bloqueado, com nativo disponível: o atalho vai pelo wl_input (não-HID), sem tocar o /dev/uinput.
    calls = []
    monkeypatch.setattr(uinput_backend.wl_input, "hotkey", lambda names: calls.append(names) or True)
    gui = FakeDevices()
    gui._native_ok = True
    gui._kbd_blocked = True
    gui.hotkey("ctrl", "c")
    assert calls == [["ctrl", "c"]]
    assert gui.events == []  # nada de evento HID


def test_native_click_routes_to_wl_input(monkeypatch):
    # Bloqueado, com mouse nativo (fake_input): o clique vai pelo wl_input, sem /dev/uinput.
    moves, buttons = [], []
    monkeypatch.setattr(uinput_backend.wl_input, "supports_mouse", lambda: True)
    monkeypatch.setattr(uinput_backend.wl_input, "move_abs", lambda x, y: moves.append((x, y)) or True)
    monkeypatch.setattr(uinput_backend.wl_input, "button",
                        lambda name, down: buttons.append((name, down)) or True)
    gui = FakeDevices()
    gui._native_ok = True
    gui._kbd_blocked = True
    gui.click(10, 20, button="left")
    assert moves == [(10, 20)]
    assert buttons == [("left", True), ("left", False)]
    assert gui.events == []


def test_backend_choice(monkeypatch):
    monkeypatch.setenv(server.ENV_INPUT, "auto")
    monkeypatch.setattr(uinput_backend, "is_wayland", lambda: True)
    monkeypatch.setattr(uinput_backend, "available", lambda: True)
    assert server.input_backend_name() == "uinput"
    monkeypatch.setattr(uinput_backend, "available", lambda: False)
    assert server.input_backend_name() == "pyautogui"
    monkeypatch.setenv(server.ENV_INPUT, "uinput")
    assert server.input_backend_name() == "uinput"
