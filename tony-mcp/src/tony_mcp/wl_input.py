"""Native Wayland input for the MCP (keyboard + mouse), in pure Python — no /dev/uinput, no wtype.

Same idea as ``tony/wl_keyboard.py`` in the main package, ported here because ``tony_mcp`` ships on
its own. It talks straight to the compositor, so antivirus "BadUSB" protections (Kaspersky), which
block virtual USB keyboards on /dev/uinput, do not block it. Two protocols, detected at runtime:

* ``zwp_virtual_keyboard_v1`` (wlroots and some KWin): keyboard only, via a small XKB keymap we upload.
* ``org_kde_kwin_fake_input`` (KDE/KWin >= v4): keyboard AND mouse (buttons, motion, wheel), via real
  evdev codes interpreted by the current layout.

Stdlib only (socket, os.memfd_create, struct). Where the compositor offers neither (GNOME/Mutter),
``VirtualInput()`` raises and the caller keeps using /dev/uinput (or wtype). Keyboard covers ASCII and
shortcuts; accents/emoji keep going through the clipboard.
"""

from __future__ import annotations

import array
import os
import socket
import struct
import threading

# --- key tables (names used by this module) -----------------------------------------------
_MODS = {"ctrl": "Control_L", "control": "Control_L", "shift": "Shift_L", "alt": "Alt_L",
         "super": "Super_L", "command": "Super_L", "altgr": "ISO_Level3_Shift"}
_NAMED = {"enter": "Return", "return": "Return", "tab": "Tab", "escape": "Escape", "esc": "Escape",
          "space": "space", "backspace": "BackSpace", "delete": "Delete", "insert": "Insert",
          "capslock": "Caps_Lock", "up": "Up", "down": "Down", "left": "Left", "right": "Right",
          "home": "Home", "end": "End", "pageup": "Prior", "pagedown": "Next",
          **{f"f{i}": f"F{i}" for i in range(1, 13)}}
_PUNCT = {
    " ": "space", "!": "exclam", '"': "quotedbl", "#": "numbersign", "$": "dollar", "%": "percent",
    "&": "ampersand", "'": "apostrophe", "(": "parenleft", ")": "parenright", "*": "asterisk",
    "+": "plus", ",": "comma", "-": "minus", ".": "period", "/": "slash", ":": "colon",
    ";": "semicolon", "<": "less", "=": "equal", ">": "greater", "?": "question", "@": "at",
    "[": "bracketleft", "\\": "backslash", "]": "bracketright", "^": "asciicircum",
    "_": "underscore", "`": "grave", "{": "braceleft", "|": "bar", "}": "braceright", "~": "asciitilde",
}


def _build_tables() -> tuple[list[str], dict[str, int], dict[str, int]]:
    keysyms: list[str] = []
    index: dict[str, int] = {}

    def add(keysym: str) -> int:
        if keysym not in index:
            index[keysym] = len(keysyms) + 1
            keysyms.append(keysym)
        return index[keysym]

    name_code: dict[str, int] = {}
    char_code: dict[str, int] = {}
    for name, keysym in {**_MODS, **_NAMED}.items():
        name_code[name] = add(keysym)
    for code_point in range(0x61, 0x7B):
        char = chr(code_point)
        name_code[char] = char_code[char] = add(char)
    for code_point in range(0x41, 0x5B):
        char = chr(code_point)
        char_code[char] = add(char)
    for digit in "0123456789":
        name_code[digit] = char_code[digit] = add(digit)
    for char, keysym in _PUNCT.items():
        char_code[char] = add(keysym)
    return keysyms, name_code, char_code


_KEYSYMS, NAME_CODE, CHAR_CODE = _build_tables()

_ROWS = ("qwertyuiop", "asdfghjkl", "zxcvbnm")
EVDEV_NAME: dict[str, int] = {
    "ctrl": 29, "control": 29, "shift": 42, "alt": 56, "altgr": 100, "super": 125, "command": 125,
    "enter": 28, "return": 28, "tab": 15, "escape": 1, "esc": 1, "space": 57, "backspace": 14,
    "delete": 111, "insert": 110, "capslock": 58, "up": 103, "down": 108, "left": 105, "right": 106,
    "home": 102, "end": 107, "pageup": 104, "pagedown": 109, "f11": 87, "f12": 88,
    **{f"f{i}": 58 + i for i in range(1, 11)},
    **{c: 16 + i for i, c in enumerate(_ROWS[0])}, **{c: 30 + i for i, c in enumerate(_ROWS[1])},
    **{c: 44 + i for i, c in enumerate(_ROWS[2])},
    **{str(d): d + 1 for d in range(1, 10)}, "0": 11,
}
EVDEV_CHAR: dict[str, tuple[int, bool]] = {" ": (57, False)}
for _c in "abcdefghijklmnopqrstuvwxyz":
    EVDEV_CHAR[_c] = (EVDEV_NAME[_c], False)
    EVDEV_CHAR[_c.upper()] = (EVDEV_NAME[_c], True)
for _d in "0123456789":
    EVDEV_CHAR[_d] = (EVDEV_NAME[_d], False)

BUTTONS = {"left": 0x110, "right": 0x111, "middle": 0x112,
           "mouse_left": 0x110, "mouse_right": 0x111, "mouse_middle": 0x112}


def _keymap_text() -> bytes:
    lines_codes = "\n".join(f"        <K{i + 1}> = {i + 9};" for i in range(len(_KEYSYMS)))
    lines_syms = "\n".join(f"        key <K{i + 1}> {{[ {ks} ]}};" for i, ks in enumerate(_KEYSYMS))
    return (
        "xkb_keymap {\n"
        '    xkb_keycodes "(tony)" {\n'
        "        minimum = 8;\n"
        f"        maximum = {len(_KEYSYMS) + 8};\n"
        f"{lines_codes}\n"
        "    };\n"
        '    xkb_types "(tony)" { include "complete" };\n'
        '    xkb_compatibility "(tony)" { include "complete" };\n'
        '    xkb_symbols "(tony)" {\n'
        f"{lines_syms}\n"
        "    };\n"
        "};\n"
    ).encode()


def _socket_path() -> str | None:
    disp = os.environ.get("WAYLAND_DISPLAY")
    if not disp:
        return None
    if disp.startswith("/"):
        return disp
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    return os.path.join(runtime, disp) if runtime else None


def available() -> bool:
    path = _socket_path()
    return bool(path) and os.path.exists(path)


_DISPLAY = 1
_OP_SYNC, _OP_GET_REGISTRY = 0, 1
_OP_BIND = 0
_OP_CREATE_VK = 0
_OP_VK_KEYMAP, _OP_VK_KEY = 0, 1
_KEYMAP_XKB_V1 = 1
_OP_FAKE_AUTH, _OP_FAKE_KEY = 0, 10
_OP_FAKE_MOTION, _OP_FAKE_BUTTON, _OP_FAKE_AXIS = 1, 2, 3
_OP_FAKE_MOTION_ABS = 9
_FAKE_KEY_MIN_VERSION = 4
_VK_MANAGER = "zwp_virtual_keyboard_manager_v1"
_FAKE = "org_kde_kwin_fake_input"
_AXIS_VERTICAL = 0
_WHEEL_STEP = 15  # um "clique" de roda ~ 15 unidades


def _str_arg(text: str) -> bytes:
    raw = text.encode() + b"\x00"
    return struct.pack("=I", len(raw)) + raw + (b"\x00" * ((-len(raw)) % 4))


def _header(obj_id: int, opcode: int, payload: bytes) -> bytes:
    return struct.pack("=II", obj_id, ((8 + len(payload)) << 16) | opcode) + payload


def _fixed(value: float) -> bytes:
    return struct.pack("=i", round(value * 256))


class _TonyInputError(RuntimeError):
    """The compositor offers no injection protocol we can use."""


class VirtualInput:
    """Live compositor connection; held keys/buttons stay down until released or the socket closes."""

    def __init__(self) -> None:
        self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._sock.settimeout(2.0)
        self._next_id = 2
        self._buf = b""
        self._globals: dict[str, tuple[int, int]] = {}
        self._callbacks: set[int] = set()
        self._callbacks_pending: set[int] = set()
        self._registry = 0
        self._target = 0
        self._mode = ""
        self._time = 0
        self._setup()

    def _new_id(self) -> int:
        ident = self._next_id
        self._next_id += 1
        return ident

    def _send(self, data: bytes, fd: int | None = None) -> None:
        if fd is None:
            self._sock.sendall(data)
        else:
            self._sock.sendmsg([data], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array("i", [fd]))])

    def _pump(self, done_id: int) -> None:
        while True:
            while len(self._buf) >= 8:
                obj, size_op = struct.unpack("=II", self._buf[:8])
                size, opcode = size_op >> 16, size_op & 0xFFFF
                if size < 8 or len(self._buf) < size:
                    break
                payload, self._buf = self._buf[8:size], self._buf[size:]
                self._dispatch(obj, opcode, payload)
                if done_id in self._callbacks:
                    return
            chunk = self._sock.recv(4096)
            if not chunk:
                raise _TonyInputError("the compositor closed the connection")
            self._buf += chunk

    def _dispatch(self, obj: int, opcode: int, payload: bytes) -> None:
        if obj == _DISPLAY and opcode == 0:
            code = 0
            msg = b""
            if len(payload) >= 12:
                _bad, code = struct.unpack("=II", payload[:8])
                slen = struct.unpack("=I", payload[8:12])[0]
                msg = payload[12:12 + slen].rstrip(b"\x00")
            raise _TonyInputError(f"compositor error (code {code}): {msg.decode(errors='replace')}")
        if opcode == 0 and obj == self._registry:
            name, = struct.unpack("=I", payload[:4])
            slen, = struct.unpack("=I", payload[4:8])
            interface = payload[8:8 + slen].rstrip(b"\x00").decode(errors="replace")
            rest = 8 + slen + ((-slen) % 4)
            version, = struct.unpack("=I", payload[rest:rest + 4])
            self._globals[interface] = (name, version)
        elif opcode == 0 and obj in self._callbacks_pending:
            self._callbacks.add(obj)

    def _sync(self) -> None:
        cb = self._new_id()
        self._callbacks_pending.add(cb)
        self._send(_header(_DISPLAY, _OP_SYNC, struct.pack("=I", cb)))
        self._pump(cb)

    def _setup(self) -> None:
        path = _socket_path()
        if not path:
            raise _TonyInputError("WAYLAND_DISPLAY missing")
        self._sock.connect(path)
        self._registry = self._new_id()
        self._send(_header(_DISPLAY, _OP_GET_REGISTRY, struct.pack("=I", self._registry)))
        self._sync()
        fake = self._globals.get(_FAKE)
        if fake and fake[1] >= _FAKE_KEY_MIN_VERSION:
            self._setup_fake()  # prefere o fake_input: faz teclado E mouse
        elif _VK_MANAGER in self._globals and "wl_seat" in self._globals:
            self._setup_vk()
        else:
            raise _TonyInputError("compositor offers no input injection (e.g. GNOME)")
        self._sync()

    def _setup_vk(self) -> None:
        self._mode = "vk"
        seat_id = self._bind("wl_seat", 5)
        manager_id = self._bind(_VK_MANAGER, 1)
        self._target = self._new_id()
        self._send(_header(manager_id, _OP_CREATE_VK, struct.pack("=II", seat_id, self._target)))
        data = _keymap_text() + b"\x00"
        fd = os.memfd_create("tony-keymap", 0)
        try:
            os.write(fd, data)
            km = struct.pack("=II", _KEYMAP_XKB_V1, len(data))
            self._send(_header(self._target, _OP_VK_KEYMAP, km), fd=fd)
        finally:
            os.close(fd)

    def _setup_fake(self) -> None:
        self._mode = "fake"
        self._target = self._bind(_FAKE, min(self._globals[_FAKE][1], 6))
        auth = _str_arg("Tony MCP") + _str_arg("user-requested automation")
        self._send(_header(self._target, _OP_FAKE_AUTH, auth))

    def _bind(self, interface: str, max_version: int) -> int:
        name, version = self._globals[interface]
        new_id = self._new_id()
        tail = struct.pack("=II", min(version, max_version), new_id)
        payload = struct.pack("=I", name) + _str_arg(interface) + tail
        self._send(_header(self._registry, _OP_BIND, payload))
        return new_id

    def supports_mouse(self) -> bool:
        return self._mode == "fake"

    def _send_code(self, code: int, down: bool) -> None:
        state = 1 if down else 0
        if self._mode == "vk":
            self._time = (self._time + 1) & 0xFFFFFFFF
            self._send(_header(self._target, _OP_VK_KEY, struct.pack("=III", self._time, code, state)))
        else:
            self._send(_header(self._target, _OP_FAKE_KEY, struct.pack("=II", code, state)))

    def _flush(self) -> None:
        self._sync()

    # --- keyboard ---------------------------------------------------------------------
    def hotkey(self, names: list[str]) -> bool:
        """Aperta todos juntos e solta na ordem inversa (atalho). False se algum nome não existir."""
        table = NAME_CODE if self._mode == "vk" else EVDEV_NAME
        if any(n not in table for n in names):
            return False
        for name in names:
            self._send_code(table[name], True)
        for name in reversed(names):
            self._send_code(table[name], False)
        self._flush()
        return True

    def type(self, text: str) -> bool:
        if self._mode == "vk":
            if any(ch not in CHAR_CODE for ch in text):
                return False
            for ch in text:
                self._send_code(CHAR_CODE[ch], True)
                self._send_code(CHAR_CODE[ch], False)
        else:
            if any(ch not in EVDEV_CHAR for ch in text):
                return False
            shift = EVDEV_NAME["shift"]
            for ch in text:
                code, needs_shift = EVDEV_CHAR[ch]
                if needs_shift:
                    self._send_code(shift, True)
                self._send_code(code, True)
                self._send_code(code, False)
                if needs_shift:
                    self._send_code(shift, False)
        self._flush()
        return True

    # --- mouse (fake_input only) ------------------------------------------------------
    def move_abs(self, x: int, y: int) -> bool:
        if self._mode != "fake":
            return False
        self._send(_header(self._target, _OP_FAKE_MOTION_ABS, _fixed(x) + _fixed(y)))
        self._flush()
        return True

    def move_rel(self, dx: int, dy: int) -> bool:
        if self._mode != "fake":
            return False
        self._send(_header(self._target, _OP_FAKE_MOTION, _fixed(dx) + _fixed(dy)))
        self._flush()
        return True

    def button(self, name: str, down: bool) -> bool:
        if self._mode != "fake" or name not in BUTTONS:
            return False
        body = struct.pack("=II", BUTTONS[name], 1 if down else 0)
        self._send(_header(self._target, _OP_FAKE_BUTTON, body))
        self._flush()
        return True

    def scroll(self, clicks: int) -> bool:
        if self._mode != "fake":
            return False
        # roda: positivo = para baixo no Wayland; o pyautogui usa positivo = para cima, então invertemos.
        body = struct.pack("=I", _AXIS_VERTICAL) + _fixed(-clicks * _WHEEL_STEP)
        self._send(_header(self._target, _OP_FAKE_AXIS, body))
        self._flush()
        return True

    def close(self) -> None:
        try:
            self._sock.close()
        except OSError:
            pass


# --- singleton reaproveitado --------------------------------------------------------------
_lock = threading.Lock()
_vi: VirtualInput | None = None
_UNSET = object()
_mode_cache: object = _UNSET


def _input() -> VirtualInput:
    global _vi
    if _vi is None:
        _vi = VirtualInput()
    return _vi


def _reset() -> None:
    global _vi
    if _vi is not None:
        _vi.close()
        _vi = None


def probe_mode() -> str | None:
    """O protocolo aceito aqui ("vk"/"fake") ou None; abre e fecha uma conexão de teste."""
    if not available():
        return None
    try:
        probe = VirtualInput()
    except (OSError, _TonyInputError):
        return None
    mode = probe._mode
    probe.close()
    return mode


def cached_mode() -> str | None:
    global _mode_cache
    if _mode_cache is _UNSET:
        _mode_cache = probe_mode()
    return _mode_cache  # type: ignore[return-value]


def supports_mouse() -> bool:
    return cached_mode() == "fake"


def _call(method: str, *args: object) -> bool:
    try:
        with _lock:
            return bool(getattr(_input(), method)(*args))
    except (OSError, _TonyInputError):
        _reset()
        return False


def hotkey(names: list[str]) -> bool:
    return _call("hotkey", names)


def type_text(text: str) -> bool:
    return _call("type", text)


def move_abs(x: int, y: int) -> bool:
    return _call("move_abs", x, y)


def move_rel(dx: int, dy: int) -> bool:
    return _call("move_rel", dx, dy)


def button(name: str, down: bool) -> bool:
    return _call("button", name, down)


def scroll(clicks: int) -> bool:
    return _call("scroll", clicks)


def close() -> None:
    with _lock:
        _reset()
