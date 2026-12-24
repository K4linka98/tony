"""Mundos do Minecraft salvos no PC: o mundo mais novo, posição e inventário do jogador, e onde estão os minérios.

Só lê arquivos (nunca altera um mundo). Funciona com mundos locais (um jogador); servidores
não guardam o mundo no PC do usuário.
"""

from __future__ import annotations

import math
import re
import time
from pathlib import Path
from typing import Any

from tony.errors import TonyError
from tony.mc_chunks import block_name, read_chunk
from tony.nbt import NbtError, read_file, region_chunks
from tony.textutil import fold

SAVES_DIR = Path.home() / ".minecraft" / "saves"  # padrão; outras instalações abaixo
# O Minecraft pode estar instalado de várias formas (padrão, flatpak, snap, launcher baixado à parte).
_SAVES_CANDIDATES = (
    Path.home() / ".minecraft" / "saves",
    Path.home() / ".var" / "app" / "com.mojang.Minecraft" / ".minecraft" / "saves",
    Path.home() / "snap" / "minecraft" / "current" / ".minecraft" / "saves",
    Path.home() / "Downloads" / "Minecraft" / ".minecraft" / "saves",
)


# Todas as pastas de mundos salvos que existem neste PC.
def saves_dirs() -> list[Path]:
    """Todas as pastas 'saves' que existem neste PC (padrão, flatpak, snap, launcher baixado)."""
    dirs = []
    for cand in (SAVES_DIR, *_SAVES_CANDIDATES):
        if cand.is_dir() and cand not in dirs:
            dirs.append(cand)
    return dirs
DEFAULT_RADIUS_CHUNKS = 10
MAX_RESULTS = 20
WORLD_POLL_SECONDS = 2.0
# Minério falado -> nomes dos blocos no jogo (normal e "deepslate", a versão das camadas fundas).
ORES = {
    "diamante": ("minecraft:diamond_ore", "minecraft:deepslate_diamond_ore"),
    "ferro": ("minecraft:iron_ore", "minecraft:deepslate_iron_ore"),
    "ouro": ("minecraft:gold_ore", "minecraft:deepslate_gold_ore", "minecraft:nether_gold_ore"),
    "carvao": ("minecraft:coal_ore", "minecraft:deepslate_coal_ore"),
    "esmeralda": ("minecraft:emerald_ore", "minecraft:deepslate_emerald_ore"),
    "redstone": ("minecraft:redstone_ore", "minecraft:deepslate_redstone_ore"),
    "lapis": ("minecraft:lapis_ore", "minecraft:deepslate_lapis_ore"),
    "cobre": ("minecraft:copper_ore", "minecraft:deepslate_copper_ore"),
    "netherita": ("minecraft:ancient_debris",),
}
ORE_ITEMS = {"diamante": "minecraft:diamond", "ferro": "minecraft:raw_iron", "ouro": "minecraft:raw_gold",
             "carvao": "minecraft:coal", "esmeralda": "minecraft:emerald", "redstone": "minecraft:redstone",
             "lapis": "minecraft:lapis_lazuli", "cobre": "minecraft:raw_copper", "netherita": "minecraft:ancient_debris"}


# Normaliza o nome falado ("diamantes" -> "diamante").
def ore_key(name: str) -> str:
    folded = fold(name)
    for key in ORES:
        if folded.startswith(key[:5]):
            return key
    raise TonyError(f"Não conheço o minério '{name}'.", "Minérios: " + ", ".join(ORES))


# ---------------------------------------------------------------- mundos
def worlds() -> list[Path]:
    found = [d for saves in saves_dirs() for d in saves.iterdir() if (d / "level.dat").exists()]
    return sorted(found, key=lambda d: (d / "level.dat").stat().st_mtime, reverse=True)


# O mundo modificado mais recentemente (o que o jogador está usando).
def newest_world() -> Path:
    found = worlds()
    if not found:
        raise TonyError("Nenhum mundo do Minecraft salvo neste PC.", 'Crie um: tony "cria um novo mundo no minecraft".')
    return found[0]


def _level_name(world: Path) -> str:
    try:
        return str(_level(world).get("LevelName", ""))
    except TonyError:
        return ""  # level.dat ilegível: o mundo ainda pode ser achado pelo nome da pasta


def find_world(name: str | None = None) -> Path:
    """O mundo pelo nome da pasta (ou, se nenhuma bater, pelo nome no jogo); sem nome, o mais recente."""
    if not name:
        return newest_world()
    wanted = fold(name).strip()
    found = worlds()
    for world in found:  # primeiro a pasta: cópias de backup têm o mesmo nome no jogo que o original
        if fold(world.name) == wanted:
            return world
    for world in found:
        if fold(_level_name(world)) == wanted:
            return world
    raise TonyError(f"Não achei o mundo '{name}'.", "Mundos neste PC: " + ", ".join(w.name for w in found[:15]))


def game_dir(world: Path) -> Path:
    """Pasta do jogo (.minecraft) que guarda este mundo: tem logs/, versions/ e saves/."""
    return world.parent.parent


def game_version(world: Path) -> str | None:
    """Versão do jogo que salvou o mundo por último, ex.: "26.4"."""
    return (_level(world).get("Version") or {}).get("Name")


def commands_allowed(world: Path) -> bool:
    """O mundo aceita comandos (/fill, /function...)? É a opção "Permitir comandos"."""
    return bool(_level(world).get("allowCommands"))


# Espera aparecer uma pasta de mundo nova: prova de que o jogo realmente criou o mundo.
def wait_new_world(known: set[str], timeout: float) -> Path | None:
    """Espera surgir uma pasta de mundo que não existia antes (o jogo cria ao clicar em Criar)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for world in worlds():
            if world.name not in known:
                return world
        time.sleep(WORLD_POLL_SECONDS)
    return None


def _level(world: Path) -> dict[str, Any]:
    try:
        return read_file(world / "level.dat").get("Data", {})
    except (OSError, NbtError, EOFError) as exc:
        raise TonyError(f"Não consegui ler {world / 'level.dat'}: {exc}", "O jogo pode estar salvando; tente de novo.") from exc


# Onde ficam as regiões (.mca) do mundo normal. O Minecraft 26.x mudou de lugar:
#   antes: <mundo>/region      agora: <mundo>/dimensions/minecraft/overworld/region
REGION_DIRS = ("region", "dimensions/minecraft/overworld/region")
# Onde fica o arquivo de cada jogador: antes "playerdata", no 26.x "players/data".
PLAYER_DIRS = ("playerdata", "players/data")


# As 3 dimensões: mundo normal, Nether e End (pasta antiga e pasta do 26.x).
DIMENSION_DIRS = {
    "overworld": REGION_DIRS,
    "nether": ("DIM-1/region", "dimensions/minecraft/the_nether/region"),
    "end": ("DIM1/region", "dimensions/minecraft/the_end/region"),
}


def region_dir(world: Path) -> Path:
    """Pasta das regiões do mundo normal (formato antigo ou 26.x); a antiga se nenhuma existir."""
    for relative in REGION_DIRS:
        if (world / relative).is_dir():
            return world / relative
    return world / REGION_DIRS[0]


def dimension_dir(world: Path, dimension: str) -> Path | None:
    """Pasta das regiões de uma dimensão ("overworld", "nether", "end"); None se ela nunca foi visitada."""
    for relative in DIMENSION_DIRS[dimension]:
        if (world / relative).is_dir():
            return world / relative
    return None


def player_files(world: Path) -> list[Path]:
    """Arquivos .dat dos jogadores, do mais recente ao mais antigo (formato antigo ou 26.x)."""
    files = [f for relative in PLAYER_DIRS for f in (world / relative).glob("*.dat")]
    return sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)


def _player(world: Path) -> dict[str, Any]:
    player = _level(world).get("Player")
    if player:
        return player
    files = player_files(world)
    return read_file(files[0]) if files else {}


# Lê a posição do jogador no level.dat (só atualiza quando o jogo salva).
def player_position(world: Path) -> dict[str, Any]:
    """Posição salva do jogador (atualiza quando o jogo salva: ao pausar ou a cada ~5 min)."""
    player = _player(world)
    pos = player.get("Pos")
    if pos and len(pos) == 3:
        return {"x": round(pos[0], 1), "y": round(pos[1], 1), "z": round(pos[2], 1), "source": "save"}
    level = _level(world)
    spawn = level.get("spawn", {}).get("pos") or [level.get("SpawnX"), level.get("SpawnY"), level.get("SpawnZ")]
    if spawn and None not in spawn:
        return {"x": spawn[0], "y": spawn[1], "z": spawn[2], "source": "spawn"}
    raise TonyError("Não achei a posição do jogador no mundo salvo.", "Entre no mundo e espere ele salvar.")


# Quantos itens de um tipo o jogador tem no inventário salvo.
def inventory_count(world: Path, item: str) -> int:
    total = 0
    for stack in _player(world).get("Inventory", []):
        if stack.get("id") == item:
            total += int(stack.get("count", stack.get("Count", 1)))
    return total


# Em qual espaço da barra (0 a 8) há um item cujo id termina com `suffix` (ex.: "_pickaxe").
HOTBAR_SLOTS = range(9)


def hotbar_slot(world: Path, suffix: str) -> int | None:
    """Espaço da barra (0-8) com um item terminado em `suffix`, ou None. Lê o último salvamento."""
    for stack in _player(world).get("Inventory", []):
        slot = stack.get("Slot")
        if slot in HOTBAR_SLOTS and str(stack.get("id", "")).endswith(suffix):
            return int(slot)
    return None


# "Carimbo" do salvamento: a hora da última gravação do level.dat ou do arquivo do jogador.
# Se o carimbo mudou depois de pausar o jogo, o jogo terminou de gravar e dá para ler o inventário.
def save_stamp(world: Path) -> float:
    files = [world / "level.dat", *player_files(world)]
    return max((f.stat().st_mtime for f in files if f.exists()), default=0.0)


# ---------------------------------------------------------------- minérios
# Procura os blocos pedidos dentro de UM chunk (pedaço 16x16 do mundo), em qualquer formato (1.12 a 26.x).
def _chunk_hits(chunk: dict[str, Any], names: set[str], base_x: int, base_z: int) -> list[tuple[int, int, int]]:
    try:
        blocks = read_chunk(chunk)
    except ValueError:
        return []  # chunk sem blocos num formato conhecido (ex.: só entidades)
    hits = []
    for section in blocks.sections:
        wanted = {i for i, state in enumerate(section.palette) if block_name(state) in names}
        if not wanted or section.indices is None:
            continue  # paleta de 1 bloco só = seção inteira de um bloco (nunca é minério sozinho)
        section_y = section.y * 16
        for index, value in enumerate(section.indices):
            if value in wanted:
                hits.append((base_x + index % 16, section_y + index // 256, base_z + (index // 16) % 16))
    return hits


# Varre os chunks em volta do jogador e devolve os minérios do mais perto ao mais longe.
def find_ores(world: Path, ore: str, center: dict[str, Any], radius_chunks: int = DEFAULT_RADIUS_CHUNKS) -> list[dict]:
    """Minérios num raio em volta do centro, do mais perto ao mais longe (lê região por região)."""
    names = set(ORES[ore_key(ore)])
    cx, cz = int(center["x"]) >> 4, int(center["z"]) >> 4
    hits: list[tuple[int, int, int]] = []
    for region in sorted(region_dir(world).glob("r.*.*.mca")):
        match = re.match(r"r\.(-?\d+)\.(-?\d+)\.mca$", region.name)
        if not match:
            continue
        rx, rz = int(match.group(1)), int(match.group(2))
        if abs(rx * 32 + 16 - cx) > radius_chunks + 16 or abs(rz * 32 + 16 - cz) > radius_chunks + 16:
            continue
        for lx, lz, chunk in region_chunks(region):
            chunk_x, chunk_z = rx * 32 + lx, rz * 32 + lz
            if abs(chunk_x - cx) <= radius_chunks and abs(chunk_z - cz) <= radius_chunks:
                hits += _chunk_hits(chunk, names, chunk_x * 16, chunk_z * 16)
    def distance(p: tuple[int, int, int]) -> float:
        return math.dist((p[0], p[1], p[2]), (center["x"], center["y"], center["z"]))
    return [{"x": x, "y": y, "z": z, "distance": round(distance((x, y, z)), 1)}
            for x, y, z in sorted(hits, key=distance)[:MAX_RESULTS]]
