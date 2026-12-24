"""Obras por etapas de comandos (cidade, terreno...): conferência dos comandos, datapack e a obra inteira."""

import json
from pathlib import Path

import pytest
from test_mc_build import FakeGame

from tony import mc_build, mc_jobs
from tony.errors import TonyError


def _parse(text):
    return mc_jobs.parse_command(text, "no teste")


def _apply(commands, world=None):
    """Roda fills e setblocks num dicionário (como o jogo faria, sem os modos especiais)."""
    world = {} if world is None else world
    for c in commands:
        x0, y0, z0, x1, y1, z1 = c.box
        state = c.text.split()[7] if c.kind == "fill" else c.text.split()[4]
        for pos in ((x, y, z) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1) for z in range(z0, z1 + 1)):
            world[pos] = state
    return world


# ---------------------------------------------------------------- comandos
def test_parse_accepts_build_commands():
    fill, = _parse("fill 2 64 0 0 65 1 stone replace air")
    assert fill.kind == "fill" and fill.box == (0, 64, 0, 2, 65, 1) and fill.blocks == ("stone", "air")
    door, = _parse("/setblock 1 64 -3 oak_door[facing=south]")
    assert door.state == "minecraft:oak_door[facing=south]" and door.box == (1, 64, -3, 1, 64, -3)
    assert _parse("setblock 1 64 -3 stone keep")[0].state is None  # "keep": não dá para conferir
    cow, = _parse("summon cow -0.5 64 2 {PersistenceRequired:1b}")
    assert cow.kind == "summon" and cow.box[:3] == (-1, 64, 2)


@pytest.mark.parametrize("bad", ["say oi", "setblock ~ ~ ~ stone", "setblock 1 2 3 stone\nsay oi", "kill @e",
                                 "fill 0 0 0 1 1 1 stone hollow mais", "setblock 1 2 3 pedra!", 7, ""])
def test_parse_refuses_anything_else(bad):
    with pytest.raises(TonyError, match="Comando inválido"):
        _parse(bad)


def test_big_fill_is_cut_into_pieces_that_cover_it_exactly():
    pieces = _parse("fill 0 0 0 99 9 99 stone")
    assert all(mc_jobs._volume(p.box) <= mc_build.MAX_FILL_BLOCKS for p in pieces)
    assert sum(mc_jobs._volume(p.box) for p in pieces) == 100_000 and len(_apply(pieces)) == 100_000
    flat = _parse("fill 0 0 0 199 0 199 grass_block replace air")  # uma camada só, maior que o limite
    assert all(mc_jobs._volume(p.box) <= mc_build.MAX_FILL_BLOCKS for p in flat)
    assert all(p.text.endswith(" replace air") for p in flat) and len(_apply(flat)) == 40_000


@pytest.mark.parametrize("mode", ["hollow", "outline"])
def test_big_hollow_fill_becomes_walls(mode):
    side = 40
    world = _apply(_parse(f"fill 0 0 0 {side} {side} {side} stone {mode}"))
    shell = {p for p in world if min(p) == 0 or max(p) == side}
    assert all(world[p] == "stone" for p in shell) and len(shell) == (side + 1) ** 3 - (side - 1) ** 3
    inside = set(world) - shell
    assert (inside and all(world[p] == "air" for p in inside)) if mode == "hollow" else not inside


def test_jobs_need_commands_and_small_areas(tmp_path, monkeypatch):
    file = tmp_path / "obra.json"
    with pytest.raises(TonyError, match="não tem etapas"):
        mc_jobs.load_jobs(file, {"etapas": []})
    with pytest.raises(TonyError, match="não tem comandos"):
        mc_jobs.load_jobs(file, {"etapas": [{"nome": "vazia"}]})
    monkeypatch.setattr(mc_jobs, "MAX_JOB_CHUNKS", 4)
    with pytest.raises(TonyError, match="chunks de uma vez"):
        mc_jobs.load_jobs(file, {"etapas": [{"comandos": ["setblock 0 64 0 stone", "setblock 100 64 0 stone"]}]})
    title, jobs = mc_jobs.load_jobs(file, {"nome": "  Vila  Nova ", "etapas": [{"comandos": ["setblock 0 64 0 stone"]}]})
    assert title == "Vila Nova" and jobs[0][0] == "etapa 1"


# ---------------------------------------------------------------- datapack
def test_forceload_groups_cover_the_area_in_blocks_of_chunks():
    assert mc_jobs._groups((0, 0, 20 * 16 - 1, 15)) == [(0, 0, 239, 15), (240, 0, 319, 15)]
    assert mc_jobs._groups((-5, -5, 5, 5)) == [(-16, -16, 15, 15)]


def test_job_functions_load_wait_build_clean_and_chain(monkeypatch):
    monkeypatch.setattr(mc_jobs, "COMMANDS_PER_TICK", 2)
    first = [c for text in ("setblock 0 64 0 stone", "setblock 1 64 0 stone", "setblock 2 64 0 stone") for c in _parse(text)]
    files = mc_jobs.job_functions("tony_vila", "vila", [("chão", first), ("casa", _parse("setblock 40 64 0 stone"))])
    assert files["e0"] == ["forceload add 0 0 15 15", "schedule function tony_vila:e0p0 5t"]
    assert files["e0p0"][0] == "execute unless loaded 0 0 0 run return run schedule function tony_vila:e0p0 10t"
    assert files["e0p0"][-1] == "schedule function tony_vila:e0p1 1t"  # 2 comandos por tick: o 3º vai no próximo
    assert files["e0p1"][0] == "setblock 2 64 0 stone" and "forceload remove 0 0 15 15" in files["e0p1"]
    assert any(line.startswith("kill @e[type=item,x=0,") for line in files["e0p1"])
    assert "[Tony: vila] 1/2: chão" in files["e0p1"][-2] and files["e0p1"][-1] == "schedule function tony_vila:e1 1t"
    assert files["e1p0"][-1] == "schedule function tony_vila:fim 1t" and "[Tony: vila] Pronto!" in files["fim"][0]


# ---------------------------------------------------------------- a obra inteira, com um jogo de mentira
class JobsGame(FakeGame):
    """O jogo de mentira dos testes de obra, rodando as etapas e0p0, e0p1, e1p0... em ordem."""

    def chat(self, command):
        self.sent.append(command)
        if command.startswith("/function ") and not self.silent:
            ns = command.split()[1].split(":")[0]
            pack = self.world / "datapacks" / ns
            title = json.loads((pack / "tony.json").read_text(encoding="utf-8"))["nome"]
            folder = pack / "data" / ns / "function"

            def step(path: Path) -> tuple[int, int]:
                job, part = path.stem[1:].split("p")
                return int(job), int(part)

            for path in sorted(folder.glob("e*p*.mcfunction"), key=step):
                self._run(path.read_text(encoding="utf-8").splitlines())
            with self.log.open("a") as handle:
                handle.write(f"[x] [Render thread/INFO]: [System] [CHAT] [Tony: {title}] ...\n"
                             f"[x] [Render thread/INFO]: [System] [CHAT] [Tony: {title}] Pronto!\n")
        return {"chat": command, "replies": []}


@pytest.fixture
def game(tmp_path, monkeypatch):
    return JobsGame(tmp_path, monkeypatch)


def _jobs_plan(folder, jobs, name="vila"):
    path = folder / f"{name}.json"
    path.write_text(json.dumps({"nome": name, "etapas": jobs}), encoding="utf-8")
    return path


def test_build_by_steps_backs_up_runs_checks_and_removes_the_pack(game, tmp_path):
    plan = _jobs_plan(tmp_path, [{"nome": "chão", "comandos": ["fill 0 63 0 3 63 3 grass_block"]},
                                 {"nome": "casa", "comandos": ["setblock 0 64 0 oak_planks", "setblock 1 64 0 oak_planks",
                                                               "fill 0 64 0 0 64 0 stone", "summon cow 2 64 2"]}])
    result = mc_build.build(str(plan))  # a mesma frase das obras: o "etapas" no plano escolhe este caminho
    assert result["finished"] and result["stages"] == 2 and result["commands"] == 5
    assert (result["checked"], result["wrong"]) == (1, 0)  # (0,64,0) é coberto pelo fill depois: não conta
    assert game.blocks[(0, 64, 0)] == "minecraft:stone" and game.blocks[(3, 63, 3)] == "minecraft:grass_block"
    assert game.sent[:2] == ["/reload", "/function tony_vila:construir"] and result["datapack_removed"]
    assert not (game.world / "datapacks" / "tony_vila").exists() and result["backup"] == "/copia"


def test_build_by_steps_reports_blocks_that_did_not_stay(game, tmp_path, monkeypatch):
    real_run = game._run
    monkeypatch.setattr(game, "_run", lambda lines: real_run([line for line in lines if "1 64 0" not in line]))
    result = mc_build.build(str(_jobs_plan(tmp_path, [{"comandos": ["setblock 1 64 0 oak_planks"]}])))
    assert result["wrong"] == 1 and result["wrong_examples"][0]["found"] == "minecraft:air"


def test_build_by_steps_refuses_unknown_blocks_before_touching_the_world(game, tmp_path):
    with pytest.raises(TonyError, match="não existem"):
        mc_build.build(str(_jobs_plan(tmp_path, [{"comandos": ["setblock 0 64 0 diamond_block"]}])))
    assert game.sent == [] and not (game.world / "datapacks").exists()


def test_leftover_command_build_points_to_the_backup(game, tmp_path):
    pack = game.world / "datapacks" / "tony_vila"
    pack.mkdir(parents=True)
    (pack / "tony.json").write_text(json.dumps({"nome": "vila", "namespace": "tony_vila", "tipo": "comandos",
                                                "backup": "/copia", "criado": "2026-12-14 21:00:00"}), encoding="utf-8")
    with pytest.raises(TonyError, match="não tem desfazer") as info:
        mc_build.undo("vila")
    assert "/copia" in info.value.hint
    with pytest.raises(TonyError, match="não terminou"):
        mc_build.build(str(_jobs_plan(tmp_path, [{"comandos": ["setblock 0 64 0 stone"]}])))
