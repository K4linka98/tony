"""Leitura dos mundos do Minecraft: blocos em todos os formatos (1.12 a 26.x), varredura e o log do jogo."""

import json
import random
from pathlib import Path

import pytest
from mc_fake import (
    modern_chunk,
    nbt_root,
    pack_longs,
    pack_spanning,
    write_level,
    write_region,
)

from tony import mc_chunks, mc_log, mc_scan, mc_world, nbt
from tony.mc_legacy import legacy_state

OVERWORLD = "dimensions/minecraft/overworld/region"
GROUND = {0: "minecraft:bedrock", 1: "minecraft:dirt", 2: "minecraft:grass_block"}


def _isolate(monkeypatch, saves):
    monkeypatch.setattr(mc_world, "SAVES_DIR", saves)
    monkeypatch.setattr(mc_world, "_SAVES_CANDIDATES", ())


# ---------------------------------------------------------------- blocos
def test_legacy_numbers_become_modern_names():
    assert legacy_state(1, 1) == "minecraft:granite"
    assert legacy_state(98, 2) == "minecraft:cracked_stone_bricks"
    assert legacy_state(109, 7) == "minecraft:stone_brick_stairs[facing=north,half=top]"
    assert legacy_state(44, 11) == "minecraft:cobblestone_slab[type=top]"
    assert legacy_state(17, 4) == "minecraft:oak_log[axis=x]"
    assert legacy_state(251, 14) == "minecraft:red_concrete"
    assert legacy_state(253, 0) == "legacy:253:0"  # desconhecido: guarda os números


def test_legacy_torches_stand_or_hang_on_walls():
    assert legacy_state(50, 5) == "minecraft:torch"
    assert legacy_state(50, 1) == "minecraft:wall_torch[facing=east]"
    assert legacy_state(76, 3) == "minecraft:redstone_wall_torch[facing=south,lit=true]"


def test_palette_entries_in_every_format():
    state = mc_chunks.palette_state
    assert state("minecraft:oak_log[axis=y]") == "minecraft:oak_log[axis=y]"
    assert state("stone") == "minecraft:stone"
    assert state({"": "minecraft:dirt"}) == "minecraft:dirt"  # 26.x em lista mista
    assert state({"Name": "minecraft:oak_stairs", "Properties": {"half": "top", "facing": "east"}}) == \
        "minecraft:oak_stairs[facing=east,half=top]"
    assert state({"id": "minecraft:chest", "properties": {"type": "left"}}) == "minecraft:chest[type=left]"
    assert state({"Name": ""}) is None and state(7) is None


def test_read_chunk_1_12_with_and_without_variations():
    plain = bytes([2] * 256) + bytes(4096 - 256)  # camada de grama, sem variações (caminho rápido)
    blocks, data = bytearray(4096), bytearray(2048)
    blocks[(5 * 16 + 2) * 16 + 3] = 98  # tijolo de pedra rachado em x=3, y=5, z=2 (variação 2)
    data[((5 * 16 + 2) * 16 + 3) // 2] = 2 << 4  # índice ímpar: os 4 bits de cima
    level = {"xPos": 0, "zPos": 0, "Sections": ("list", [{"Y": 0, "Blocks": plain},
                                                         {"Y": 1, "Blocks": bytes(blocks), "Data": bytes(data)}])}
    chunk = mc_chunks.read_chunk(nbt.parse(nbt_root({"DataVersion": 1343, "Level": level})))
    assert chunk.fmt == mc_chunks.FORMAT_OLD
    assert chunk.state_at(7, 0, 7) == "minecraft:grass_block"
    assert chunk.state_at(3, 16 + 5, 2) == "minecraft:cracked_stone_bricks"
    assert chunk.state_at(4, 16 + 5, 2) == "minecraft:air"
    assert chunk.state_at(0, 200, 0) == "minecraft:air"  # seção que não existe


@pytest.mark.parametrize(("version", "packer"), [(1976, pack_spanning), (2586, pack_longs)])
def test_read_chunk_1_13_to_1_17_bit_layouts(version, packer):
    palette = [{"Name": f"minecraft:block_{i}"} for i in range(18)]  # 18 entradas = 5 bits por bloco
    indices = [(i * 7) % 18 for i in range(4096)]
    section = {"Y": 0, "Palette": ("list", palette), "BlockStates": ("longs", packer(indices, 5))}
    chunk = mc_chunks.read_chunk(nbt.parse(nbt_root({"DataVersion": version, "Level": {"Sections": ("list", [section])}})))
    assert chunk.fmt == mc_chunks.FORMAT_MID
    assert list(chunk.sections[0].indices) == indices


def test_read_chunk_26x_mixed_palette_and_unknown_layout():
    raw = modern_chunk(0, 0, GROUND, {(1, 3, 1): "minecraft:lantern[hanging=true]"},
                       palette_form=lambda s: {"": s} if "grass" in s else {"id": mc_chunks.block_name(s)})
    chunk = mc_chunks.read_chunk(nbt.parse(raw))
    assert chunk.fmt == mc_chunks.FORMAT_NEW
    assert chunk.state_at(0, 2, 0) == "minecraft:grass_block" and chunk.state_at(1, 3, 1) == "minecraft:lantern"
    with pytest.raises(nbt.NbtError):
        mc_chunks.read_chunk({"Entities": []})


def test_find_ores_reads_26x_mixed_palettes(tmp_path, monkeypatch):
    """Antes o Tony não entendia {"": nome} / {"id": nome} e não achava nenhum minério nesses chunks."""
    world = tmp_path / "saves" / "Novo"
    write_level(world, {"LevelName": "Novo"})
    ore = modern_chunk(0, 0, {0: "minecraft:stone"}, {(4, 5, 6): "minecraft:diamond_ore"},
                       palette_form=lambda s: {"id": s} if "ore" in s else {"": s})
    write_region(world / OVERWORLD / "r.0.0.mca", {(0, 0): ore})
    _isolate(monkeypatch, tmp_path / "saves")
    found = mc_world.find_ores(world, "diamante", {"x": 0.0, "y": 5.0, "z": 0.0})
    assert [(f["x"], f["y"], f["z"]) for f in found] == [(4, 5, 6)]


# ---------------------------------------------------------------- varredura
@pytest.fixture
def town(tmp_path, monkeypatch):
    """Mundo plano 26.x: 4 chunks de terreno, uma casa (20 blocos) no 2º e uma placa no 3º."""
    world = tmp_path / "saves" / "Vila"
    write_level(world, {"LevelName": "Vila", "Version": {"Name": "26.4"}})
    house = {(x, y, 4): "minecraft:stone_bricks" for x in range(2, 12) for y in (3, 4)}
    sign = {"id": "minecraft:oak_sign", "x": 40, "y": 3, "z": 1,
            "front_text": {"messages": ("list", ['{"text":"Bem-vindo"}', '""', '""', '""'])}}
    write_region(world / OVERWORLD / "r.0.0.mca", {
        (0, 0): modern_chunk(0, 0, GROUND), (1, 0): modern_chunk(1, 0, GROUND, house),
        (2, 0): modern_chunk(2, 0, GROUND, {(8, 3, 1): "minecraft:oak_sign"}, entities=[sign]),
        (3, 0): modern_chunk(3, 0, GROUND), (5, 5): b"\x0a\x00"})  # o último está corrompido
    write_region(world / "dimensions/minecraft/the_nether/region/r.-1.-1.mca",
                 {(31, 31): modern_chunk(-1, -1, {0: "minecraft:netherrack"})})
    _isolate(monkeypatch, tmp_path / "saves")
    return world


@pytest.mark.parametrize("workers", [1, 2])
def test_scan_finds_buildings_signs_and_broken_chunks(town, workers):
    result = mc_scan.scan_world(town, workers=workers)
    world = result["dimensions"]["overworld"]
    assert (world["chunks_read"], world["chunk_errors"], world["areas_total"]) == (4, 1, 1)
    assert {"minecraft:grass_block", "minecraft:dirt", "minecraft:bedrock"} <= set(world["terrain_ignored"])
    area = world["built_areas"][0]
    assert (area["x"], area["z"], area["y"], area["blocks"], area["kind"]) == ([16, 31], [0, 15], [3, 4], 20, "construção")
    assert area["materials"] == [["minecraft:stone_bricks", 20]] or area["materials"] == [("minecraft:stone_bricks", 20)]
    assert world["signs"] == [{"x": 40, "y": 3, "z": 1, "text": "Bem-vindo"}]
    assert result["dimensions"]["nether"]["areas_total"] == 0 and result["game_version"] == "26.4"
    saved = json.loads(Path(result["full_report"]).read_text(encoding="utf-8"))
    assert saved["dimensions"]["overworld"]["blocks"]["minecraft:stone_bricks"] == 20


def test_blocks_at_reads_only_what_is_asked(town):
    found = mc_scan.blocks_at(town, [(18, 3, 4), (0, 2, 0), (5, 9, 5), (600, 3, 600)])
    assert found == {(18, 3, 4): "minecraft:stone_bricks", (0, 2, 0): "minecraft:grass_block",
                     (5, 9, 5): "minecraft:air", (600, 3, 600): None}  # None = chunk nunca gerado


# ---------------------------------------------------------------- log do jogo
def _chat_line(text):
    return f"[12:00:00] [Render thread/INFO]: [System] [CHAT] {text}\n"


def test_log_reads_only_complete_lines_and_survives_a_new_log(tmp_path):
    log = tmp_path / "latest.log"
    log.write_text(_chat_line("antes") + "[12:00:00] [Server thread/INFO]: Saving chunks\n")
    start = mc_log.log_end(log)
    with log.open("a") as handle:
        handle.write(_chat_line("Game rule advance_time is now set to false") + "[12:00:01] [Rend")
    assert mc_log.chat_since(log, start) == ["Game rule advance_time is now set to false"]
    lines, offset = mc_log.read_since(log, start)
    assert len(lines) == 1 and offset < log.stat().st_size  # a linha pela metade fica para depois
    log.write_text(_chat_line("jogo reaberto"))  # o jogo recriou o log (menor que o offset)
    assert mc_log.chat_since(log, offset) == ["jogo reaberto"]


def test_follow_keeps_messages_that_came_with_the_last_one(tmp_path):
    log = tmp_path / "latest.log"
    log.write_text("".join(_chat_line(t) for t in ("[Tony: obra] Construindo...", "[Tony: obra] Pronto!", "depois")))
    seen, offset, finished = mc_log.follow(log, 0, lambda text: text.endswith("Pronto!"), 1)
    assert finished and seen == ["[Tony: obra] Construindo...", "[Tony: obra] Pronto!", "depois"]
    assert offset == log.stat().st_size
    assert mc_log.follow(log, offset, lambda text: True, 0) == ([], offset, False)  # nada novo: desiste no prazo


def test_legacy_fast_path_matches_block_by_block_reading():
    """O caminho rápido do 1.12 (16 bits por bloco, inclusive Add de mods) dá o mesmo que ler bloco a bloco."""
    rng = random.Random(7)
    for with_add in (False, True):
        blocks = bytes(rng.choice((0, 1, 17, 98, 109, 255)) for _ in range(4096))
        data = bytes(rng.randrange(256) for _ in range(2048))
        add = bytes(rng.choice((0, 0x10, 0x01, 0xF3)) for _ in range(2048)) if with_add else None
        fast, slow = mc_chunks._legacy_pairs(blocks, data, add), mc_chunks._legacy_any(blocks, data, add)
        assert [fast[0][i] for i in fast[1]] == [slow[0][i] for i in slow[1]]
