"""Teclado e mouse virtuais direto no /dev/uinput (Linux), sem o serviço ydotoold.

Plano B do controle de desktop/jogos no Wayland: o ydotoold pode aceitar os comandos e não
entregar nada (aconteceu neste PC). Aqui o próprio Tony cria o dispositivo — basta o usuário
estar no grupo `input`. Python puro (ioctl + struct), sem dependências.
"""

from __future__ import annotations

import fcntl
import os
import struct
import threading
import time

EV_SYN, EV_KEY, EV_REL, EV_ABS = 0x00, 0x01, 0x02, 0x03
SYN_REPORT, REL_X, REL_Y = 0, 0x00, 0x01
ABS_X, ABS_Y = 0x00, 0x01
BTN_LEFT, BTN_RIGHT, BTN_MIDDLE = 0x110, 0x111, 0x112
# /dev/uinput é a "porta" do Linux para criar teclados e mouses de mentira (virtuais).
UINPUT_PATH = "/dev/uinput"
DEVICE_NAME = b"Tony virtual input"
ABS_DEVICE_NAME = b"Tony virtual pointer"
SETTLE_SECONDS = 0.4  # o compositor precisa "ver" o dispositivo novo antes do 1º evento
ABS_SETTLE_SECONDS = 0.18  # o relativo já está vivo (compositor "quente"); o absoluto assenta rápido
BUS_VIRTUAL = 0x06
MAX_KEYCODE = 255
ABS_MAX = 65535  # faixa absoluta; mapeia 0..ABS_MAX -> largura/altura da tela

# ioctls (linux/uinput.h)
# Números de comandos ioctl do kernel (vêm do arquivo linux/uinput.h). Cada um configura uma parte do dispositivo.
UI_DEV_CREATE = 0x5501
UI_DEV_DESTROY = 0x5502
UI_DEV_SETUP = 0x405C5503
UI_ABS_SETUP = 0x401C5504
UI_SET_EVBIT = 0x40045564
UI_SET_KEYBIT = 0x40045565
UI_SET_RELBIT = 0x40045566
UI_SET_ABSBIT = 0x40045567
# Formato binário de UM evento de entrada: tempo, tipo, código e valor (ex.: tecla 30 apertada = 1).
_EVENT = struct.Struct("llHHi")
_ABS_SETUP = struct.Struct("Hxx6i")  # u16 code + pad + input_absinfo(value,min,max,fuzz,flat,res)

# Trava: duas threads não podem escrever eventos ao mesmo tempo (as teclas sairiam embaralhadas).
_lock = threading.Lock()
_fd: int | None = None
_abs_fd: int | None = None


# Podemos usar o /dev/uinput? (o arquivo existe e temos permissão de escrita).
def available() -> bool:
    return os.path.exists(UINPUT_PATH) and os.access(UINPUT_PATH, os.W_OK)


# Cria o teclado+mouse virtual: abre /dev/uinput, liga cada tecla/botão com ioctl e manda CREATE.
def _create() -> int:
    fd = os.open(UINPUT_PATH, os.O_WRONLY | os.O_NONBLOCK)
    try:
        fcntl.ioctl(fd, UI_SET_EVBIT, EV_KEY)
        fcntl.ioctl(fd, UI_SET_EVBIT, EV_REL)
        for code in range(1, MAX_KEYCODE):
            fcntl.ioctl(fd, UI_SET_KEYBIT, code)
        for code in (BTN_LEFT, BTN_RIGHT, BTN_MIDDLE):
            fcntl.ioctl(fd, UI_SET_KEYBIT, code)
        fcntl.ioctl(fd, UI_SET_RELBIT, REL_X)
        fcntl.ioctl(fd, UI_SET_RELBIT, REL_Y)
        # struct uinput_setup { input_id {bustype, vendor, product, version}; char name[80]; u32 ff_effects_max }
        setup = struct.pack("HHHH80sI", BUS_VIRTUAL, 0x1209, 0x7011, 1, DEVICE_NAME, 0)
        fcntl.ioctl(fd, UI_DEV_SETUP, setup)
        fcntl.ioctl(fd, UI_DEV_CREATE)
    except OSError:
        os.close(fd)
        raise
    time.sleep(SETTLE_SECONDS)
    return fd


def _device() -> int:
    global _fd
    if _fd is None:
        _fd = _create()
    return _fd


# Segundo dispositivo: um ponteiro ABSOLUTO (0..65535 em cada eixo = a tela inteira), como uma mesa digitalizadora.
# Permite pular direto para um pixel, sem a aceleração do mouse atrapalhar.
def _create_abs() -> int:
    """Segundo mouse: ponteiro de posição ABSOLUTA (como o tablet do QEMU).
    O libinput mapeia 0..ABS_MAX direto para a tela, então o cursor salta para o
    pixel exato sem aceleração e sem loop de correção — bem mais rápido."""
    fd = os.open(UINPUT_PATH, os.O_WRONLY | os.O_NONBLOCK)
    try:
        fcntl.ioctl(fd, UI_SET_EVBIT, EV_KEY)
        fcntl.ioctl(fd, UI_SET_EVBIT, EV_ABS)
        for code in (BTN_LEFT, BTN_RIGHT, BTN_MIDDLE):
            fcntl.ioctl(fd, UI_SET_KEYBIT, code)
        for code in (ABS_X, ABS_Y):
            fcntl.ioctl(fd, UI_SET_ABSBIT, code)
            # input_absinfo: value=0, min=0, max=ABS_MAX, fuzz=0, flat=0, resolution=0
            fcntl.ioctl(fd, UI_ABS_SETUP, _ABS_SETUP.pack(code, 0, 0, ABS_MAX, 0, 0, 0))
        setup = struct.pack("HHHH80sI", BUS_VIRTUAL, 0x1209, 0x7012, 1, ABS_DEVICE_NAME, 0)
        fcntl.ioctl(fd, UI_DEV_SETUP, setup)
        fcntl.ioctl(fd, UI_DEV_CREATE)
    except OSError:
        os.close(fd)
        raise
    time.sleep(ABS_SETTLE_SECONDS)
    return fd


def _abs_device() -> int:
    global _abs_fd
    if _abs_fd is None:
        _abs_fd = _create_abs()
    return _abs_fd


# Escreve eventos no dispositivo e termina com um SYN ("pronto, pode processar").
def _emit(events: list[tuple[int, int, int]], fd: int | None = None) -> None:
    fd = _device() if fd is None else fd
    now = time.time()
    sec, usec = int(now), int((now % 1) * 1_000_000)
    data = b"".join(_EVENT.pack(sec, usec, kind, code, value) for kind, code, value in events)
    data += _EVENT.pack(sec, usec, EV_SYN, SYN_REPORT, 0)
    os.write(fd, data)


# Converte o pixel (x, y) para a escala 0..65535 e salta o cursor para lá.
def move_abs(x: int, y: int, screen_w: int, screen_h: int) -> None:
    """Salta o cursor para o pixel (x, y) da tela, via o ponteiro absoluto. Sem correção."""
    ax = max(0, min(ABS_MAX, round(x * ABS_MAX / max(1, screen_w - 1))))
    ay = max(0, min(ABS_MAX, round(y * ABS_MAX / max(1, screen_h - 1))))
    with _lock:
        _emit([(EV_ABS, ABS_X, ax), (EV_ABS, ABS_Y, ay)], fd=_abs_device())


def click_abs(button: int = BTN_LEFT) -> None:
    """Pressiona e solta um botão no ponteiro absoluto (clique onde o cursor está)."""
    with _lock:
        _emit([(EV_KEY, button, 1)], fd=_abs_device())
        _emit([(EV_KEY, button, 0)], fd=_abs_device())


# Aperta (down=True) ou solta uma lista de códigos de tecla do Linux (evdev).
def keys(codes: list[int], down: bool) -> None:
    """Aperta (down=True) ou solta códigos evdev (teclas ou BTN_*)."""
    with _lock:
        for code in codes:  # um SYN por tecla: alguns jogos ignoram várias teclas no mesmo quadro
            _emit([(EV_KEY, code, 1 if down else 0)])


# Movimento RELATIVO ("anda dx, dy"): é o que jogos usam para girar a câmera.
def move(dx: int, dy: int) -> None:
    with _lock:
        _emit([(EV_REL, REL_X, int(dx)), (EV_REL, REL_Y, int(dy))])


# Remove o ponteiro absoluto: com ele ligado, jogos como o Minecraft não giram a câmera.
def close_abs() -> None:
    """Destrói só o ponteiro absoluto. Necessário antes de controlar a câmera no jogo:
    com o dispositivo absoluto vivo, o Minecraft não recebe o movimento relativo da câmera."""
    global _abs_fd
    with _lock:
        if _abs_fd is not None:
            try:
                fcntl.ioctl(_abs_fd, UI_DEV_DESTROY)
            finally:
                os.close(_abs_fd)
                _abs_fd = None


def close() -> None:
    global _fd, _abs_fd
    with _lock:
        for attr, cur in (("_fd", _fd), ("_abs_fd", _abs_fd)):
            if cur is not None:
                try:
                    fcntl.ioctl(cur, UI_DEV_DESTROY)
                finally:
                    os.close(cur)
                    globals()[attr] = None
