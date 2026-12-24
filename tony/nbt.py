"""Leitor de NBT (formato de dados do Minecraft) e de arquivos de região .mca — Python puro, só leitura."""

from __future__ import annotations

import gzip
import re
import struct
import zlib
from collections.abc import Iterable
from pathlib import Path
from typing import Any

# Arquivos .mca são divididos em "setores" de 4096 bytes; cada região guarda 32x32 = 1024 chunks.
SECTOR_BYTES = 4096
CHUNKS_PER_REGION = 1024
REGION_SIDE = 32
EXTERNAL_FLAG = 0x80  # bit no tipo de compressão: os dados do chunk estão num arquivo .mcc separado
# Tipo de compressão (número no arquivo) -> função que descomprime. 3 = sem compressão (lambda devolve igual).
_COMPRESSION = {1: gzip.decompress, 2: zlib.decompress, 3: lambda data: data}


class NbtError(ValueError):
    pass


# Formatos de número já "compilados" uma vez só (um chunk tem centenas de milhares de leituras).
# ">i" = inteiro de 4 bytes "big-endian" (byte mais alto primeiro), como o Minecraft grava.
_BYTE, _USHORT, _INT, _LIST_HEAD = struct.Struct(">b"), struct.Struct(">H"), struct.Struct(">i"), struct.Struct(">bi")
_SIMPLE = {1: _BYTE, 2: struct.Struct(">h"), 3: _INT, 4: struct.Struct(">q"), 5: struct.Struct(">f"), 6: struct.Struct(">d")}
_ARRAY_ITEMS = {11: "i", 12: "q"}  # tag -> tipo de cada número da lista


# Lê bytes em sequência, como uma "agulha" andando pelo arquivo (self.pos = posição atual).
class _Reader:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.pos = 0

    def take(self, packer: struct.Struct) -> tuple:
        """Lê um ou mais números no formato `packer` e anda a agulha."""
        end = self.pos + packer.size
        if end > len(self.data):
            raise NbtError("NBT truncado")
        values = packer.unpack_from(self.data, self.pos)
        self.pos = end
        return values

    def string(self) -> str:
        (length,) = self.take(_USHORT)
        raw = self.data[self.pos:self.pos + length]
        self.pos += length
        return raw.decode("utf-8", errors="replace")

    def array(self, item: str) -> list[int]:
        (count,) = self.take(_INT)
        return list(self.take(struct.Struct(f">{count}{item}"))) if count > 0 else []

    # Cada valor NBT começa com um número de "tag" dizendo o tipo (1=byte, 8=texto, 9=lista, 10=dicionário...).
    # Listas e dicionários chamam payload de novo para cada item: isso é RECURSÃO (a função chama a si mesma).
    def payload(self, tag: int) -> Any:
        simple = _SIMPLE.get(tag)
        if simple is not None:
            return self.take(simple)[0]
        if tag == 7:
            (count,) = self.take(_INT)
            raw = self.data[self.pos:self.pos + count]
            self.pos += count
            return raw
        if tag == 8:
            return self.string()
        if tag == 9:
            item_tag, count = self.take(_LIST_HEAD)
            return [self.payload(item_tag) for _ in range(max(count, 0))]
        if tag == 10:
            result: dict[str, Any] = {}
            while True:
                (child,) = self.take(_BYTE)
                if child == 0:
                    return result
                name = self.string()
                result[name] = self.payload(child)
        if tag in _ARRAY_ITEMS:
            return self.array(_ARRAY_ITEMS[tag])
        raise NbtError(f"tag NBT desconhecida: {tag}")


# Ponto de entrada: bytes NBT -> dicionário Python.
def parse(data: bytes) -> dict[str, Any]:
    """NBT sem compressão -> dict (a raiz é sempre um compound)."""
    reader = _Reader(data)
    (tag,) = reader.take(_BYTE)
    if tag != 10:
        raise NbtError("a raiz do NBT não é um compound")
    reader.string()  # nome da raiz (vazio)
    return reader.payload(10)


# b"\x1f\x8b" são os 2 primeiros bytes de todo arquivo gzip: se aparecerem, descomprimimos antes.
def read_file(path: Path) -> dict[str, Any]:
    """level.dat / playerdata (gzip) ou NBT puro."""
    raw = path.read_bytes()
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    return parse(raw)


def region_xz(path: Path) -> tuple[int, int]:
    """(x, z) da região pelo nome do arquivo: r.-1.0.mca -> (-1, 0)."""
    match = re.fullmatch(r"r\.(-?\d+)\.(-?\d+)\.mca", path.name)
    if not match:
        raise NbtError(f"nome de região inesperado: {path.name}")
    return int(match.group(1)), int(match.group(2))


# Bytes NBT (já descomprimidos) do chunk número `index` da região; None = o chunk não existe.
# Os primeiros 4096 bytes da região são um índice dizendo em que "setor" cada chunk começa.
def _chunk_bytes(data: bytes, index: int, path: Path) -> bytes | None:
    offset = int.from_bytes(data[index * 4:index * 4 + 3], "big")
    if offset == 0:
        return None
    start = offset * SECTOR_BYTES
    if start + 5 > len(data):
        raise NbtError("o índice da região aponta para fora do arquivo")
    length = int.from_bytes(data[start:start + 4], "big")
    compression = data[start + 4]
    payload = data[start + 5:start + 4 + length]
    if compression & EXTERNAL_FLAG:  # chunk grande demais: os dados ficam num arquivo c.X.Z.mcc ao lado
        rx, rz = region_xz(path)
        cx, cz = rx * REGION_SIDE + index % REGION_SIDE, rz * REGION_SIDE + index // REGION_SIDE
        payload = path.with_name(f"c.{cx}.{cz}.mcc").read_bytes()
        compression &= ~EXTERNAL_FLAG
    decompress = _COMPRESSION.get(compression)
    if decompress is None:
        raise NbtError(f"compressão {compression} não suportada (4 = lz4)")
    return decompress(payload)


# Gerador (usa "yield"): entrega um chunk por vez em vez de montar uma lista enorme na memória.
def region_entries(path: Path):
    """Gera (x_local, z_local, nbt ou None, erro ou None) de TODO chunk listado na região.

    Nenhum chunk é pulado calado: se um não abre, ele vem com o erro (a varredura conta e mostra).
    """
    data = path.read_bytes()
    if len(data) < SECTOR_BYTES:
        return
    for index in range(CHUNKS_PER_REGION):
        x, z = index % REGION_SIDE, index // REGION_SIDE
        try:
            raw = _chunk_bytes(data, index, path)
            if raw is not None:
                yield x, z, parse(raw), None
        except (NbtError, zlib.error, OSError, EOFError) as exc:
            yield x, z, None, f"{type(exc).__name__}: {exc}"


def region_chunks(path: Path):
    """Gera (chunk_x_local, chunk_z_local, nbt) de cada chunk que abre num arquivo r.X.Z.mca."""
    for x, z, chunk, _error in region_entries(path):
        if chunk is not None:
            yield x, z, chunk


def region_chunks_at(path: Path, wanted: Iterable[tuple[int, int]]) -> dict[tuple[int, int], dict[str, Any]]:
    """Só os chunks pedidos (x, z locais, de 0 a 31) lendo a região uma vez; os que não existem ficam de fora."""
    data = path.read_bytes()
    found: dict[tuple[int, int], dict[str, Any]] = {}
    if len(data) < SECTOR_BYTES:
        return found
    for x, z in set(wanted):
        raw = _chunk_bytes(data, z * REGION_SIDE + x, path)
        if raw is not None:
            found[(x, z)] = parse(raw)
    return found
