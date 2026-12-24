"""Obras no Minecraft (plano -> datapack em etapas), respostas do chat, backup e as frases do mundo."""

import json
import zipfile
from pathlib import Path

import pytest
from mc_fake import write_level

from tony import jobs, mc_build, mc_log, mc_play, mc_scan, mc_world
from tony.engine import Engine
from tony.errors import TonyError
from tony.parser import parse

JAR_BLOCKS = ("air", "stone", "oak_planks", "ladder", "short_grass", "oak_door", "grass_block")


def _plan(folder, blocks, name="casa"):
    path = folder / f"{name}.json"
    path.write_text(json.dumps({"nome": name, "blocos": blocks}), encoding="utf-8")
    return path


def _volume(box):
    _, x0, y0, z0, x1, y1, z1 = box
    return (x1 - x0 + 1) * (y1 - y0 + 1) * (z1 - z0 + 1)


# ---------------------------------------------------------------- plano
def test_load_plan_accepts_both_layouts_and_adds_namespace(tmp_path):
    title, blocks = mc_build.load_plan(str(_plan(tmp_path, {"1,2,3": "stone", "4,5,-6": "oak_stairs[facing=east]"}, "Casa Nova")))
    assert title == "Casa Nova"
    assert blocks == {(1, 2, 3): "minecraft:stone", (4, 5, -6): "minecraft:oak_stairs[facing=east]"}
    (tmp_path / "solto.json").write_text(json.dumps({"0,0,0": "dirt"}), encoding="utf-8")
    assert mc_build.load_plan("solto.json", cwd=str(tmp_path)) == ("solto", {(0, 0, 0): "minecraft:dirt"})


@pytest.mark.parametrize("bad", ["stone\nsay oi", "stone[facing=east] run kill @e", "pedra!", 7, "stone{Items:[]}"])
def test_load_plan_refuses_anything_that_is_not_a_block(tmp_path, bad):
    with pytest.raises(TonyError, match="Bloco inválido"):
        mc_build.load_plan(str(_plan(tmp_path, {"0,0,0": bad})))


@pytest.mark.parametrize("blocks", [{"1,2": "stone"}, {}])
def test_load_plan_refuses_bad_positions_and_empty_plans(tmp_path, blocks):
    with pytest.raises(TonyError):
        mc_build.load_plan(str(_plan(tmp_path, blocks)))


def test_same_block_treats_missing_properties_as_defaults():
    same = mc_build.same_block
    assert same("minecraft:oak_door[facing=north,half=lower]", "minecraft:oak_door")
    assert not same("minecraft:oak_door[facing=south]", "minecraft:oak_door")  # só o nome = virada para o norte
    assert not same("minecraft:oak_door[half=upper]", "minecraft:oak_door")
    assert same("minecraft:chest[type=single]", "minecraft:chest")
    assert same("minecraft:oak_stairs[facing=east,shape=outer_left]",
                "minecraft:oak_stairs[facing=east,half=bottom,shape=straight,waterlogged=false]")  # forma: o jogo recalcula
    assert same("minecraft:oak_sign[mystery=1]", "minecraft:oak_sign")  # padrão desconhecido: não confere
    assert same("minecraft:red_banner[rotation=8]", "minecraft:red_banner")  # 26.x grava o padrão só com o nome
    assert not same("minecraft:red_banner[rotation=0]", "minecraft:red_banner")
    assert not same("minecraft:stone", None) and not same("minecraft:stone", "minecraft:dirt")


# ---------------------------------------------------------------- comandos e datapack
def test_fill_boxes_cover_every_block_exactly_once():
    cube = {(x, y, z): "minecraft:stone" for x in range(3) for y in range(2) for z in range(4)}
    assert mc_build.fill_boxes(cube) == [("minecraft:stone", 0, 0, 0, 2, 1, 3)]
    mixed = {**cube, (1, 1, 1): "minecraft:glass"}
    boxes = mc_build.fill_boxes(mixed)
    covered = {(x, y, z): b[0] for b in boxes for x in range(b[1], b[4] + 1)
               for y in range(b[2], b[5] + 1) for z in range(b[3], b[6] + 1)}
    assert covered == mixed and sum(_volume(b) for b in boxes) == len(mixed)


def test_huge_boxes_are_cut_under_the_fill_limit():
    parts = mc_build._limited([("minecraft:stone", 0, 0, 0, 99, 9, 99)])
    assert all(_volume(p) <= mc_build.MAX_FILL_BLOCKS for p in parts) and sum(map(_volume, parts)) == 100_000


def test_commands_put_hanging_blocks_after_the_walls():
    blocks = {(0, 64, 0): "minecraft:ladder[facing=south]", (0, 64, -1): "minecraft:stone", (1, 64, -1): "minecraft:stone"}
    assert mc_build.commands_for(blocks) == ["fill 0 64 -1 1 64 -1 stone", "setblock 0 64 0 ladder[facing=south]"]


def test_stages_load_their_chunks_build_and_chain_to_the_next():
    stages = mc_build.split_stages({(0, 64, 0): "minecraft:stone", (40, 64, 0): "minecraft:stone"})
    assert [label for label, _ in stages] == ["x 0..0, z 0..0", "x 40..40, z 0..0"]
    undo = [("desfaz " + label, dict.fromkeys(part, "minecraft:air")) for label, part in stages]
    files = mc_build.pack_functions("tony_casa", "casa", stages, undo)
    assert files["s0"] == ["forceload add 0 0 0 0", "schedule function tony_casa:s0b 5t"]
    assert files["s0b"][0] == "execute unless loaded 0 0 0 run return run schedule function tony_casa:s0b 10t"
    assert "setblock 0 64 0 stone" in files["s0b"] and files["s0b"][-1] == "schedule function tony_casa:s1 1t"
    assert files["s1b"][-1] == "schedule function tony_casa:fim 1t" and files["d1b"][-1] == "schedule function tony_casa:d_fim 1t"
    assert "setblock 40 64 0 air" in files["d1b"] and "[Tony: casa] Pronto!" in files["fim"][0]


@pytest.mark.parametrize(("fmt", "folder", "key"), [(129, "function", "min_format"), (48, "function", "pack_format"),
                                                    (26, "functions", "pack_format")])
def test_pack_files_follow_the_game_version(tmp_path, fmt, folder, key):
    mc_build.write_pack(tmp_path / "p", "tony_casa", {"construir": ["say oi"]}, fmt, {"nome": "casa"})
    assert json.loads((tmp_path / "p" / "pack.mcmeta").read_text(encoding="utf-8"))["pack"][key] == fmt
    assert (tmp_path / "p" / "data" / "tony_casa" / folder / "construir.mcfunction").read_text(encoding="utf-8") == "say oi\n"
    assert json.loads((tmp_path / "p" / "tony.json").read_text(encoding="utf-8")) == {"nome": "casa"}


# ---------------------------------------------------------------- a obra inteira, com um jogo de mentira
class FakeGame:
    """Faz o papel do Minecraft: roda os comandos do datapack num dicionário e escreve no log como o jogo."""

    def __init__(self, tmp_path, monkeypatch):
        self.root = tmp_path / ".minecraft"
        self.world = self.root / "saves" / "Obra"
        write_level(self.world, {"LevelName": "Obra", "Version": {"Name": "26.4"}, "allowCommands": 1})
        jar = self.root / "versions" / "26.4" / "26.4.jar"
        jar.parent.mkdir(parents=True)
        with zipfile.ZipFile(jar, "w") as archive:
            archive.writestr("version.json", json.dumps({"pack_version": {"data_major": 129}}))
            for name in JAR_BLOCKS:
                archive.writestr(f"assets/minecraft/blockstates/{name}.json", "{}")
        self.log = self.root / "logs" / "latest.log"
        self.log.parent.mkdir()
        self.log.write_text("")
        self.blocks, self.sent, self.silent = {}, [], False
        for module, name, value in ((mc_world, "newest_world", lambda: self.world),
                                    (mc_play, "game_window_open", lambda: True), (mc_play, "chat", self.chat),
                                    (mc_play, "save_world", lambda world: True), (mc_scan, "blocks_at", self.blocks_at),
                                    (mc_play, "backup_world", lambda world: {"backup": "/copia", "saved_first": True}),
                                    (mc_log, "log_path", lambda world=None: self.log), (mc_build, "RELOAD_SECONDS", 0),
                                    (mc_build, "START_WAIT_SECONDS", 0)):
            monkeypatch.setattr(module, name, value)

    def blocks_at(self, world, positions):
        return {pos: self.blocks.get(pos, "minecraft:air") for pos in positions}

    def chat(self, command):
        self.sent.append(command)
        if command.startswith("/function ") and not self.silent:
            ns, function = command.split()[1].split(":")
            pack = self.world / "datapacks" / ns
            title = json.loads((pack / "tony.json").read_text(encoding="utf-8"))["nome"]
            for path in sorted((pack / "data" / ns / "function").glob(("s" if function == "construir" else "d") + "*b.mcfunction")):
                self._run(path.read_text(encoding="utf-8").splitlines())
            end = "Pronto!" if function == "construir" else "Desfeito."
            with self.log.open("a") as handle:
                handle.write(f"[x] [Render thread/INFO]: [System] [CHAT] [Tony: {title}] ...\n"
                             f"[x] [Render thread/INFO]: [System] [CHAT] [Tony: {title}] {end}\n")
        return {"chat": command, "replies": []}

    def _run(self, lines):
        for line in lines:
            words = line.split()
            if words[0] == "setblock":
                x, y, z = map(int, words[1:4])
                self.blocks[(x, y, z)] = "minecraft:" + words[4]
            elif words[0] == "fill":
                x0, y0, z0, x1, y1, z1 = map(int, words[1:7])
                for pos in ((x, y, z) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1) for z in range(z0, z1 + 1)):
                    self.blocks[pos] = "minecraft:" + words[7]


@pytest.fixture
def game(tmp_path, monkeypatch):
    return FakeGame(tmp_path, monkeypatch)


def test_build_keeps_what_exists_builds_the_rest_and_undoes_it(game, tmp_path):
    game.blocks[(2, 64, 0)] = "minecraft:stone"        # já existe: não pode ser destruído
    game.blocks[(3, 64, 0)] = "minecraft:short_grass"  # plantinha: pode ser trocada
    plan = _plan(tmp_path, {"0,64,0": "oak_planks", "1,64,0": "oak_planks", "2,64,0": "oak_planks",
                            "3,64,0": "oak_planks", "0,65,0": "ladder[facing=south]", "40,64,0": "stone"})
    result = mc_build.build(str(plan))
    assert (result["planned"], result["kept_existing"], result["built"], result["wrong"]) == (6, 1, 5, 0)
    assert result["finished"] and result["stages"] == 2 and result["backup"] == "/copia"
    assert game.blocks[(2, 64, 0)] == "minecraft:stone" and game.blocks[(0, 65, 0)] == "minecraft:ladder[facing=south]"
    assert game.sent[:2] == ["/reload", "/function tony_casa:construir"]

    undone = mc_build.undo("casa")
    assert undone["finished"] and undone["datapack_removed"]
    assert game.blocks[(0, 64, 0)] == "minecraft:air" and game.blocks[(3, 64, 0)] == "minecraft:short_grass"
    assert game.blocks[(2, 64, 0)] == "minecraft:stone" and not (game.world / "datapacks" / "tony_casa").exists()


def test_build_replacing_swaps_existing_blocks(game, tmp_path):
    game.blocks[(0, 64, 0)] = "minecraft:oak_door"  # porta virada para o norte (só o nome)
    result = mc_build.build(str(_plan(tmp_path, {"0,64,0": "oak_door[facing=south]", "1,64,0": "stone"})), replace=True)
    assert result["built"] == 2 and game.blocks[(0, 64, 0)] == "minecraft:oak_door[facing=south]"


def test_build_refuses_before_touching_the_world(game, tmp_path, monkeypatch):
    with pytest.raises(TonyError, match="não existem"):
        mc_build.build(str(_plan(tmp_path, {"0,64,0": "diamond_block"})))
    monkeypatch.setattr(mc_play, "backup_world", lambda world: {"backup": "/copia", "saved_first": False})
    with pytest.raises(TonyError, match="não regravou"):
        mc_build.build(str(_plan(tmp_path, {"0,64,0": "stone"})))
    monkeypatch.setattr(mc_play, "game_window_open", lambda: False)
    with pytest.raises(TonyError, match="não está aberto"):
        mc_build.build(str(_plan(tmp_path, {"0,64,0": "stone"})))
    assert game.sent == [] and not (game.world / "datapacks").exists()


def test_build_explains_when_the_game_does_not_run_the_function(game, tmp_path):
    game.silent = True
    with pytest.raises(TonyError, match="não rodou"):
        mc_build.build(str(_plan(tmp_path, {"0,64,0": "stone"})))
    assert game.sent.count("/function tony_casa:construir") == mc_build.START_TRIES


def test_undo_without_any_build_says_where_builds_live(game):
    with pytest.raises(TonyError, match="Nenhuma obra"):
        mc_build.undo()


# ---------------------------------------------------------------- chat, backup e frases
def test_chat_returns_what_the_game_answered(tmp_path, monkeypatch):
    log = tmp_path / "latest.log"
    log.write_text("[x] [Render thread/INFO]: [System] [CHAT] antiga\n")

    def tap(keys):
        if keys == ["enter"]:
            with log.open("a") as handle:
                handle.write("[x] [Render thread/INFO]: [System] [CHAT] Set the time to 6000\n")

    for module, name, value in ((mc_play.games, "_active_profile", lambda game: None), (mc_log, "log_path", lambda: log),
                                (mc_play.clipboard, "get", lambda: None), (mc_play.clipboard, "set_text", lambda text: None),
                                (mc_play.game_input, "hold", lambda keys, seconds: None), (mc_play.game_input, "tap", tap),
                                (mc_play.time, "sleep", lambda seconds: None)):
        monkeypatch.setattr(module, name, value)
    assert mc_play.chat("/time set noon") == {"chat": "/time set noon", "replies": ["Set the time to 6000"]}
    assert mc_play.chat_many(["/a", "/b"]) == {"chat": ["/a", "/b"], "replies": ["Set the time to 6000"] * 2}


def test_backup_copies_the_world_without_the_lock(tmp_path, monkeypatch):
    world = tmp_path / "saves" / "Obra"
    write_level(world, {"LevelName": "Obra"})
    (world / "session.lock").write_text("trava")
    (world / "region").mkdir()
    (world / "region" / "r.0.0.mca").write_bytes(b"abc")
    monkeypatch.setattr(mc_play, "game_window_open", lambda: False)
    first = mc_play.backup_world(world)
    copy = Path(first["backup"])
    assert copy.parent == world.parent and copy.name.startswith("Obra - backup do Tony ")
    assert (copy / "region" / "r.0.0.mca").read_bytes() == b"abc" and not (copy / "session.lock").exists()
    assert (copy / "level.dat").stat().st_mtime < (world / "level.dat").stat().st_mtime  # o original segue "o mais recente"
    assert first["saved_first"] is None and "note" not in first
    monkeypatch.setattr(mc_play, "game_window_open", lambda: True)
    monkeypatch.setattr(mc_play, "save_world", lambda w: False)
    second = mc_play.backup_world(world)  # no mesmo segundo: não pode colidir com a primeira cópia
    assert second["backup"] != first["backup"] and Path(second["backup"]).is_dir() and "note" in second


@pytest.mark.parametrize(("phrase", "kind", "params"), [
    ("escaneia o mundo O_O no minecraft", "mc_scan", {"world": "O_O"}),
    ("varre o mundo inteiro no minecraft", "mc_scan", {}),
    ("faz um backup do mundo O_O no minecraft", "mc_backup", {"world": "O_O"}),
    ('constrói o plano "/tmp/Muralha Nova.json" no minecraft', "mc_build", {"plan": "/tmp/Muralha Nova.json", "replace": False}),
    ("monta o projeto /tmp/casa.json substituindo no minecraft", "mc_build", {"plan": "/tmp/casa.json", "replace": True}),
    ("desfaz a última obra no minecraft", "mc_build_undo", {}),
    ("desfaz a obra Muralha no minecraft", "mc_build_undo", {"name": "Muralha"}),
    ("analisa o minecraft", "app_study", {"name": "minecraft"}),
])
def test_world_phrases(phrase, kind, params):
    action = parse(phrase)[0]
    assert (action.kind, action.params) == (kind, params)
    assert jobs.needs_answer(phrase)  # todas devolvem um resultado para a IA ler


def test_engine_sends_the_world_actions_to_their_modules(monkeypatch):
    monkeypatch.setattr(mc_world, "find_world", lambda name=None: Path("/mundos") / (name or "recente"))
    monkeypatch.setattr(mc_scan, "scan_world", lambda world: {"scanned": world.name})
    monkeypatch.setattr(mc_build, "build", lambda plan, replace, cwd: {"plan": plan, "replace": replace, "cwd": cwd})
    monkeypatch.setattr(mc_play, "chat_many", lambda commands: {"chat": commands})
    assert Engine._system_action("mc_scan", {"world": "O_O"}, None) == {"scanned": "O_O"}
    assert Engine._system_action("mc_build", {"plan": "a.json"}, "/pasta") == {"plan": "a.json", "replace": False, "cwd": "/pasta"}
    assert Engine._system_action("mc_command", {"command": "/time set day"}, None) == {"chat": ["/time set day"]}
