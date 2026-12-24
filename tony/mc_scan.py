"""Varredura completa de um mundo do Minecraft: todas as dimensões, todos os chunks — só leitura.

Para cada dimensão (mundo normal, Nether, End) conta os chunks lidos e os com erro, os formatos e
versões, os blocos mais comuns, as placas com texto e as entidades de bloco (baús, fornalhas...).
Também acha as ÁREAS CONSTRUÍDAS: grupos de chunks vizinhos com blocos que não são terreno.
Terreno = ar, água, vegetação, minérios e tudo o que aparece em metade dos chunks ou mais
(num mundo plano: grama, terra e bedrock; num mundo normal: pedra, deepslate, terra...).

Roda em paralelo, um processo por região: 30 mil chunks levam ~4 a 7 s num PC de 16 núcleos
(~25 a 40 s sem paralelo). O relatório completo fica em ~/.tony/minecraft/varredura-<mundo>.json.
blocks_at lê só os chunks necessários para dizer qual bloco está em cada posição.
"""

from __future__ import annotations

import json
import os
import re
import time
from collections import Counter, defaultdict, deque
from collections.abc import Iterable
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from pathlib import Path
from typing import Any

from tony import mc_world, nbt
from tony.config import load_settings
from tony.errors import TonyError
from tony.log import get_logger
from tony.mc_chunks import AIR, ChunkBlocks, block_name, read_chunk

LOG = get_logger("minecraft")
MAX_WORKERS = 16
COMMON_FRACTION = 0.5      # presente em metade dos chunks ou mais = terreno daquele mundo
MIN_BUILT_PER_CHUNK = 8    # menos que isso num chunk é ruído (uma tocha perdida, uma flor rara)
VILLAGE_SHARE = 0.08       # 8% de trilha/plantação/sino = provavelmente uma aldeia gerada pelo jogo
TOP_BLOCKS, TOP_MATERIALS, MAX_AREAS, MAX_SIGNS, MAX_ERRORS, AREA_SIGNS = 25, 8, 25, 60, 10, 5
CHUNK_SIDE = 16
SIGN_TEXT_KEYS = ("Text1", "Text2", "Text3", "Text4")  # placas até o 1.19
VILLAGE_HINTS = frozenset("minecraft:" + n for n in (
    "dirt_path", "farmland", "wheat", "carrots", "potatoes", "beetroots", "bell", "composter"))
# Terreno e vegetação que nunca contam como construção (além do que é comum no próprio mundo).
NATURAL = frozenset("minecraft:" + n for n in (
    "water", "lava", "bubble_column", "bedrock", "grass_block", "dirt", "short_grass", "tall_grass", "fern", "large_fern", "dead_bush",
    "seagrass", "tall_seagrass", "kelp", "kelp_plant", "vine", "lily_pad", "sugar_cane", "cactus", "bamboo",
    "sweet_berry_bush", "glow_lichen", "moss_block", "moss_carpet", "dandelion", "poppy", "blue_orchid", "allium",
    "azure_bluet", "oxeye_daisy", "cornflower", "lily_of_the_valley", "sunflower", "lilac", "rose_bush", "peony",
    "brown_mushroom_block", "red_mushroom_block", "mushroom_stem", "snow", "snow_block", "powder_snow", "ice",
    "packed_ice", "blue_ice", "sand", "red_sand", "gravel", "clay", "mud", "podzol", "mycelium", "coarse_dirt",
    "rooted_dirt", "suspicious_sand", "suspicious_gravel", "pointed_dripstone", "dripstone_block", "small_dripleaf",
    "big_dripleaf", "big_dripleaf_stem", "azalea", "flowering_azalea", "hanging_roots", "spore_blossom", "cave_vines",
    "cave_vines_plant", "pumpkin", "melon", "sea_pickle", "sculk", "sculk_vein", "amethyst_block",
    "budding_amethyst", "calcite", "smooth_basalt", "netherrack", "soul_sand", "soul_soil", "basalt", "blackstone",
    "magma_block", "nether_wart_block", "warped_wart_block", "crimson_nylium", "warped_nylium", "end_stone",
    "chorus_plant", "chorus_flower"))
NATURAL_SUFFIXES = ("_ore", "_leaves", "_log", "_sapling", "_tulip", "_coral", "_coral_block", "_coral_fan",
                    "_mushroom")
TERRAIN_NOTE = ("áreas = chunks vizinhos com blocos que não são terreno; terreno = água, vegetação, minérios e "
                "o que aparece em metade dos chunks ou mais (ver terrain_ignored)")


def is_natural(name: str) -> bool:
    return name in AIR or name in NATURAL or name.endswith(NATURAL_SUFFIXES)


# ---------------------------------------------------------------- uma região (roda num processo à parte)
def _flatten(component: Any) -> str:
    """Texto de uma linha de placa: JSON antigo ('{"text":"oi"}'), dicionário ou lista."""
    if isinstance(component, str):
        stripped = component.strip()
        if stripped[:1] in ("{", "[", '"'):
            try:
                return _flatten(json.loads(stripped))
            except ValueError:
                return component
        return component
    if isinstance(component, dict):
        if "" in component and "text" not in component:  # 26.x: texto embrulhado como {"": texto}
            return _flatten(component[""])
        return str(component.get("text", "")) + "".join(_flatten(e) for e in component.get("extra", []))
    if isinstance(component, list):
        return "".join(_flatten(e) for e in component)
    return str(component)


def _sign_text(entity: dict[str, Any]) -> str:
    lines = [_flatten(m) for side in ("front_text", "back_text") for m in (entity.get(side) or {}).get("messages", [])]
    lines += [_flatten(entity[key]) for key in SIGN_TEXT_KEYS if key in entity]
    return " | ".join(text for text in (line.strip() for line in lines) if text)


def _chunk_names(blocks: ChunkBlocks) -> dict[str, list[int]]:
    """Nome do bloco -> [quantos, y mais baixo, y mais alto] dentro de um chunk (sem o ar)."""
    names: dict[str, list[int]] = {}
    for section in blocks.sections:
        base = section.y * CHUNK_SIDE
        for state, count, low, high in section.stats():
            name = block_name(state)
            if name in AIR:
                continue
            entry = names.get(name)
            if entry is None:
                names[name] = [count, base + low, base + high]
            else:
                entry[0] += count
                entry[1], entry[2] = min(entry[1], base + low), max(entry[2], base + high)
    return names


def _add_chunk(out: dict[str, Any], cx: int, cz: int, chunk: dict[str, Any] | None, error: str | None) -> None:
    if error:
        out["errors"].append([cx, cz, error])
        return
    try:
        blocks = read_chunk(chunk or {})
        names = _chunk_names(blocks)
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        out["errors"].append([cx, cz, f"{type(exc).__name__}: {exc}"])
        return
    out["chunks"].append((cx, cz, names))
    out["formats"][blocks.fmt] += 1
    out["versions"][str(blocks.data_version)] += 1
    for entity in blocks.block_entities:
        kind = str(entity.get("id", "?"))
        out["entities"][kind] += 1
        text = _sign_text(entity) if "sign" in kind.lower() else ""
        if text:
            out["signs"].append({"x": entity.get("x"), "y": entity.get("y"), "z": entity.get("z"), "text": text})


def _scan_region(path_text: str) -> dict[str, Any]:
    """Lê todos os chunks de um arquivo r.X.Z.mca, um por vez. Erros ficam anotados, nunca somem."""
    path = Path(path_text)
    out: dict[str, Any] = {"chunks": [], "signs": [], "entities": Counter(), "errors": [],
                           "formats": Counter(), "versions": Counter()}
    try:
        rx, rz = nbt.region_xz(path)
        for lx, lz, chunk, error in nbt.region_entries(path):
            _add_chunk(out, rx * nbt.REGION_SIDE + lx, rz * nbt.REGION_SIDE + lz, chunk, error)
    except (OSError, nbt.NbtError) as exc:  # o arquivo da região inteira não abriu (ou tem nome estranho)
        out["errors"].append([None, None, f"região {path.name}: {exc}"])
    return out


# ---------------------------------------------------------------- juntando tudo
def _groups(cells: Iterable[tuple[int, int]]) -> list[list[tuple[int, int]]]:
    """Grupos de chunks que se tocam (inclusive na diagonal)."""
    left, groups = set(cells), []
    while left:
        start = left.pop()
        group, queue = [start], deque([start])
        while queue:
            cx, cz = queue.popleft()
            for near in ((cx + dx, cz + dz) for dx in (-1, 0, 1) for dz in (-1, 0, 1)):
                if near in left:
                    left.discard(near)
                    group.append(near)
                    queue.append(near)
        groups.append(group)
    return groups


def _area(group: list[tuple[int, int]], built: dict, signs: list[dict[str, Any]]) -> dict[str, Any]:
    materials: Counter[str] = Counter()
    low, high = None, None
    for key in group:
        for name, (count, y0, y1) in built[key].items():
            materials[name] += count
            low, high = y0 if low is None else min(low, y0), y1 if high is None else max(high, y1)
    xs, zs = [cx for cx, _ in group], [cz for _, cz in group]
    x0, x1 = min(xs) * CHUNK_SIDE, max(xs) * CHUNK_SIDE + CHUNK_SIDE - 1
    z0, z1 = min(zs) * CHUNK_SIDE, max(zs) * CHUNK_SIDE + CHUNK_SIDE - 1
    total = sum(materials.values())
    village = sum(materials[name] for name in VILLAGE_HINTS) / total
    inside = [s["text"] for s in signs if isinstance(s.get("x"), int) and isinstance(s.get("z"), int)
              and x0 <= s["x"] <= x1 and z0 <= s["z"] <= z1]
    return {"x": [x0, x1], "z": [z0, z1], "y": [low, high], "chunks": len(group), "blocks": total,
            "kind": "aldeia?" if village >= VILLAGE_SHARE else "construção",
            "materials": materials.most_common(TOP_MATERIALS), "signs": inside[:AREA_SIGNS]}


def _summarize(results: list[dict[str, Any]]) -> tuple[dict[str, Any], dict[str, Any]]:
    """(resumo para a IA, detalhes completos para o arquivo)."""
    chunks = [chunk for r in results for chunk in r["chunks"]]
    errors = [error for r in results for error in r["errors"]]
    signs = [sign for r in results for sign in r["signs"]]
    totals: Counter[str] = Counter()
    presence: Counter[str] = Counter()
    for _, _, names in chunks:
        for name, (count, _, _) in names.items():
            totals[name] += count
            presence[name] += 1
    with_blocks = sum(1 for _, _, names in chunks if names)
    terrain = {name for name in presence if is_natural(name) or presence[name] >= with_blocks * COMMON_FRACTION}
    built = {}
    for cx, cz, names in chunks:
        mine = {name: value for name, value in names.items() if name not in terrain}
        if sum(value[0] for value in mine.values()) >= MIN_BUILT_PER_CHUNK:
            built[(cx, cz)] = mine
    areas = sorted((_area(group, built, signs) for group in _groups(built)), key=lambda a: -a["blocks"])
    summary = {
        "chunks_read": len(chunks), "chunk_errors": len(errors), "errors": errors[:MAX_ERRORS],
        "formats": dict(sum((r["formats"] for r in results), Counter())),
        "data_versions": dict(sum((r["versions"] for r in results), Counter())),
        "chunks_with_blocks": with_blocks, "top_blocks": totals.most_common(TOP_BLOCKS),
        "block_entities": dict(sum((r["entities"] for r in results), Counter()).most_common()),
        "signs": signs[:MAX_SIGNS], "terrain_ignored": sorted(terrain, key=lambda n: -totals[n])[:20],
        "areas_total": len(areas), "built_areas": areas[:MAX_AREAS],
    }
    return summary, {"blocks": dict(totals.most_common()), "built_areas": areas, "signs": signs, "errors": errors}


def _run(files: list[Path], workers: int | None) -> list[dict[str, Any]]:
    jobs = [str(path) for path in files]
    count = workers or min(MAX_WORKERS, max(1, (os.cpu_count() or 2) - 1), len(jobs))
    if count > 1:
        try:
            with ProcessPoolExecutor(max_workers=count) as pool:  # um processo por núcleo: ~10x mais rápido
                return list(pool.map(_scan_region, jobs))
        except (BrokenProcessPool, OSError) as exc:
            # Ex.: script vindo do terminal (<stdin>), que os processos novos não conseguem reabrir.
            LOG.warning("varredura sem processos paralelos (%s: %s); lendo uma região por vez", type(exc).__name__, exc)
    return [_scan_region(job) for job in jobs]


def _optional(read: Any, world: Path) -> Any:
    """Uma informação extra do relatório; None se ela não existe (ex.: mundo sem jogador salvo)."""
    try:
        return read(world)
    except TonyError:
        return None


def scan_world(world: Path, workers: int | None = None) -> dict[str, Any]:
    """Varre TODOS os chunks de todas as dimensões do mundo e resume o que encontrou."""
    started = time.monotonic()
    dimensions, full = {}, {}
    for dimension in mc_world.DIMENSION_DIRS:
        folder = mc_world.dimension_dir(world, dimension)
        files = sorted(folder.glob("r.*.*.mca")) if folder else []
        if not files:
            continue
        summary, details = _summarize(_run(files, workers))
        dimensions[dimension] = {"regions": len(files), **summary}
        full[dimension] = {**dimensions[dimension], **details}
    if not dimensions:
        raise TonyError(f"O mundo '{world.name}' não tem nenhuma região salva.", "Entre no mundo uma vez para o jogo criar os arquivos.")
    player, version = _optional(mc_world.player_position, world), _optional(mc_world.game_version, world)
    report = load_settings().home / "minecraft" / f"varredura-{re.sub(r'[^A-Za-z0-9_-]', '_', world.name)}.json"
    report.parent.mkdir(parents=True, exist_ok=True)
    result = {"world": world.name, "folder": str(world), "game_version": version, "player": player,
              "note": TERRAIN_NOTE, "dimensions": dimensions, "full_report": str(report),
              "seconds": round(time.monotonic() - started, 1)}
    report.write_text(json.dumps({**result, "dimensions": full}, ensure_ascii=False), encoding="utf-8")
    return result


def blocks_at(world: Path, positions: Iterable[tuple[int, int, int]],
              dimension: str = "overworld") -> dict[tuple[int, int, int], str | None]:
    """Bloco salvo em cada posição, com propriedades; None quando o chunk nunca foi gerado."""
    folder = mc_world.dimension_dir(world, dimension)
    by_region: dict[tuple[int, int], dict[tuple[int, int], list]] = defaultdict(lambda: defaultdict(list))
    for x, y, z in positions:
        cx, cz = x >> 4, z >> 4
        by_region[(cx >> 5, cz >> 5)][(cx & 31, cz & 31)].append((x, y, z))
    found: dict[tuple[int, int, int], str | None] = {}
    for (rx, rz), chunks in by_region.items():
        path = folder / f"r.{rx}.{rz}.mca" if folder else None
        loaded = nbt.region_chunks_at(path, chunks) if path and path.exists() else {}
        for key, points in chunks.items():
            blocks = read_chunk(loaded[key]) if key in loaded else None
            for x, y, z in points:
                found[(x, y, z)] = blocks.state_at(x & 15, y, z & 15) if blocks else None
    return found
