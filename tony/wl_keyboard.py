"""Teclado virtual NATIVO para Wayland, em Python puro — o "wtype" do próprio Tony.

Igual ao `tony/uinput.py` cria um teclado no /dev/uinput sem depender do ydotool, este módulo
injeta teclas FALANDO DIRETO com o compositor (KWin, wlroots...). A diferença crucial sob antivírus:

    uinput.py      -> fala com o KERNEL (/dev/uinput)     -> parece teclado USB -> Kaspersky BadUSB BLOQUEIA
    wl_keyboard.py -> fala com o COMPOSITOR (socket Wayland) -> NÃO é teclado USB -> passa pelo Kaspersky

Dois protocolos, descobertos em tempo de execução (o compositor anuncia o que suporta):

* ``zwp_virtual_keyboard_v1`` (wlroots e alguns KWin): subimos um pequeno keymap XKB onde cada
  símbolo fica na sua própria tecla, então digitar independe do layout real (ABNT2 etc.).
* ``org_kde_kwin_fake_input`` (KDE/KWin): injeta códigos evdev REAIS, interpretados pelo layout
  atual — ótimo para atalhos e jogos (posição física das teclas) e também move o mouse.

Sem nenhuma biblioteca externa: só a stdlib (socket, os.memfd_create, struct). Limite honesto: onde
o compositor não oferece NENHUM dos dois (ex.: GNOME/Mutter), `VirtualKeyboard()` levanta erro e quem
chama cai no próximo plano (wtype externo / uinput). Cobre teclas ASCII e atalhos; acento/emoji seguem
pela colagem (clipboard), como antes.
"""

from __future__ import annotations

import array
import os
import socket
import struct
import threading

# --- keysyms (modo zwp_virtual_keyboard: nome amigável -> keysym do X) --------------------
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
    """Lista ORDENADA de keysyms (1 por tecla) + tabelas nome->código e caractere->código (modo zwp).

    O código de cada tecla é a sua posição na lista + 1 (o keymap gerado abaixo casa com isso)."""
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
    for code_point in range(0x61, 0x7B):  # a..z
        char = chr(code_point)
        name_code[char] = char_code[char] = add(char)
    for code_point in range(0x41, 0x5B):  # A..Z (keysym próprio, sem precisar de Shift)
        char = chr(code_point)
        char_code[char] = add(char)
    for digit in "0123456789":
        name_code[digit] = char_code[digit] = add(digit)
    for char, keysym in _PUNCT.items():
        char_code[char] = add(keysym)
    return keysyms, name_code, char_code


_KEYSYMS, NAME_CODE, CHAR_CODE = _build_tables()


# --- códigos evdev REAIS (modo fake_input: posição física da tecla) -----------------------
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
# Caractere -> (código evdev, precisa de Shift?). Pontuação depende do layout, então fica de fora
# (devolve False e quem chama cola pelo clipboard). Letra maiúscula = Shift + a mesma tecla da minúscula.
EVDEV_CHAR: dict[str, tuple[int, bool]] = {" ": (57, False)}
for _c in "abcdefghijklmnopqrstuvwxyz":
    EVDEV_CHAR[_c] = (EVDEV_NAME[_c], False)
    EVDEV_CHAR[_c.upper()] = (EVDEV_NAME[_c], True)
for _d in "0123456789":
    EVDEV_CHAR[_d] = (EVDEV_NAME[_d], False)


def _keymap_text() -> bytes:
    """Gera o keymap XKB (modo zwp): cada keysym na sua própria tecla, nível único."""
    lines_codes = "\n".join(f"        <K{i + 1}> = {i + 9};" for i in range(len(_KEYSYMS)))
    lines_syms = "\n".join(f"        key <K{i + 1}> {{[ {ks} ]}};" for i, ks in enumerate(_KEYSYMS))
    text = (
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
    )
    return text.encode()


# --- caminho do socket do Wayland ---------------------------------------------------------
def _socket_path() -> str | None:
    disp = os.environ.get("WAYLAND_DISPLAY")
    if not disp:
        return None
    if disp.startswith("/"):
        return disp
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    return os.path.join(runtime, disp) if runtime else None


def available() -> bool:
    """Há sessão Wayland com socket acessível? (Não garante que o compositor aceite um dos protocolos.)"""
    path = _socket_path()
    return bool(path) and os.path.exists(path)


# --- protocolo Wayland (o mínimo necessário) ----------------------------------------------
_DISPLAY = 1
_OP_SYNC, _OP_GET_REGISTRY = 0, 1          # wl_display
_OP_BIND = 0                               # wl_registry
_OP_CREATE_VK = 0                          # zwp_virtual_keyboard_manager_v1
_OP_VK_KEYMAP, _OP_VK_KEY = 0, 1           # zwp_virtual_keyboard_v1
_KEYMAP_XKB_V1 = 1
_OP_FAKE_AUTH, _OP_FAKE_KEY = 0, 10        # org_kde_kwin_fake_input (keyboard_key é o opcode 10)
_OP_FAKE_MOTION, _OP_FAKE_BUTTON = 1, 2    # pointer_motion (relativo), button
_OP_FAKE_MOTION_ABS = 9                    # pointer_motion_absolute (versão >= 3)
_FAKE_KEY_MIN_VERSION = 4                  # keyboard_key surgiu na versão 4 do fake_input
# Botões do mouse em código evdev (BTN_LEFT/RIGHT/MIDDLE); aceitamos os nomes do Tony e os curtos.
BUTTONS = {"mouse_left": 0x110, "mouse_right": 0x111, "mouse_middle": 0x112,
           "left": 0x110, "right": 0x111, "middle": 0x112}
_VK_MANAGER = "zwp_virtual_keyboard_manager_v1"
_FAKE = "org_kde_kwin_fake_input"


def _str_arg(text: str) -> bytes:
    """String no formato Wayland: tamanho (com \\0) + bytes + \\0 + enchimento até múltiplo de 4."""
    raw = text.encode() + b"\x00"
    return struct.pack("=I", len(raw)) + raw + (b"\x00" * ((-len(raw)) % 4))


def _header(obj_id: int, opcode: int, payload: bytes) -> bytes:
    size = 8 + len(payload)
    return struct.pack("=II", obj_id, (size << 16) | opcode) + payload


def _fixed(value: float) -> bytes:
    """Número wl_fixed do Wayland: ponto-fixo 24.8 (o valor vezes 256), empacotado como int32 com sinal."""
    return struct.pack("=i", round(value * 256))


class _TonyKeyboardError(RuntimeError):
    """Falha ao conversar com o compositor (ex.: nenhum protocolo de injeção suportado)."""


class VirtualKeyboard:
    """Conexão viva com o compositor. Enquanto aberta, as teclas apertadas CONTINUAM apertadas
    (segurar tecla em jogo depende disso); fechar solta tudo. O modo (zwp/fake) é detectado sozinho."""

    def __init__(self) -> None:
        self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._sock.settimeout(2.0)
        self._next_id = 2
        self._buf = b""
        self._globals: dict[str, tuple[int, int]] = {}
        self._callbacks: set[int] = set()
        self._callbacks_pending: set[int] = set()
        self._registry = 0
        self._target = 0            # id do objeto que recebe as teclas (vk ou fake_input)
        self._mode = ""             # "vk" ou "fake"
        self._time = 0
        self._setup()

    def _new_id(self) -> int:
        ident = self._next_id
        self._next_id += 1
        return ident

    def _send(self, data: bytes, fd: int | None = None) -> None:
        if fd is None:
            self._sock.sendall(data)
        else:  # o descritor vai como dado auxiliar (SCM_RIGHTS) — é assim que se passa o keymap
            self._sock.sendmsg([data], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array("i", [fd]))])

    def _pump(self, done_id: int) -> None:
        """Lê eventos até o callback `done_id` (fim de um round-trip). Erro do compositor vira exceção."""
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
                raise _TonyKeyboardError("o compositor fechou a conexão")
            self._buf += chunk

    def _dispatch(self, obj: int, opcode: int, payload: bytes) -> None:
        if obj == _DISPLAY and opcode == 0:  # wl_display::error
            code = 0
            msg = b""
            if len(payload) >= 12:
                _bad, code = struct.unpack("=II", payload[:8])
                slen = struct.unpack("=I", payload[8:12])[0]
                msg = payload[12:12 + slen].rstrip(b"\x00")
            raise _TonyKeyboardError(f"erro do compositor (code {code}): {msg.decode(errors='replace')}")
        if opcode == 0 and obj == self._registry:  # wl_registry::global
            name, = struct.unpack("=I", payload[:4])
            slen, = struct.unpack("=I", payload[4:8])
            interface = payload[8:8 + slen].rstrip(b"\x00").decode(errors="replace")
            rest = 8 + slen + ((-slen) % 4)
            version, = struct.unpack("=I", payload[rest:rest + 4])
            self._globals[interface] = (name, version)
        elif opcode == 0 and obj in self._callbacks_pending:  # wl_callback::done
            self._callbacks.add(obj)

    def _sync(self) -> None:
        cb = self._new_id()
        self._callbacks_pending.add(cb)
        self._send(_header(_DISPLAY, _OP_SYNC, struct.pack("=I", cb)))
        self._pump(cb)

    def _setup(self) -> None:
        path = _socket_path()
        if not path:
            raise _TonyKeyboardError("WAYLAND_DISPLAY ausente")
        self._sock.connect(path)
        self._registry = self._new_id()
        self._send(_header(_DISPLAY, _OP_GET_REGISTRY, struct.pack("=I", self._registry)))
        self._sync()  # espera o compositor anunciar as interfaces disponíveis
        fake = self._globals.get(_FAKE)
        if _VK_MANAGER in self._globals and "wl_seat" in self._globals:
            self._setup_vk()
        elif fake and fake[1] >= _FAKE_KEY_MIN_VERSION:
            self._setup_fake()
        else:
            raise _TonyKeyboardError("o compositor não oferece injeção de teclado (ex.: GNOME)")
        self._sync()  # garante que tudo foi processado antes de teclar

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
            self._send(_header(self._target, _OP_VK_KEYMAP, struct.pack("=II", _KEYMAP_XKB_V1, len(data))), fd=fd)
        finally:
            os.close(fd)

    def _setup_fake(self) -> None:
        self._mode = "fake"
        self._target = self._bind(_FAKE, min(self._globals[_FAKE][1], 6))
        self._send(_header(self._target, _OP_FAKE_AUTH, _str_arg("Tony") + _str_arg("automação pedida pelo usuário")))

    def _bind(self, interface: str, max_version: int) -> int:
        name, version = self._globals[interface]
        new_id = self._new_id()
        payload = struct.pack("=I", name) + _str_arg(interface) + struct.pack("=II", min(version, max_version), new_id)
        self._send(_header(self._registry, _OP_BIND, payload))
        return new_id

    def supports_mouse(self) -> bool:
        return self._mode == "fake"  # só o fake_input injeta mouse; o zwp_virtual_keyboard é só teclado

    def _send_code(self, code: int, down: bool) -> None:
        state = 1 if down else 0
        if self._mode == "vk":
            self._time = (self._time + 1) & 0xFFFFFFFF
            self._send(_header(self._target, _OP_VK_KEY, struct.pack("=III", self._time, code, state)))
        else:  # fake_input: keyboard_key(key, state) — o código é um evdev real
            self._send(_header(self._target, _OP_FAKE_KEY, struct.pack("=II", code, state)))

    def _button(self, code: int, down: bool) -> None:
        self._send(_header(self._target, _OP_FAKE_BUTTON, struct.pack("=II", code, 1 if down else 0)))

    def move_rel(self, dx: int, dy: int) -> bool:
        """Move o mouse RELATIVO (gira a câmera nos jogos). Só no fake_input."""
        if self._mode != "fake":
            return False
        self._send(_header(self._target, _OP_FAKE_MOTION, _fixed(dx) + _fixed(dy)))
        self._flush()
        return True

    def move_abs(self, x: int, y: int) -> bool:
        """Salta o mouse para o pixel (x, y). Só no fake_input (coordenadas lógicas do compositor)."""
        if self._mode != "fake":
            return False
        self._send(_header(self._target, _OP_FAKE_MOTION_ABS, _fixed(x) + _fixed(y)))
        self._flush()
        return True

    def click(self, button: str, down: bool) -> bool:
        """Aperta/solta um botão do mouse pelo nome (left/right/middle). Só no fake_input."""
        if self._mode != "fake" or button not in BUTTONS:
            return False
        self._button(BUTTONS[button], down)
        self._flush()
        return True

    # --- API pública -------------------------------------------------------------------
    def tap_names(self, inputs: list[str], down: bool) -> bool:
        """Aperta/solta teclas E botões de mouse pelo nome. False se algo não for suportado no modo ativo
        (ex.: botão de mouse no modo zwp, que é só teclado). Valida TUDO antes de enviar qualquer evento."""
        table = NAME_CODE if self._mode == "vk" else EVDEV_NAME
        plan: list[tuple[bool, int]] = []  # (é_botão?, código)
        for item in inputs:
            if item in BUTTONS:
                if self._mode != "fake":
                    return False
                plan.append((True, BUTTONS[item]))
            elif item in table:
                plan.append((False, table[item]))
            else:
                return False
        for is_button, code in plan:
            if is_button:
                self._button(code, down)
            else:
                self._send_code(code, down)
        self._flush()
        return True

    def type(self, text: str) -> bool:
        """Digita um texto. False se houver caractere fora do alcance (acento/pontuação) — aí quem chama cola."""
        if self._mode == "vk":
            if any(ch not in CHAR_CODE for ch in text):
                return False
            for ch in text:
                self._send_code(CHAR_CODE[ch], True)
                self._send_code(CHAR_CODE[ch], False)
        else:  # fake_input: usa evdev real, com Shift para maiúsculas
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

    def _flush(self) -> None:
        self._sync()  # round-trip: espera o compositor processar o que já mandamos

    def close(self) -> None:
        try:
            self._sock.close()
        except OSError:
            pass


# --- instância única reaproveitada (teclas/botões seguram entre chamadas) ------------------
_lock = threading.Lock()
_vk: VirtualKeyboard | None = None
_UNSET = object()
_mode_cache: object = _UNSET  # modo do compositor (vk/fake/None), descoberto uma vez


def _keyboard() -> VirtualKeyboard:
    global _vk
    if _vk is None:
        _vk = VirtualKeyboard()
    return _vk


def _reset() -> None:
    global _vk
    if _vk is not None:
        _vk.close()
        _vk = None


def cached_mode() -> str | None:
    """O protocolo que este compositor aceita ("vk"/"fake"), ou None. Testado uma vez e guardado."""
    global _mode_cache
    if _mode_cache is _UNSET:
        _mode_cache = probe_mode()
    return _mode_cache  # type: ignore[return-value]


def supports_mouse() -> bool:
    """O caminho nativo consegue mexer o mouse aqui? (Só o fake_input do KDE; o zwp é só teclado.)"""
    return cached_mode() == "fake"


def can_handle(inputs: list[str]) -> bool:
    """Diz, SEM abrir o socket toda vez, se o teclado nativo dá conta destas teclas/botões agora.
    Usado pelo seletor de backend para só escolher o nativo quando ele realmente funcionaria."""
    mode = cached_mode()
    if mode is None:
        return False
    if any(i in BUTTONS for i in inputs) and mode != "fake":  # botão de mouse só no fake_input
        return False
    table = NAME_CODE if mode == "vk" else EVDEV_NAME
    return all(i in BUTTONS or i in table for i in inputs)


def keys_by_name(inputs: list[str], down: bool) -> bool:
    """Aperta (down=True) ou solta teclas E botões de mouse pelo nome (ctrl, w, mouse_left...). False
    quando algo não é suportado ou o compositor não aceita injeção — quem chama tenta o próximo plano."""
    if any(i not in NAME_CODE and i not in EVDEV_NAME and i not in BUTTONS for i in inputs):
        return False  # nome desconhecido: recusa sem nem abrir o socket
    try:
        with _lock:
            return _keyboard().tap_names(inputs, down)
    except (OSError, _TonyKeyboardError):
        _reset()
        return False


def _mouse(action: str, *args: int) -> bool:
    """Chama uma ação de mouse na instância única; False (e reinicia) se o compositor não suportar."""
    try:
        with _lock:
            return getattr(_keyboard(), action)(*args)
    except (OSError, _TonyKeyboardError):
        _reset()
        return False


def move_rel(dx: int, dy: int) -> bool:
    """Move o mouse relativo (câmera dos jogos). False se o nativo não fizer mouse aqui."""
    return _mouse("move_rel", dx, dy)


def move_abs(x: int, y: int) -> bool:
    """Salta o mouse para o pixel (x, y). False se o nativo não fizer mouse aqui."""
    return _mouse("move_abs", x, y)


def click(x: int, y: int, button: str) -> bool:
    """Clica em (x, y): salta para lá e aperta+solta o botão. False se o nativo não fizer mouse aqui."""
    try:
        with _lock:
            kb = _keyboard()
            ok = kb.move_abs(x, y) and kb.click(button, True) and kb.click(button, False)
            return ok
    except (OSError, _TonyKeyboardError):
        _reset()
        return False


def type_text(text: str) -> bool:
    """Digita um texto. False se houver caractere fora do alcance (acento/emoji) ou sem suporte —
    aí quem chama cola pelo clipboard."""
    if any(ch not in CHAR_CODE and ch not in EVDEV_CHAR for ch in text):
        return False
    try:
        with _lock:
            return _keyboard().type(text)
    except (OSError, _TonyKeyboardError):
        _reset()
        return False


def close() -> None:
    """Fecha o teclado virtual (solta tudo que estiver apertado)."""
    with _lock:
        _reset()


def probe_mode() -> str | None:
    """Para diagnóstico: tenta abrir o teclado nativo e devolve o protocolo em uso ("vk"/"fake"),
    ou None se o compositor não suporta nenhum. Abre e fecha uma conexão própria, sem efeito visível."""
    if not available():
        return None
    try:
        probe = VirtualKeyboard()
    except (OSError, _TonyKeyboardError):
        return None
    mode = probe._mode
    probe.close()
    return mode
