"""Blocos de um chunk em qualquer formato salvo do Minecraft (1.12 até 26.x) — só leitura.

Cada época guardou os blocos de um jeito:
  até 1.12        seção com "Blocks" (1 número por bloco) + "Data" (a variação, meio byte por bloco)
  1.13 a 1.17     seção com "Palette" + "BlockStates" (índices na paleta, espremidos em números de 64 bits)
  1.18 em diante  seção com "block_states": {"palette", "data"}
  26.x            igual ao 1.18, mas cada entrada da paleta pode vir como texto, {"": texto}
                  ou {"id": ..., "properties": {...}} (antes era sempre {"Name": ..., "Properties": ...})
read_chunk devolve todos no mesmo jeito: seções com uma paleta de textos e os índices de cada bloco.

Velocidade: um mundo tem dezenas de milhares de chunks com 4096 blocos por seção. Laços em Python
bloco a bloco levavam ~100 s num mundo assim; aqui o trabalho pesado fica com operações que o Python
faz em C (bytes.translate, fatias de bytearray, memoryview, map) e cai para ~1/5 disso.
"""

from __future__ import annotations

import struct
import sys
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from tony.mc_legacy import legacy_state
from tony.nbt import NbtError

SECTION_BLOCKS = 4096  # 16 x 16 x 16
SECTION_HEIGHT = 16
LAYER_BLOCKS = 256     # blocos numa camada (16 x 16) de uma seção
ROW_BLOCKS = 16
MIN_BITS = 4           # cada índice usa no mínimo 4 bits
SPANNING_BEFORE = 2566  # DataVersion do 1.16: antes dele um índice podia começar num long e acabar no seguinte
LONG_MASK = (1 << 64) - 1
MAX_BYTE_INDEX = 256   # até 256 blocos diferentes, os índices cabem em bytes (mais leves e mais rápidos)
AIR = frozenset({"minecraft:air", "minecraft:cave_air", "minecraft:void_air"})
UNKNOWN = "tony:desconhecido"
# Tabelas para separar meio byte (nibble): os 4 bits de baixo e os 4 de cima de cada byte.
_LOW = bytes(b & 0x0F for b in range(256))
_HIGH = bytes(b >> 4 for b in range(256))
_SHIFT_UP = bytes((b << 4) & 0xFF for b in range(256))  # 0..15 -> 0..240: o meio byte vai para os 4 bits de cima
_LITTLE_ENDIAN = sys.byteorder == "little"
FORMAT_OLD, FORMAT_MID, FORMAT_NEW = "até 1.12", "1.13 a 1.17", "1.18+"


@dataclass(frozen=True)
class Section:
    """16x16x16 blocos. indices[i] aponta para palette; i = y*256 + z*16 + x (dentro da seção)."""

    y: int  # número da seção: blocos de y*16 a y*16+15
    palette: tuple[str, ...]
    indices: Sequence[int] | None  # None = a seção inteira é palette[0]

    def state_at(self, x: int, y: int, z: int) -> str:
        """Bloco na posição local (0 a 15 em cada eixo)."""
        if self.indices is None:
            return self.palette[0]
        return self.palette[self.indices[y * LAYER_BLOCKS + z * ROW_BLOCKS + x]]

    def stats(self) -> list[tuple[str, int, int, int]]:
        """(estado, quantos, camada mais baixa, camada mais alta) de cada bloco da seção."""
        if self.indices is None:
            return [(self.palette[0], SECTION_BLOCKS, 0, SECTION_HEIGHT - 1)]
        found = []
        backwards = None
        for index, count in Counter(self.indices).items():
            first = self.indices.index(index)  # a ordem é por camada: o 1º achado é o mais baixo
            if isinstance(self.indices, bytes):
                last = self.indices.rindex(index)
            else:
                backwards = backwards if backwards is not None else self.indices[::-1]
                last = len(self.indices) - 1 - backwards.index(index)
            found.append((self.palette[index], count, first // LAYER_BLOCKS, last // LAYER_BLOCKS))
        return found


@dataclass(frozen=True)
class ChunkBlocks:
    fmt: str
    data_version: int
    sections: tuple[Section, ...]
    block_entities: tuple[dict[str, Any], ...]

    def state_at(self, x: int, y: int, z: int) -> str:
        """Bloco na coluna local (x, z de 0 a 15) e altura y do mundo; ar se a seção não existe."""
        number = y // SECTION_HEIGHT
        for section in self.sections:
            if section.y == number:
                return section.state_at(x, y - number * SECTION_HEIGHT, z)
        return "minecraft:air"


def palette_state(entry: Any) -> str | None:
    """Uma entrada da paleta -> texto do estado, ex.: "minecraft:oak_stairs[facing=east,half=bottom]"."""
    if isinstance(entry, dict) and "Name" not in entry and "" in entry:
        entry = entry[""]  # 26.x: em listas mistas o texto vem embrulhado como {"": texto}
    if isinstance(entry, str):
        return entry if ":" in entry.split("[", 1)[0] else "minecraft:" + entry
    if not isinstance(entry, dict):
        return None
    name = entry.get("Name") or entry.get("id")  # 26.x: chaves em minúsculas
    if not name:
        return None
    props = entry.get("Properties") or entry.get("properties")
    if props:
        return name + "[" + ",".join(f"{k}={v}" for k, v in sorted(props.items())) + "]"
    return name


def block_name(state: str) -> str:
    """'minecraft:stone_brick_stairs[facing=east]' -> 'minecraft:stone_brick_stairs'."""
    return state.split("[", 1)[0]


# ---------------------------------------------------------------- índices espremidos em bits
def _nibble_bytes(raw: bytes) -> bytearray:
    """Meio byte por bloco: o bloco de número par usa os 4 bits de baixo, o ímpar os 4 de cima."""
    out = bytearray(len(raw) * 2)
    out[0::2] = raw.translate(_LOW)
    out[1::2] = raw.translate(_HIGH)
    return out


def _nibbles(raw: bytes) -> list[int]:
    return list(_nibble_bytes(raw))


def unpack_indices(longs: Sequence[int], palette_size: int, total: int = SECTION_BLOCKS) -> list[int]:
    """Índices da paleta empacotados em longs (formato 1.16+: um valor nunca cruza dois longs)."""
    bits = max(MIN_BITS, (palette_size - 1).bit_length())
    if bits in (4, 8):
        # Caso mais comum (até 16 blocos diferentes = 4 bits): os valores caem certinho dentro dos
        # bytes de cada long, do bit mais baixo para o mais alto (= ordem "little-endian").
        raw = struct.pack(f"<{len(longs)}Q", *(value & LONG_MASK for value in longs))
        return list(raw[:total]) if bits == 8 else _nibbles(raw)[:total]
    per_long, mask = 64 // bits, (1 << bits) - 1
    shifts = range(0, per_long * bits, bits)
    return [(value >> shift) & mask for value in (v & LONG_MASK for v in longs) for shift in shifts][:total]


def unpack_spanning(longs: Sequence[int], bits: int, total: int = SECTION_BLOCKS) -> list[int]:
    """Índices empacotados no formato 1.13 a 1.15: um valor pode começar num long e terminar no próximo."""
    mask = (1 << bits) - 1
    values: list[int] = []
    pending, have = 0, 0  # bits ainda não usados, vindos dos longs já lidos
    for value in longs:
        pending |= (value & LONG_MASK) << have
        have += 64
        while have >= bits and len(values) < total:
            values.append(pending & mask)
            pending >>= bits
            have -= bits
    return values


def _palette_section(y: int, palette: Sequence[Any], data: Sequence[int] | None, spanning: bool) -> Section:
    states = tuple(palette_state(entry) or UNKNOWN for entry in palette)
    if len(states) == 1 or not data:
        return Section(y, states, None)
    if spanning:
        indices = unpack_spanning(data, max(MIN_BITS, (len(states) - 1).bit_length()))
    else:
        indices = unpack_indices(data, len(states))
    return Section(y, states, indices)


# ---------------------------------------------------------------- 1.12: número do bloco + variação
def _legacy_plain(blocks: bytes) -> tuple[tuple[str, ...], Sequence[int]]:
    """Nenhuma variação (ex.: mundo plano): o próprio byte do bloco vira o índice."""
    present = sorted(set(blocks))
    position = {block: i for i, block in enumerate(present)}
    return tuple(legacy_state(block, 0) for block in present), blocks.translate(bytes(position.get(b, 0) for b in range(256)))


def _split_code(code: int) -> tuple[int, int]:
    """Número de 16 bits de _legacy_pairs -> (número do bloco, variação)."""
    low, high = (code & 0xFF, code >> 8) if _LITTLE_ENDIAN else (code >> 8, code & 0xFF)
    return low | ((high >> 4) << 8), high & 0x0F


def _legacy_pairs(blocks: bytes, data: bytes, add: bytes | None) -> tuple[tuple[str, ...], Sequence[int]]:
    """Com variações: cada bloco vira UM número de 16 bits, sem laço em Python.

    Byte de baixo = número do bloco; byte de cima = Add (4 bits de cima: blocos acima de 255, de mods)
    + a variação (4 bits de baixo). O "|" de dois números gigantes junta os meios-bytes de uma vez.
    """
    high = _nibble_bytes(data)
    if add:
        extra = _nibble_bytes(add).translate(_SHIFT_UP)
        high = (int.from_bytes(high, "big") | int.from_bytes(extra, "big")).to_bytes(len(high), "big")
    pairs = bytearray(SECTION_BLOCKS * 2)
    pairs[0::2] = blocks
    pairs[1::2] = high
    codes = memoryview(pairs).cast("H")  # 2 bytes por bloco, na ordem de bytes deste PC
    present = sorted(set(codes))
    position = {code: i for i, code in enumerate(present)}
    pick = position.__getitem__
    indices = bytes(map(pick, codes)) if len(present) <= MAX_BYTE_INDEX else list(map(pick, codes))
    return tuple(legacy_state(*_split_code(code)) for code in present), indices


def _legacy_any(blocks: bytes, data: bytes, add: bytes | None) -> tuple[tuple[str, ...], Sequence[int]]:
    """Seção fora do tamanho padrão (arquivo estranho): bloco a bloco, o jeito lento e tolerante."""
    ids: Sequence[int] = blocks if not add else [b | (h << 8) for b, h in zip(blocks, _nibbles(add))]
    keys: dict[tuple[int, int], int] = {}
    indices = [keys.setdefault(key, len(keys)) for key in zip(ids, _nibbles(data))]
    return tuple(legacy_state(block, meta) for block, meta in keys), indices


def _legacy_section(y: int, section: dict[str, Any]) -> Section:
    blocks: bytes = section["Blocks"]
    data: bytes = section.get("Data") or bytes(SECTION_BLOCKS // 2)
    add: bytes | None = section.get("Add")
    if add is not None and add.count(0) == len(add):
        add = None  # conversores de mundo gravam um Add todo zerado: é o mesmo que não ter
    if len(blocks) != SECTION_BLOCKS or len(data) != SECTION_BLOCKS // 2 or (add and len(add) != SECTION_BLOCKS // 2):
        palette, indices = _legacy_any(blocks, data, add)
    elif not add and data.count(0) == len(data):
        palette, indices = _legacy_plain(blocks)
    else:
        palette, indices = _legacy_pairs(blocks, data, add)
    return Section(y, palette, None if len(palette) == 1 else indices)


def read_chunk(chunk: dict[str, Any]) -> ChunkBlocks:
    """Todas as seções de um chunk lido pelo tony.nbt, em qualquer formato."""
    version = int(chunk.get("DataVersion", 0))
    if "sections" in chunk:
        sections = []
        for section in chunk["sections"] or []:
            states = section.get("block_states") or {}
            if states.get("palette"):
                sections.append(_palette_section(int(section["Y"]), states["palette"], states.get("data"), False))
        return ChunkBlocks(FORMAT_NEW, version, tuple(sections), tuple(chunk.get("block_entities") or ()))
    level = chunk.get("Level")
    if not isinstance(level, dict):
        raise NbtError(f"chunk em formato desconhecido (chaves: {sorted(chunk)[:8]})")
    raw = level.get("Sections") or []
    old = not any("Palette" in section for section in raw)
    sections = []
    for section in raw:
        if old and section.get("Blocks") is not None:
            sections.append(_legacy_section(int(section["Y"]), section))
        elif section.get("Palette"):
            spanning = version < SPANNING_BEFORE
            sections.append(_palette_section(int(section["Y"]), section["Palette"], section.get("BlockStates"), spanning))
    fmt = FORMAT_OLD if old else FORMAT_MID
    return ChunkBlocks(fmt, version, tuple(sections), tuple(level.get("TileEntities") or ()))
