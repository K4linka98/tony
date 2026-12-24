"""Obra grande por etapas de comandos: datapack que roda listas de fill/setblock/summon pedaço por pedaço.

Para obras que não cabem num plano de blocos (uma cidade inteira, terreno, animais). Plano = JSON
{"nome": "cidade", "etapas": [{"nome": "Terreno", "comandos": ["fill 0 3 0 127 3 127 grass_block", ...]}, ...]}
e a mesma frase das obras: tony "constrói o plano cidade.json no minecraft". Só valem fill, setblock e
summon com coordenadas absolutas (números): é delas que sai a área que cada etapa carrega. Cada etapa:
  1. carrega (forceload) a área que os comandos tocam, em grupos de até 15x15 chunks;
  2. espera os chunks ficarem prontos e roda os comandos (no máximo COMMANDS_PER_TICK por tick);
  3. recolhe os itens soltos nessa área (tocha ou porta que caiu ao trocar o bloco vizinho);
  4. solta a área, avisa no chat e chama a próxima.
/fill maior que o limite do jogo vira vários pedaços. Antes de tudo faz backup do mundo inteiro; no fim
salva, confere os setblocks que nenhum comando posterior cobre e tira o datapack. Não há desfazer
bloco a bloco: para voltar atrás, restaure o backup.
"""

from __future__ import annotations

import json
import math
import re
import shutil
import time
from collections import defaultdict
from pathlib import Path
from typing import Any, NamedTuple

from tony import mc_build, mc_play, mc_scan, mc_world
from tony.errors import TonyError
from tony.mc_chunks import block_name

Box = tuple[int, int, int, int, int, int]  # x0, y0, z0, x1, y1, z1 (x0 <= x1, y0 <= y1, z0 <= z1)
Area = tuple[int, int, int, int]           # x0, z0, x1, z1
COMMANDS_PER_TICK = 20000  # o jogo corta uma função depois de 65536 comandos num tick
FORCELOAD_GROUP = 15       # /forceload aceita até 256 chunks por vez: grupos de 15x15
MAX_JOB_CHUNKS = 2048      # etapa maior que isso carregaria chunks demais de uma vez
MAX_JOBS, MAX_COMMANDS, MAX_LABEL = 5000, 2_000_000, 60
VERIFY_MAX = 50_000        # setblocks conferidos no fim (amostra espalhada quando há mais)
SECONDS_PER_JOB, COMMANDS_PER_SECOND, MAX_SECONDS = 3.0, 200.0, 3 * 3600.0
ITEM_Y, ITEM_HEIGHT = -64, 384  # faixa de altura onde os itens soltos são recolhidos
_NAME = r"(?:[a-z0-9_.-]+:)?[a-z0-9_/.-]+"
_STATE = _NAME + r"(?:\[[a-z0-9_]+=[a-z0-9_]+(?:,[a-z0-9_]+=[a-z0-9_]+)*\])?"
_INT, _NUM = r"(-?\d+)", r"(-?\d+(?:\.\d+)?)"
FILL_RE = re.compile(rf"^fill {_INT} {_INT} {_INT} {_INT} {_INT} {_INT} ({_STATE})"
                     rf"(?: (?:replace(?: ({_STATE}))?|(destroy|hollow|keep|outline|strict)))?$")
SETBLOCK_RE = re.compile(rf"^setblock {_INT} {_INT} {_INT} ({_STATE})(?: (destroy|keep|replace|strict))?$")
SUMMON_RE = re.compile(rf"^summon ({_NAME}) {_NUM} {_NUM} {_NUM}(?: \{{[^\n\r]*\}})?$")
HINT = ('Plano por etapas = JSON {"nome": "cidade", "etapas": [{"nome": "Terreno", "comandos": '
        '["fill 0 3 0 15 3 15 grass_block", "setblock 1 4 1 oak_door[facing=south]", "summon cow 2 4 2"]}]}; '
        "só fill, setblock e summon, com coordenadas absolutas.")


class Command(NamedTuple):
    text: str                # como vai para o datapack
    kind: str                # fill, setblock ou summon
    box: Box                 # o que ele toca
    state: str | None        # bloco que fica no lugar (setblock que sempre troca): conferido no fim
    blocks: tuple[str, ...]  # blocos citados (conferidos no jar do jogo antes de tudo)


# ---------------------------------------------------------------- plano
def _full(state: str) -> str:
    return state if ":" in state.split("[", 1)[0] else "minecraft:" + state


def _volume(box: Box) -> int:
    x0, y0, z0, x1, y1, z1 = box
    return (x1 - x0 + 1) * (y1 - y0 + 1) * (z1 - z0 + 1)


def _pieces(box: Box) -> list[Box]:
    """Corta a caixa ao meio (no lado maior) até cada pedaço caber num /fill."""
    if _volume(box) <= mc_build.MAX_FILL_BLOCKS:
        return [box]
    low, high = list(box[:3]), list(box[3:])
    axis = max(range(3), key=lambda a: high[a] - low[a])
    middle = (low[axis] + high[axis]) // 2
    first_high, second_low = high.copy(), low.copy()
    first_high[axis], second_low[axis] = middle, middle + 1
    return _pieces((*low, *first_high)) + _pieces((*second_low, *high))  # type: ignore[arg-type]


def _faces(box: Box) -> list[Box]:
    x0, y0, z0, x1, y1, z1 = box
    return [(x0, y0, z0, x0, y1, z1), (x1, y0, z0, x1, y1, z1), (x0, y0, z0, x1, y0, z1),
            (x0, y1, z0, x1, y1, z1), (x0, y0, z0, x1, y1, z0), (x0, y0, z1, x1, y1, z1)]


def _inside(box: Box) -> Box | None:
    x0, y0, z0, x1, y1, z1 = box
    if min(x1 - x0, y1 - y0, z1 - z0) < 2:
        return None
    return (x0 + 1, y0 + 1, z0 + 1, x1 - 1, y1 - 1, z1 - 1)


def _fill(box: Box, state: str, tail: str, blocks: tuple[str, ...]) -> Command:
    x0, y0, z0, x1, y1, z1 = box
    return Command(f"fill {x0} {y0} {z0} {x1} {y1} {z1} {state}{tail}", "fill", box, None, blocks)


def _fills(box: Box, state: str, tail: str, mode: str | None, blocks: tuple[str, ...]) -> list[Command]:
    if _volume(box) <= mc_build.MAX_FILL_BLOCKS:
        return [_fill(box, state, tail, blocks)]
    if mode in ("hollow", "outline"):  # casca = as 6 paredes; "hollow" ainda enche o miolo de ar
        parts = [(face, state) for face in _faces(box)]
        inside = _inside(box)
        if mode == "hollow" and inside:
            parts.append((inside, "air"))
        return [_fill(piece, part_state, "", blocks) for part, part_state in parts for piece in _pieces(part)]
    return [_fill(piece, state, tail, blocks) for piece in _pieces(box)]


def parse_command(text: Any, where: str) -> list[Command]:
    """Um comando do plano -> um ou mais (um /fill grande vira vários pedaços)."""
    line = text.strip().removeprefix("/") if isinstance(text, str) else ""
    if match := FILL_RE.match(line):
        x0, y0, z0, x1, y1, z1 = (int(v) for v in match.groups()[:6])
        state, replace_filter, mode = match.group(7), match.group(8), match.group(9)
        box = (min(x0, x1), min(y0, y1), min(z0, z1), max(x0, x1), max(y0, y1), max(z0, z1))
        blocks = (state, replace_filter) if replace_filter else (state,)
        return _fills(box, state, line[match.end(7):], mode, blocks)
    if match := SETBLOCK_RE.match(line):
        x, y, z = (int(v) for v in match.groups()[:3])
        state = match.group(4)
        always = match.group(5) in (None, "replace", "strict", "destroy")  # "keep" só põe se estiver vazio
        return [Command(line, "setblock", (x, y, z, x, y, z), _full(state) if always else None, (state,))]
    if match := SUMMON_RE.match(line):
        x, y, z = (math.floor(float(v)) for v in match.groups()[1:4])
        return [Command(line, "summon", (x, y, z, x, y, z), None, ())]
    raise TonyError(f"Comando inválido {where}: {str(text)[:80]!r}.", HINT)


def _area(commands: list[Command]) -> Area:
    """O retângulo (x0, z0, x1, z1) que os comandos tocam."""
    return (min(c.box[0] for c in commands), min(c.box[2] for c in commands),
            max(c.box[3] for c in commands), max(c.box[5] for c in commands))


def _chunks(area: Area) -> list[tuple[int, int]]:
    x0, z0, x1, z1 = area
    return [(cx, cz) for cx in range(x0 >> 4, (x1 >> 4) + 1) for cz in range(z0 >> 4, (z1 >> 4) + 1)]


def load_jobs(file: Path, data: Any) -> tuple[str, list[tuple[str, list[Command]]]]:
    """(nome, [(nome da etapa, comandos)]) do conteúdo de um plano por etapas."""
    raw = data.get("etapas") if isinstance(data, dict) else None
    if not isinstance(raw, list) or not raw:
        raise TonyError(f"O plano {file} não tem etapas.", HINT)
    if len(raw) > MAX_JOBS:
        raise TonyError(f"O plano tem {len(raw)} etapas; o máximo é {MAX_JOBS}.", "Junte etapas pequenas.")
    title = re.sub(r"\s+", " ", str(data.get("nome") or file.stem)).strip()[:mc_build.MAX_TITLE] or "obra"
    jobs, total = [], 0
    for number, job in enumerate(raw, 1):
        texts = job.get("comandos") if isinstance(job, dict) else None
        if not isinstance(texts, list) or not texts:
            raise TonyError(f"A etapa {number} do plano não tem comandos.", HINT)
        label = re.sub(r"\s+", " ", str(job.get("nome") or f"etapa {number}")).strip()[:MAX_LABEL]
        commands = [c for text in texts for c in parse_command(text, f"na etapa {number} ({label})")]
        chunks = len(_chunks(_area(commands)))
        if chunks > MAX_JOB_CHUNKS:
            raise TonyError(f"A etapa {number} ({label}) ocupa {chunks} chunks de uma vez.",
                            f"Divida em etapas menores (até {MAX_JOB_CHUNKS} chunks, uns 720x720 blocos).")
        total += len(commands)
        if total > MAX_COMMANDS:
            raise TonyError(f"O plano passa de {MAX_COMMANDS} comandos.", "Divida em mais de uma obra.")
        jobs.append((label, commands))
    return title, jobs


# ---------------------------------------------------------------- datapack
def _groups(area: Area) -> list[Area]:
    """Retângulos de forceload (até FORCELOAD_GROUP x FORCELOAD_GROUP chunks) que cobrem a área."""
    x0, z0, x1, z1 = area
    out = []
    for a in range(x0 >> 4, (x1 >> 4) + 1, FORCELOAD_GROUP):
        for b in range(z0 >> 4, (z1 >> 4) + 1, FORCELOAD_GROUP):
            c, d = min(a + FORCELOAD_GROUP - 1, x1 >> 4), min(b + FORCELOAD_GROUP - 1, z1 >> 4)
            out.append((a * 16, b * 16, c * 16 + 15, d * 16 + 15))
    return out


def _job_files(ns: str, title: str, index: int, count: int, label: str, commands: list[Command]) -> dict[str, list[str]]:
    """e<i> carrega a área; e<i>p0, e<i>p1... esperam os chunks, constroem, limpam e chamam a próxima etapa."""
    area = _area(commands)
    x0, z0, x1, z1 = area
    groups = _groups(area)
    files = {f"e{index}": [*(f"forceload add {a} {b} {c} {d}" for a, b, c, d in groups),
                           f"schedule function {ns}:e{index}p0 {mc_build.SETTLE_TICKS}t"]}
    waits = [f"execute unless loaded {cx * 16} 0 {cz * 16} run return run schedule function {ns}:e{index}p0 "
             f"{mc_build.RETRY_TICKS}t" for cx, cz in _chunks(area)]
    parts = [commands[k:k + COMMANDS_PER_TICK] for k in range(0, len(commands), COMMANDS_PER_TICK)]
    after = f"{ns}:e{index + 1}" if index + 1 < count else f"{ns}:fim"
    for k, part in enumerate(parts):
        lines = (waits if k == 0 else []) + [c.text for c in part]
        if k + 1 < len(parts):
            lines.append(f"schedule function {ns}:e{index}p{k + 1} {mc_build.NEXT_TICKS}t")
        else:
            lines += [f"kill @e[type=item,x={x0},y={ITEM_Y},z={z0},dx={x1 - x0 + 1},dy={ITEM_HEIGHT},dz={z1 - z0 + 1}]",
                      *(f"forceload remove {a} {b} {c} {d}" for a, b, c, d in groups),
                      mc_build._say(f"[{mc_build.TAG}: {title}] {index + 1}/{count}: {label}", "aqua"),
                      f"schedule function {after} {mc_build.NEXT_TICKS}t"]
        files[f"e{index}p{k}"] = lines
    return files


def job_functions(ns: str, title: str, jobs: list[tuple[str, list[Command]]]) -> dict[str, list[str]]:
    """Todas as funções: construir, as etapas (e0, e0p0, e1...) e fim."""
    total = sum(len(commands) for _, commands in jobs)
    start = f"[{mc_build.TAG}: {title}] Construindo: {total} comandos em {len(jobs)} etapas..."
    files = {"construir": [mc_build._say(start, "gold"), f"schedule function {ns}:e0 {mc_build.START_TICKS}t"],
             "fim": [mc_build._say(f"[{mc_build.TAG}: {title}] {mc_build.DONE}", "gold")]}
    for index, (label, commands) in enumerate(jobs):
        files.update(_job_files(ns, title, index, len(jobs), label, commands))
    return files


# ---------------------------------------------------------------- conferência e obra
def _covered_later(fills: dict[tuple[int, int], list[tuple[int, Box]]], pos: tuple[int, int, int], when: int) -> bool:
    x, y, z = pos
    return any(order > when and b[0] <= x <= b[3] and b[1] <= y <= b[4] and b[2] <= z <= b[5]
               for order, b in fills.get((x >> 4, z >> 4), ()))


def verify(world: Path, jobs: list[tuple[str, list[Command]]]) -> dict[str, Any]:
    """Confere no mundo salvo os setblocks que nenhum comando posterior cobre (amostra se forem muitos)."""
    final: dict[tuple[int, int, int], tuple[int, str]] = {}
    fills: dict[tuple[int, int], list[tuple[int, Box]]] = defaultdict(list)
    order = 0
    for _, commands in jobs:
        for c in commands:
            order += 1
            if c.kind == "fill":
                for chunk in _chunks((c.box[0], c.box[2], c.box[3], c.box[5])):
                    fills[chunk].append((order, c.box))
            elif c.kind == "setblock" and c.state:
                final[c.box[:3]] = (order, c.state)
            elif c.kind == "setblock":
                final.pop(c.box[:3], None)  # "keep": não dá para saber o que fica
    candidates = list(final)[::max(1, math.ceil(len(final) / VERIFY_MAX))]
    want = {p: final[p][1] for p in candidates if not _covered_later(fills, p, final[p][0])}
    found = mc_scan.blocks_at(world, want) if want else {}
    wrong = [p for p, state in want.items() if not mc_build.same_block(state, found.get(p))]
    return {"checked": len(want), "wrong": len(wrong),
            "wrong_examples": [{"pos": list(p), "planned": want[p], "found": found.get(p)}
                               for p in wrong[:mc_build.MAX_EXAMPLES]]}


def _check_leftover(folder: Path, title: str) -> None:
    try:
        kind = json.loads((folder / mc_build.MANIFEST).read_text(encoding="utf-8")).get("tipo")
    except (OSError, ValueError, AttributeError):
        return
    if kind == mc_build.JOBS_KIND:
        raise TonyError(f"A obra '{title}' ainda está neste mundo ({folder.name}): da última vez ela não terminou.",
                        f"Espere ela terminar no jogo, ou apague a pasta {folder} e mande de novo.")


def build(file: Path, data: Any) -> dict[str, Any]:
    """Obra por etapas de comandos no mundo aberto no jogo (backup antes, conferência depois)."""
    title, jobs = load_jobs(file, data)
    world = mc_world.newest_world()  # o mundo aberto no jogo é o último que foi salvo
    ns = mc_build.PREFIX + mc_build._slug(title)
    folder = world / "datapacks" / ns
    _check_leftover(folder, title)
    mc_build._check_ready(folder, title)
    pack_format, names = mc_build.jar_info(world)
    unknown = sorted({block_name(_full(b)) for _, commands in jobs for c in commands for b in c.blocks} - names)
    if unknown:
        raise TonyError("Blocos que não existem nesta versão do jogo: " + ", ".join(unknown[:10]),
                        "Corrija os nomes no plano (mesmos nomes do comando /setblock).")
    backup = mc_play.backup_world(world)
    if backup["saved_first"] is not True:
        raise TonyError(f"O mundo '{world.name}' não regravou ao pausar: ele está aberto no jogo?",
                        f"Entre nesse mundo e tente de novo (backup feito em {backup['backup']}).")
    total = sum(len(commands) for _, commands in jobs)
    manifest = {"nome": title, "namespace": ns, "tipo": mc_build.JOBS_KIND, "etapas": len(jobs), "comandos": total,
                "criado": time.strftime("%Y-%m-%d %H:%M:%S"), "backup": backup["backup"]}
    mc_build.write_pack(folder, ns, job_functions(ns, title, jobs), pack_format, manifest)
    limit = min(MAX_SECONDS, mc_build.BASE_TIMEOUT_SECONDS + SECONDS_PER_JOB * len(jobs) + total / COMMANDS_PER_SECOND)
    run = mc_build._run_function(world, ns, title, "construir", mc_build.DONE, len(jobs), limit=limit)
    result = {"world": world.name, "name": title, "stages": len(jobs), "commands": total, "backup": backup["backup"], **run}
    if not run["finished"]:
        return {**result, "datapack": str(folder),
                "note": "a obra continua rodando no jogo; o datapack fica no mundo até ela terminar"}
    saved = mc_play.save_world(world)
    shutil.rmtree(folder)  # pronta: só a pasta que o próprio Tony criou agora
    return {**result, **verify(world, jobs), "verified_after_save": saved, "datapack_removed": True,
            "undo": f"não há desfazer bloco a bloco: restaure o backup {backup['backup']}"}
