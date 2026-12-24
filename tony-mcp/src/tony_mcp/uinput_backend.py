"""Mouse and keyboard for Linux Wayland, through the kernel's /dev/uinput.

pyautogui talks to X11, so on Wayland it only reaches XWayland windows. Here Tony
creates two virtual devices itself (needs write access to /dev/uinput — usually the
``input`` group):

* an ABSOLUTE pointer (like a drawing tablet): the cursor jumps to the exact pixel,
  with no acceleration and no correction loop;
* a keyboard (+ scroll wheel).

``UinputGui`` exposes the small pyautogui-compatible API the server uses
(size, position, moveTo, click, dragTo, scroll, press, hotkey, write), so the server
code is the same for both backends. Text is typed by PASTING (clipboard + Ctrl+V):
key codes depend on the keyboard layout (ABNT2, AZERTY...), pasting never does.
"""

from __future__ import annotations

import os
import shutil
import struct
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from typing import Any

try:
    import fcntl  # Linux/macOS only; this backend is used on Linux Wayland
except ImportError:  # Windows: the module must still import (server imports it everywhere)
    fcntl = None  # type: ignore[assignment]

from tony_mcp import wl_input  # teclado/mouse NATIVO do Wayland (não-HID): passa pelo Kaspersky

# Nomes de tecla do pyautogui -> nomes que o wl_input entende (quando diferem). O resto passa direto.
_WL_NAME = {"ctrlleft": "ctrl", "ctrlright": "ctrl", "shiftleft": "shift", "shiftright": "shift",
            "altleft": "alt", "altright": "alt", "win": "super", "winleft": "super", "winright": "super",
            "cmd": "super", "command": "super", "del": "delete", "pgup": "pageup", "pgdn": "pagedown"}


def _to_wl_names(names: list[str]) -> list[str] | None:
    """Traduz nomes pyautogui para o wl_input; None se algum não tiver equivalente (aí usa outro caminho)."""
    out = []
    for name in names:
        wl_name = _WL_NAME.get(name, name)
        if wl_name not in wl_input.EVDEV_NAME and wl_name not in wl_input.NAME_CODE:
            return None
        out.append(wl_name)
    return out

EV_SYN, EV_KEY, EV_REL, EV_ABS = 0x00, 0x01, 0x02, 0x03
SYN_REPORT, REL_WHEEL, ABS_X, ABS_Y = 0, 0x08, 0x00, 0x01
BUTTONS = {"left": 0x110, "right": 0x111, "middle": 0x112}
UINPUT_PATH = "/dev/uinput"
ABS_MAX = 65535
BUS_VIRTUAL = 0x06
SETTLE_SECONDS = 0.4  # the compositor must notice a new device before its first event
STEP_SECONDS = 0.01
CLICK_GAP = 0.05

UI_DEV_CREATE, UI_DEV_DESTROY = 0x5501, 0x5502
UI_DEV_SETUP, UI_ABS_SETUP = 0x405C5503, 0x401C5504
UI_SET_EVBIT, UI_SET_KEYBIT = 0x40045564, 0x40045565
UI_SET_RELBIT, UI_SET_ABSBIT = 0x40045566, 0x40045567
_EVENT = struct.Struct("llHHi")
_ABS_SETUP = struct.Struct("Hxx6i")

_LETTER_ROWS = ("qwertyuiop", "asdfghjkl", "zxcvbnm")
# pyautogui key names -> Linux evdev key codes (US physical positions; fine for shortcuts).
KEY_CODES: dict[str, int] = {
    "esc": 1, "escape": 1, "backspace": 14, "tab": 15, "enter": 28, "return": 28, "space": 57,
    "ctrl": 29, "ctrlleft": 29, "ctrlright": 97, "shift": 42, "shiftleft": 42, "shiftright": 54,
    "alt": 56, "altleft": 56, "altright": 100, "altgr": 100,
    "win": 125, "winleft": 125, "winright": 126, "super": 125, "command": 125, "cmd": 125,
    "capslock": 58, "delete": 111, "del": 111, "insert": 110, "home": 102, "end": 107,
    "pageup": 104, "pgup": 104, "pagedown": 109, "pgdn": 109,
    "up": 103, "down": 108, "left": 105, "right": 106, "printscreen": 99, "prtsc": 99,
    "minus": 12, "-": 12, "=": 13, "[": 26, "]": 27, ";": 39, "'": 40, ",": 51, ".": 52, "/": 53,
    "volumemute": 113, "volumedown": 114, "volumeup": 115, "playpause": 164,
    "f11": 87, "f12": 88,
    **{f"f{i}": 58 + i for i in range(1, 11)},
    **{ch: 16 + i for i, ch in enumerate(_LETTER_ROWS[0])},
    **{ch: 30 + i for i, ch in enumerate(_LETTER_ROWS[1])},
    **{ch: 44 + i for i, ch in enumerate(_LETTER_ROWS[2])},
    **{str(d): d + 1 for d in range(1, 10)}, "0": 11,
}


class FailSafeException(Exception):
    """The user moved the mouse into a screen corner: abort (same idea as pyautogui)."""


def is_wayland() -> bool:
    return sys.platform.startswith("linux") and (
        os.environ.get("XDG_SESSION_TYPE") == "wayland" or bool(os.environ.get("WAYLAND_DISPLAY"))
    )


def available() -> bool:
    return fcntl is not None and os.path.exists(UINPUT_PATH) and os.access(UINPUT_PATH, os.W_OK)


# --- wtype: non-HID keyboard for Wayland --------------------------------------------------
# wtype speaks the compositor's virtual-keyboard protocol (zwp_virtual_keyboard_v1): it delivers
# keys straight to the focused window, WITHOUT creating a USB keyboard on /dev/uinput. So antivirus
# "BadUSB" protections (Kaspersky, etc.) that drop new virtual USB keyboards do not block it. The
# mouse still needs /dev/uinput (there is no comparable non-HID pointer tool), so only the keyboard
# is routed through wtype when /dev/uinput is found blocked.
WTYPE_MODS = {  # pyautogui modifier names -> wtype modifier names (super/win/command => "logo")
    "ctrl": "ctrl", "ctrlleft": "ctrl", "ctrlright": "ctrl",
    "shift": "shift", "shiftleft": "shift", "shiftright": "shift",
    "alt": "alt", "altleft": "alt", "altright": "alt", "altgr": "altgr",
    "win": "logo", "winleft": "logo", "winright": "logo", "super": "logo", "command": "logo", "cmd": "logo",
}
WTYPE_KEYS = {  # pyautogui key names -> XKB keysym names that wtype's -k/-P expect
    "enter": "Return", "return": "Return", "esc": "Escape", "escape": "Escape", "tab": "Tab",
    "space": "space", "backspace": "BackSpace", "delete": "Delete", "del": "Delete", "insert": "Insert",
    "home": "Home", "end": "End", "pageup": "Prior", "pgup": "Prior", "pagedown": "Next", "pgdn": "Next",
    "up": "Up", "down": "Down", "left": "Left", "right": "Right",
    **{f"f{i}": f"F{i}" for i in range(1, 13)},
}
ENV_INPUT = "TONY_MCP_INPUT"  # auto (default) | pyautogui | uinput | wtype  (mirrors server.ENV_INPUT)
PROBE_SETTLE = 0.3  # the Caps Lock LED needs a moment to react before we read it back


def wtype_available() -> bool:
    """wtype is usable here: a Wayland session with the ``wtype`` program installed."""
    return is_wayland() and shutil.which("wtype") is not None


def _run_wtype(args: list[str]) -> bool:
    """Run a wtype command; True on success. Never raises (a missing tool just means 'failed')."""
    try:
        return subprocess.run(args, capture_output=True, timeout=10).returncode == 0  # noqa: S603
    except (OSError, subprocess.SubprocessError):
        return False


def _keysym(name: str) -> str | None:
    """XKB keysym for a pyautogui key name, or None when wtype could not name it (caller falls back)."""
    if name in WTYPE_KEYS:
        return WTYPE_KEYS[name]
    if len(name) == 1 and name.isalnum():  # letters/digits are their own keysym; punctuation is not -> None
        return name
    return None


def _open_device(name: bytes, product: int, absolute: bool) -> int:
    fd = os.open(UINPUT_PATH, os.O_WRONLY | os.O_NONBLOCK)
    try:
        fcntl.ioctl(fd, UI_SET_EVBIT, EV_KEY)
        if absolute:
            fcntl.ioctl(fd, UI_SET_EVBIT, EV_ABS)
            for code in BUTTONS.values():
                fcntl.ioctl(fd, UI_SET_KEYBIT, code)
            for code in (ABS_X, ABS_Y):
                fcntl.ioctl(fd, UI_SET_ABSBIT, code)
                fcntl.ioctl(fd, UI_ABS_SETUP, _ABS_SETUP.pack(code, 0, 0, ABS_MAX, 0, 0, 0))
        else:
            fcntl.ioctl(fd, UI_SET_EVBIT, EV_REL)
            fcntl.ioctl(fd, UI_SET_RELBIT, REL_WHEEL)
            for code in sorted(set(KEY_CODES.values())):
                fcntl.ioctl(fd, UI_SET_KEYBIT, code)
        setup = struct.pack("HHHH80sI", BUS_VIRTUAL, 0x1209, product, 1, name, 0)
        fcntl.ioctl(fd, UI_DEV_SETUP, setup)
        fcntl.ioctl(fd, UI_DEV_CREATE)
    except OSError:
        os.close(fd)
        raise
    time.sleep(SETTLE_SECONDS)
    return fd


def kdotool_position() -> tuple[int, int] | None:
    """Real cursor position on KDE (X11 or Wayland), or None."""
    if not shutil.which("kdotool"):
        return None
    try:
        command = ["kdotool", "getmouselocation"]
        out = subprocess.run(command, capture_output=True, text=True, timeout=5).stdout
        parts = dict(item.split(":", 1) for item in out.split() if ":" in item)
        return int(parts["x"]), int(parts["y"])
    except (OSError, subprocess.SubprocessError, KeyError, ValueError):
        return None


class UinputGui:
    """pyautogui-compatible subset backed by /dev/uinput (Linux)."""

    KEYBOARD_KEYS = tuple(KEY_CODES)
    FailSafeException = FailSafeException

    def __init__(self, screen_size: tuple[int, int], paste: Callable[[str], Any]) -> None:
        self.FAILSAFE = True
        self.PAUSE = 0.0
        self._size = screen_size
        self._paste = paste  # puts text on the clipboard
        self._lock = threading.Lock()
        self._pointer: int | None = None
        self._keyboard: int | None = None
        self._last = (screen_size[0] // 2, screen_size[1] // 2)
        # Teclado pelo wtype (não-HID) quando o /dev/uinput estiver bloqueado por antivírus (Kaspersky).
        choice = os.environ.get(ENV_INPUT, "auto").strip().lower()
        self._wtype_ok = choice not in ("uinput", "native") and wtype_available()
        self._wtype_forced = choice == "wtype"  # pula o teste do Caps Lock e já usa o wtype
        self._kbd_blocked: bool | None = None  # resultado do teste (cache preguiçoso)
        # Teclado+mouse nativo do Wayland (fake_input/zwp): preferido ao wtype (faz mouse também, sem deps).
        self._native_ok = choice not in ("uinput", "wtype") and wl_input.available()
        self._native_forced = choice == "native"

    # --- devices ---------------------------------------------------------------
    def _emit(self, fd: int, events: list[tuple[int, int, int]]) -> None:
        now = time.time()
        sec, usec = int(now), int((now % 1) * 1_000_000)
        data = b"".join(_EVENT.pack(sec, usec, kind, code, value) for kind, code, value in events)
        os.write(fd, data + _EVENT.pack(sec, usec, EV_SYN, SYN_REPORT, 0))

    def _pointer_fd(self) -> int:
        if self._pointer is None:
            self._pointer = _open_device(b"Tony MCP pointer", 0x7021, absolute=True)
        return self._pointer

    def _keyboard_fd(self) -> int:
        if self._keyboard is None:
            self._keyboard = _open_device(b"Tony MCP keyboard", 0x7022, absolute=False)
        return self._keyboard

    def close(self) -> None:
        for fd in (self._pointer, self._keyboard):
            if fd is not None:
                try:
                    fcntl.ioctl(fd, UI_DEV_DESTROY)
                finally:
                    os.close(fd)
        self._pointer = self._keyboard = None

    # --- screen / cursor ---------------------------------------------------------
    def size(self) -> tuple[int, int]:
        return self._size

    def position(self) -> tuple[int, int]:
        """Real cursor position (kdotool); else the last position Tony set."""
        return kdotool_position() or self._last

    def _check_failsafe(self) -> None:
        if not self.FAILSAFE:
            return
        x, y = self.position()
        width, height = self._size
        if (x, y) in {(0, 0), (width - 1, 0), (0, height - 1), (width - 1, height - 1)}:
            raise FailSafeException("Mouse in a screen corner: fail-safe triggered")

    # --- mouse ----------------------------------------------------------------------
    def _jump(self, x: int, y: int) -> None:
        width, height = self._size
        ax = max(0, min(ABS_MAX, round(x * ABS_MAX / max(1, width - 1))))
        ay = max(0, min(ABS_MAX, round(y * ABS_MAX / max(1, height - 1))))
        self._emit(self._pointer_fd(), [(EV_ABS, ABS_X, ax), (EV_ABS, ABS_Y, ay)])
        self._last = (x, y)

    def _glide(self, x: int, y: int, duration: float) -> None:
        steps = max(1, int(duration / STEP_SECONDS))
        start_x, start_y = self._last
        for i in range(1, steps + 1):
            self._jump(round(start_x + (x - start_x) * i / steps), round(start_y + (y - start_y) * i / steps))
            if steps > 1:
                time.sleep(duration / steps)

    def moveTo(self, x: int, y: int, duration: float = 0.0, **_: Any) -> None:  # noqa: N802
        with self._lock:
            self._check_failsafe()
            if self._use_native_mouse() and wl_input.move_abs(x, y):  # mouse nativo (fake_input): não-HID
                self._last = (x, y)
                return
            self._glide(x, y, duration)

    def _button(self, button: str, down: bool) -> None:
        self._emit(self._pointer_fd(), [(EV_KEY, BUTTONS[button], 1 if down else 0)])

    def click(
        self,
        x: int | None = None,
        y: int | None = None,
        button: str = "left",
        clicks: int = 1,
        interval: float = 0.1,
        **_: Any,
    ) -> None:
        with self._lock:
            self._check_failsafe()
            if self._use_native_mouse():  # mouse nativo (fake_input): não-HID, passa pelo Kaspersky
                if x is not None and y is not None:
                    wl_input.move_abs(x, y)
                    self._last = (x, y)
                    time.sleep(CLICK_GAP)
                for i in range(clicks):
                    wl_input.button(button, True)
                    wl_input.button(button, False)
                    if i + 1 < clicks:
                        time.sleep(interval)
                return
            if x is not None and y is not None:
                self._jump(x, y)
                time.sleep(CLICK_GAP)
            for i in range(clicks):
                self._button(button, True)
                self._button(button, False)
                if i + 1 < clicks:
                    time.sleep(interval)

    def dragTo(self, x: int, y: int, duration: float = 0.5, button: str = "left", **_: Any) -> None:  # noqa: N802
        with self._lock:
            self._check_failsafe()
            if self._use_native_mouse():  # arrastar pelo mouse nativo (fake_input)
                wl_input.button(button, True)
                try:
                    wl_input.move_abs(x, y)
                    self._last = (x, y)
                finally:
                    wl_input.button(button, False)
                return
            self._button(button, True)
            try:
                self._glide(x, y, max(duration, 0.1))
            finally:
                self._button(button, False)

    def scroll(self, clicks: int, x: int | None = None, y: int | None = None, **_: Any) -> None:
        with self._lock:
            self._check_failsafe()
            if self._use_native_mouse():  # roda pelo mouse nativo (fake_input)
                if x is not None and y is not None:
                    wl_input.move_abs(x, y)
                    self._last = (x, y)
                wl_input.scroll(int(clicks))
                return
            if x is not None and y is not None:
                self._jump(x, y)
            self._emit(self._keyboard_fd(), [(EV_REL, REL_WHEEL, int(clicks))])

    # --- keyboard ---------------------------------------------------------------------
    def _keys(self, names: list[str], down: bool) -> None:
        fd = self._keyboard_fd()
        for name in names:
            self._emit(fd, [(EV_KEY, KEY_CODES[name], 1 if down else 0)])

    def press(self, key: str, **_: Any) -> None:
        self.hotkey(key)

    def hotkey(self, *keys: str, **_: Any) -> None:
        names = [key.lower() for key in keys]
        unknown = [name for name in names if name not in KEY_CODES]
        if unknown:
            raise ValueError(f"Unknown key(s) for the uinput keyboard: {unknown}")
        if self._use_native():  # 1º o nativo do Wayland (não-HID, passa pelo Kaspersky)
            wl_names = _to_wl_names(names)
            if wl_names is not None and wl_input.hotkey(wl_names):
                return
        if self._use_wtype() and self._wtype_hotkey(names):  # 2º o wtype externo
            return
        with self._lock:
            self._check_failsafe()
            self._keys(names, True)
            self._keys(list(reversed(names)), False)

    def write(self, text: str, interval: float = 0.0, **_: Any) -> None:
        """Type the text. Prefers wtype (non-HID, keeps accents) when /dev/uinput is blocked;
        otherwise pastes (clipboard + Ctrl+V): both are layout-independent. ``interval`` is ignored."""
        if self._use_native() and wl_input.type_text(text):  # 1º o nativo (ASCII)
            return
        if self._use_wtype() and _run_wtype(["wtype", "--", text]):  # 2º o wtype externo
            return
        self._paste(text)  # 3º colar (acento/emoji): o Ctrl+V vai pelo melhor caminho disponível
        time.sleep(CLICK_GAP)
        self.hotkey("ctrl", "v")

    # --- caminho nativo do Wayland (não-HID: teclado e, no KDE, mouse) --------------------
    def _use_native(self) -> bool:
        """Mandar a entrada pelo wl_input nativo? Só no Wayland com protocolo suportado E quando o
        /dev/uinput está bloqueado (ou o usuário forçou com TONY_MCP_INPUT=native)."""
        if not self._native_ok:
            return False
        if self._native_forced:
            return True
        if self._kbd_blocked is None:
            self._kbd_blocked = self._probe_keyboard_blocked()
        return self._kbd_blocked

    def _use_native_mouse(self) -> bool:
        return self._use_native() and wl_input.supports_mouse()

    # --- wtype fallback (teclado não-HID) ------------------------------------------------
    def _use_wtype(self) -> bool:
        """Devemos mandar as teclas pelo wtype? Só no Wayland com wtype instalado E quando o teclado
        virtual do /dev/uinput está bloqueado (ou o usuário forçou com TONY_MCP_INPUT=wtype)."""
        if not self._wtype_ok:
            return False
        if self._wtype_forced:
            return True
        if self._kbd_blocked is None:
            self._kbd_blocked = self._probe_keyboard_blocked()
        return self._kbd_blocked

    def _probe_keyboard_blocked(self) -> bool:
        """True se uma tecla do teclado virtual NÃO chega ao sistema (ex.: Kaspersky BadUSB). O teste
        aperta o Caps Lock e observa o LED; se não der para ler o LED, assume que NÃO está bloqueado
        (mantém o uinput, para não mudar o comportamento em PCs sem antivírus)."""
        import glob

        leds = glob.glob("/sys/class/leds/*capslock*/brightness")
        if not leds:
            return False
        path = leds[0]
        try:
            with open(path) as handle:
                before = handle.read().strip()
            with self._lock:
                self._keys(["capslock"], True)
                self._keys(["capslock"], False)
            time.sleep(PROBE_SETTLE)
            with open(path) as handle:
                changed = handle.read().strip() != before
        except OSError:
            return False
        finally:  # devolve o Caps Lock ao estado original, aconteça o que acontecer
            try:
                with self._lock:
                    self._keys(["capslock"], True)
                    self._keys(["capslock"], False)
            except OSError:
                pass
        return not changed  # LED não mudou => a tecla foi descartada => bloqueado

    def _wtype_hotkey(self, names: list[str]) -> bool:
        """Dá um atalho pelo wtype: segura os modificadores (-M), toca cada tecla (-k), solta (-m).
        Devolve False se alguma tecla não tiver nome XKB conhecido (aí o chamador volta ao uinput)."""
        mods, keys = [], []
        for name in names:
            if name in WTYPE_MODS:
                mods.append(WTYPE_MODS[name])
            else:
                keysym = _keysym(name)
                if keysym is None:
                    return False
                keys.append(keysym)
        args = ["wtype"]
        for mod in mods:
            args += ["-M", mod]
        for key in keys:
            args += ["-k", key]
        for mod in reversed(mods):
            args += ["-m", mod]
        return len(args) > 1 and _run_wtype(args)
