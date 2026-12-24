"""Testa o teclado virtual nativo do Wayland (tony/wl_keyboard.py) sem abrir socket de verdade.

O caminho que fala com o compositor é verificado ao vivo; aqui cobrimos as partes puras: tabelas de
teclas, geração do keymap XKB, empacotamento do protocolo e as recusas rápidas (antes de qualquer rede).
"""

import struct

from tony import wl_keyboard


def _boom():
    raise AssertionError("não deveria abrir o socket neste caso")


def test_tables_cover_shortcuts_and_ascii():
    # Atalhos comuns e todo o ASCII imprimível têm código; mouse/acento não entram.
    for name in ("ctrl", "shift", "alt", "super", "enter", "escape", "space", "w", "1", "f5"):
        assert name in wl_keyboard.NAME_CODE
    for char in "abcXYZ0129 !@/.,-_":
        assert char in wl_keyboard.CHAR_CODE
    assert "mouse_left" not in wl_keyboard.NAME_CODE


def test_same_keysym_shares_one_code():
    # "space" (nome) e ' ' (caractere) são o mesmo keysym -> mesmo código; idem letra 'a'.
    assert wl_keyboard.NAME_CODE["space"] == wl_keyboard.CHAR_CODE[" "]
    assert wl_keyboard.NAME_CODE["a"] == wl_keyboard.CHAR_CODE["a"]
    assert wl_keyboard.NAME_CODE["enter"] == wl_keyboard.NAME_CODE["return"]


def test_codes_are_unique_and_start_at_one():
    codes = sorted(set(wl_keyboard.NAME_CODE.values()) | set(wl_keyboard.CHAR_CODE.values()))
    assert codes[0] == 1
    assert codes == list(range(1, len(codes) + 1))  # contíguos, sem buracos


def test_keymap_text_is_well_formed():
    text = wl_keyboard._keymap_text().decode()
    assert text.startswith("xkb_keymap {")
    assert 'include "complete"' in text
    assert f"maximum = {len(wl_keyboard._KEYSYMS) + 8};" in text
    assert "key <K1> {[" in text  # primeira tecla declarada


def test_str_arg_is_length_prefixed_and_padded():
    packed = wl_keyboard._str_arg("wl_seat")
    length = struct.unpack("=I", packed[:4])[0]
    assert length == len("wl_seat") + 1  # inclui o \0
    assert len(packed) % 4 == 0  # enchido até múltiplo de 4


def test_header_encodes_size_and_opcode():
    body = struct.pack("=I", 7)
    header = wl_keyboard._header(42, 3, body)
    obj, size_op = struct.unpack("=II", header[:8])
    assert obj == 42
    assert size_op >> 16 == 12  # 8 (cabeçalho) + 4 (corpo)
    assert size_op & 0xFFFF == 3


def test_keys_by_name_rejects_unknown_without_touching_socket(monkeypatch):
    # Nome que não é tecla nem botão conhecido: recusa na hora, sem tentar conectar.
    monkeypatch.setattr(wl_keyboard, "_keyboard", _boom)
    assert wl_keyboard.keys_by_name(["ctrl", "desconhecida"], True) is False
    assert wl_keyboard.keys_by_name(["tecla_inexistente"], True) is False


def test_type_text_rejects_accents_without_touching_socket(monkeypatch):
    monkeypatch.setattr(wl_keyboard, "_keyboard", _boom)
    assert wl_keyboard.type_text("ação") is False  # 'ç'/'ã' não estão na tabela ASCII


def _fake_vk(mode="fake"):
    """Instância de VirtualKeyboard SEM socket: grava as mensagens enviadas em .sent."""
    kb = wl_keyboard.VirtualKeyboard.__new__(wl_keyboard.VirtualKeyboard)
    kb._mode = mode
    kb._target = 5
    kb._time = 0
    kb.sent = []
    kb._send = lambda data, fd=None: kb.sent.append(data)
    kb._flush = lambda: None
    return kb


def _opcode(frame):
    return struct.unpack("=II", frame[:8])[1] & 0xFFFF


def test_fixed_is_24_8_point():
    assert wl_keyboard._fixed(1.5) == struct.pack("=i", 384)  # 1.5 * 256


def test_mouse_only_in_fake_mode():
    assert _fake_vk("vk").move_rel(3, 4) is False      # zwp não faz mouse
    assert _fake_vk("vk").click("left", True) is False
    kb = _fake_vk("fake")
    assert kb.move_rel(3, 4) is True
    assert _opcode(kb.sent[-1]) == wl_keyboard._OP_FAKE_MOTION


def test_fake_button_click_emits_button_opcode():
    kb = _fake_vk("fake")
    assert kb.click("right", True) is True
    assert _opcode(kb.sent[-1]) == wl_keyboard._OP_FAKE_BUTTON


def test_tap_names_mixes_keys_and_mouse_in_fake_mode():
    kb = _fake_vk("fake")
    assert kb.tap_names(["ctrl", "mouse_left"], True) is True
    opcodes = [_opcode(f) for f in kb.sent]
    assert wl_keyboard._OP_FAKE_KEY in opcodes and wl_keyboard._OP_FAKE_BUTTON in opcodes


def test_tap_names_rejects_mouse_in_vk_mode():
    kb = _fake_vk("vk")
    assert kb.tap_names(["mouse_left"], True) is False
    assert kb.sent == []  # nada enviado: valida tudo antes


def test_available_follows_env(monkeypatch, tmp_path):
    sock = tmp_path / "wayland-0"
    sock.write_text("")
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    assert wl_keyboard.available() is True
    monkeypatch.delenv("WAYLAND_DISPLAY")
    assert wl_keyboard.available() is False
