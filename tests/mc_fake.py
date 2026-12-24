"""Mundos de mentira para os testes do Minecraft: um mini escritor de NBT, chunks e arquivos de região.

Não é teste (o pytest só coleta test_*.py): os arquivos de teste importam daqui.
"""

import gzip
import struct
import zlib

SECTION_BLOCKS = 4096


def _name(text):
    raw = text.encode()
    return struct.pack(">H", len(raw)) + raw


def _payload(value):
    if isinstance(value, dict):
        return b"".join(_tag(v) + _name(k) + _payload(v) for k, v in value.items()) + b"\x00"
    if isinstance(value, bytes):
        return struct.pack(">i", len(value)) + value
    if isinstance(value, str):
        return _name(value)
    if isinstance(value, float):
        return struct.pack(">d", value)
    if isinstance(value, int):
        return struct.pack(">i", value)
    if isinstance(value, tuple):  # ("list", itens) ou ("longs", números)
        kind, items = value
        if kind == "longs":
            return struct.pack(">i", len(items)) + b"".join(struct.pack(">q", v) for v in items)
        item_tag = _tag(items[0]) if items else b"\x00"
        return item_tag + struct.pack(">i", len(items)) + b"".join(_payload(i) for i in items)
    raise TypeError(value)


def _tag(value):
    if isinstance(value, dict):
        return b"\x0a"
    if isinstance(value, bytes):
        return b"\x07"
    if isinstance(value, str):
        return b"\x08"
    if isinstance(value, float):
        return b"\x06"
    if isinstance(value, tuple):
        return b"\x0c" if value[0] == "longs" else b"\x09"
    return b"\x03"


def nbt_root(value):
    """dict -> bytes NBT (raiz compound sem nome), como os arquivos do jogo."""
    return b"\x0a" + _name("") + _payload(value)


def _signed(value):
    return value - (1 << 64) if value >= 1 << 63 else value  # long com sinal, como no jogo


def pack_longs(indices, bits):
    """Formato 1.16+: cada long guarda 64 // bits índices; um índice nunca cruza dois longs."""
    per_long = 64 // bits
    longs = []
    for start in range(0, len(indices), per_long):
        value = 0
        for offset, index in enumerate(indices[start:start + per_long]):
            value |= index << (offset * bits)
        longs.append(_signed(value))
    return longs


def pack_spanning(indices, bits):
    """Formato 1.13 a 1.15: os bits seguem corridos, um índice pode começar num long e acabar no próximo."""
    big = 0
    for position, index in enumerate(indices):
        big |= index << (position * bits)
    count = -(-len(indices) * bits // 64)
    return [_signed((big >> (64 * i)) & ((1 << 64) - 1)) for i in range(count)]


def ore_chunk(cx, cz, ores):
    """Chunk com uma seção (Y=-4, blocos -64..-49) de pedra e diamantes nas posições locais pedidas."""
    indices = [0] * SECTION_BLOCKS
    for x, y, z in ores:
        indices[((y + 64) * 16 + z) * 16 + x] = 1
    section = {"Y": -4, "block_states": {"palette": ("list", [{"Name": "minecraft:stone"},
                                                              {"Name": "minecraft:deepslate_diamond_ore"}]),
                                         "data": ("longs", pack_longs(indices, 4))}}
    return nbt_root({"xPos": cx, "zPos": cz, "sections": ("list", [section])})


def modern_chunk(cx, cz, layers, blocks=None, palette_form=str, entities=()):
    """Chunk 1.18+/26.x com a seção Y=0: `layers` = {y: bloco da camada inteira}, `blocks` = {(x, y, z): bloco}.

    palette_form muda como cada entrada da paleta é gravada (texto, {"Name": ...}, {"": ...}...).
    """
    states = ["minecraft:air"]
    indices = [0] * SECTION_BLOCKS
    placed = [((x, y, z), state) for y, state in layers.items() for x in range(16) for z in range(16)]
    for (x, y, z), state in placed + list((blocks or {}).items()):
        if state not in states:
            states.append(state)
        indices[(y * 16 + z) * 16 + x] = states.index(state)
    bits = max(4, (len(states) - 1).bit_length())
    section = {"Y": 0, "block_states": {"palette": ("list", [palette_form(s) for s in states]),
                                        "data": ("longs", pack_longs(indices, bits))}}
    return nbt_root({"DataVersion": 5136, "xPos": cx, "zPos": cz, "sections": ("list", [section]),
                     "block_entities": ("list", list(entities))})


def write_region(path, chunks):
    """Arquivo r.X.Z.mca com os chunks {(x_local, z_local): bytes NBT}."""
    header, body, sector = bytearray(8192), bytearray(), 2
    for (lx, lz), raw in chunks.items():
        data = zlib.compress(raw)
        blob = struct.pack(">I", len(data) + 1) + b"\x02" + data
        blob += b"\x00" * (-len(blob) % 4096)
        index = lz * 32 + lx
        header[index * 4:index * 4 + 4] = sector.to_bytes(3, "big") + bytes([len(blob) // 4096])
        body += blob
        sector += len(blob) // 4096
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(bytes(header) + bytes(body))


def write_level(world, data):
    """level.dat (gzip) com o conteúdo `data` dentro de "Data"."""
    world.mkdir(parents=True, exist_ok=True)
    (world / "level.dat").write_bytes(gzip.compress(nbt_root({"Data": data})))
