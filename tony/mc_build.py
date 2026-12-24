"""Constrói no Minecraft a partir de um plano de blocos: datapack em etapas, com backup e desfazer.

Plano = arquivo JSON {"nome": "muralha", "blocos": {"x,y,z": "minecraft:stone_bricks", ...}}
(ou só o dicionário de blocos). build() faz tudo, nesta ordem:
  1. confere os nomes dos blocos no jar da versão do jogo;
  2. salva (pausando) e faz backup do mundo inteiro;
  3. lê o que já existe em cada posição: não destrói blocos (só com "substituindo") e guarda o
     que havia, para o desfazer devolver tudo exatamente como era;
  4. grava o datapack em <mundo>/datapacks/tony_<nome> e manda /reload e /function pelo chat;
  5. acompanha o progresso no log do jogo, salva de novo e confere bloco a bloco.

Por que um datapack e não comandos soltos? /fill só mexe em chunks carregados e tem limite de
blocos por comando. Cada etapa do datapack carrega (forceload) só o pedaço dela, espera os chunks
ficarem prontos, preenche juntando blocos iguais em caixas, solta o pedaço e chama a próxima etapa.
Precisa do Minecraft 1.20.3 ou mais novo (usa "return run") e de comandos liberados no mundo.
"""

from __future__ import annotations

import json
import re
import shutil
import time
import zipfile
from collections import defaultdict
from pathlib import Path
from typing import Any

from tony import mc_log, mc_play, mc_scan, mc_world
from tony.errors import TonyError
from tony.mc_chunks import AIR, UNKNOWN, block_name
from tony.textutil import fold

Pos = tuple[int, int, int]
Box = tuple[str, int, int, int, int, int, int]  # estado, x0, y0, z0, x1, y1, z1
PREFIX, TAG, MANIFEST = "tony_", "Tony", "tony.json"
JOBS_KIND = "comandos"     # "tipo" no tony.json das obras por etapas de comandos (tony/mc_jobs.py)
DONE, UNDONE = "Pronto!", "Desfeito."
STAGE_CELL = 32            # cada etapa constrói um quadrado de 32x32 blocos (no máximo 3x3 chunks)
MAX_FILL_BLOCKS = 32768    # limite padrão de blocos de um /fill
SETTLE_TICKS, RETRY_TICKS, NEXT_TICKS, START_TICKS = 5, 10, 1, 2
RELOAD_SECONDS = 3.0
START_TRIES, START_WAIT_SECONDS = 3, 5.0
BASE_TIMEOUT_SECONDS, SECONDS_PER_STAGE, MAX_TIMEOUT_SECONDS = 60.0, 3.0, 600.0
NEW_PACK_SCHEMA = 82       # a partir deste formato o pack.mcmeta usa min_format/max_format
SINGULAR_FOLDER_FROM = 45  # a partir deste formato a pasta é "function" (antes "functions")
MAX_SLUG, MAX_TITLE, MAX_EXAMPLES = 40, 60, 5
AIR_STATE = "minecraft:air"
# Pode ser trocado sem "substituindo": ar e plantinhas soltas por cima do chão.
SOFT = AIR | frozenset("minecraft:" + n for n in ("short_grass", "tall_grass", "fern", "large_fern", "dead_bush", "snow"))
# Blocos presos em outro (escada de mão, tocha, botão...): vão depois das paredes onde se apoiam.
HANGING_WORDS = ("ladder", "torch", "lantern", "button", "lever", "sign", "banner", "rail", "carpet",
                 "pressure_plate", "tripwire_hook", "vine", "door")
# Propriedades que o jogo recalcula sozinho pelos vizinhos (cerca ligando na outra, escada de canto...).
SHAPE_PROPS = frozenset({"north", "south", "east", "west", "up", "down", "shape", "waterlogged", "distance"})
# O jogo grava o estado PADRÃO só com o nome ("minecraft:oak_door" = virada para o norte, metade de baixo,
# fechada...). Para comparar, cada propriedade ausente vale o padrão: o geral e as exceções por nome.
DEFAULTS = {"facing": "north", "half": "bottom", "axis": "y", "type": "bottom", "rotation": "0", "hinge": "left",
            "face": "wall", "part": "foot", "attachment": "floor", "open": "false", "powered": "false",
            "lit": "false", "hanging": "false", "occupied": "false", "in_wall": "false", "candles": "1",
            "layers": "1", "age": "0", "power": "0"}
DEFAULT_EXCEPTIONS = (
    (("_door", "tall_grass", "large_fern", "sunflower", "lilac", "rose_bush", "peony", "tall_seagrass"), {"half": "lower"}),
    (("chest",), {"type": "single"}), (("hopper",), {"facing": "down"}), (("observer",), {"facing": "south"}),
    (("end_rod", "lightning_rod", "amethyst", "shulker_box"), {"facing": "up"}),
    (("campfire", "redstone_torch", "redstone_wall_torch"), {"lit": "true"}),
    # 26.x: bandeira em pé sem propriedades na paleta = virada para o norte (o jogo confirma rotation=8)
    (("_banner",), {"rotation": "8"}),
)
_STATE_RE = re.compile(r"^(?:[a-z0-9_.-]+:)?[a-z0-9_/.-]+(?:\[[a-z0-9_]+=[a-z0-9_]+(?:,[a-z0-9_]+=[a-z0-9_]+)*\])?$")
PLAN_HINT = ('O plano é um JSON: {"nome": "casa", "blocos": {"10,64,-3": "minecraft:stone_bricks", '
             '"11,64,-3": "minecraft:oak_stairs[facing=east]"}}.')


# ---------------------------------------------------------------- plano
def _position(key: str) -> Pos:
    try:
        x, y, z = (int(part) for part in str(key).split(","))
    except ValueError as exc:
        raise TonyError(f"Posição inválida no plano: '{key}'.", 'Use "x,y,z", ex.: "10,64,-3".') from exc
    return x, y, z


def _state(key: str, value: Any) -> str:
    # Validar aqui impede que um texto estranho vire um comando a mais dentro do datapack.
    if not isinstance(value, str) or not _STATE_RE.match(value):
        raise TonyError(f"Bloco inválido em {key}: {value!r}.", 'Use o nome do jogo, ex.: "minecraft:stone_bricks".')
    return value if ":" in value.split("[", 1)[0] else "minecraft:" + value


def read_plan_file(path: str, cwd: str | None = None) -> tuple[Path, Any]:
    """(arquivo, conteúdo JSON) de um plano; caminho relativo parte de cwd."""
    file = Path(path).expanduser()
    if not file.is_absolute() and cwd:
        file = Path(cwd) / file
    try:
        return file, json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise TonyError(f"Não consegui ler o plano {file}: {exc}", PLAN_HINT) from exc


def load_plan(path: str, cwd: str | None = None) -> tuple[str, dict[Pos, str]]:
    """(nome, {(x, y, z): estado}) de um plano JSON."""
    return parse_plan(*read_plan_file(path, cwd))


def parse_plan(file: Path, data: Any) -> tuple[str, dict[Pos, str]]:
    """(nome, {(x, y, z): estado}) do conteúdo de um plano de blocos."""
    name = file.stem
    if isinstance(data, dict) and isinstance(data.get("blocos"), dict):
        name, data = str(data.get("nome") or name), data["blocos"]
    if not isinstance(data, dict) or not data:
        raise TonyError(f"O plano {file} não tem blocos.", PLAN_HINT)
    title = re.sub(r"\s+", " ", name).strip()[:MAX_TITLE] or "obra"
    return title, {_position(key): _state(key, value) for key, value in data.items()}


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9_]+", "_", fold(name)).strip("_")[:MAX_SLUG] or "obra"


def _props(state: str) -> dict[str, str]:
    if "[" not in state:
        return {}
    return dict(part.split("=", 1) for part in state[:-1].split("[", 1)[1].split(","))


def default_value(name: str, prop: str) -> str | None:
    """Valor padrão de uma propriedade do bloco; None = desconhecido (essa propriedade não é conferida)."""
    for words, values in DEFAULT_EXCEPTIONS:
        if prop in values and any(word in name for word in words):
            return values[prop]
    return DEFAULTS.get(prop)


def same_block(planned: str, saved: str | None) -> bool:
    """O bloco salvo é o planejado? Ignora o que o jogo recalcula (SHAPE_PROPS); ausente = valor padrão."""
    if saved is None or block_name(planned) != block_name(saved):
        return False
    have, name = _props(saved), block_name(saved)
    for key, value in _props(planned).items():
        found = have.get(key) or default_value(name, key)
        if key not in SHAPE_PROPS and found is not None and found != value:
            return False
    return True


# ---------------------------------------------------------------- comandos
def fill_boxes(blocks: dict[Pos, str]) -> list[Box]:
    """Junta blocos iguais e vizinhos em caixas: primeiro em fileiras (x), depois em paredes (y), depois em z."""
    rows: dict[tuple, list[list[int]]] = defaultdict(list)
    for (x, y, z), state in sorted(blocks.items(), key=lambda kv: (kv[1], kv[0][1], kv[0][2], kv[0][0])):
        row = rows[(state, y, z)]
        if row and row[-1][1] == x - 1:
            row[-1][1] = x
        else:
            row.append([x, x])
    walls: dict[tuple, list[list[int]]] = defaultdict(list)
    for (state, y, z), row in sorted(rows.items(), key=lambda kv: (kv[0][0], kv[0][2], kv[0][1])):
        for x0, x1 in row:
            stack = walls[(state, z, x0, x1)]
            if stack and stack[-1][1] == y - 1:
                stack[-1][1] = y
            else:
                stack.append([y, y])
    boxes: dict[tuple, list[list[int]]] = defaultdict(list)
    for (state, z, x0, x1), stack in sorted(walls.items(), key=lambda kv: (kv[0][0], kv[0][2], kv[0][3], kv[0][1])):
        for y0, y1 in stack:
            plates = boxes[(state, x0, x1, y0, y1)]
            if plates and plates[-1][1] == z - 1:
                plates[-1][1] = z
            else:
                plates.append([z, z])
    return [(state, x0, y0, z0, x1, y1, z1)
            for (state, x0, x1, y0, y1), plates in boxes.items() for z0, z1 in plates]


def _limited(boxes: list[Box]) -> list[Box]:
    """Corta em fatias (no eixo y) as caixas maiores que o limite de um /fill."""
    out = []
    for state, x0, y0, z0, x1, y1, z1 in boxes:
        layer = (x1 - x0 + 1) * (z1 - z0 + 1)
        step = max(1, MAX_FILL_BLOCKS // layer)
        out += [(state, x0, y, z0, x1, min(y + step - 1, y1), z1) for y in range(y0, y1 + 1, step)]
    return out


def commands_for(blocks: dict[Pos, str]) -> list[str]:
    """Comandos /fill e /setblock; os blocos pendurados vêm por último."""
    hanging = {pos: s for pos, s in blocks.items() if any(word in block_name(s) for word in HANGING_WORDS)}
    solid = {pos: s for pos, s in blocks.items() if pos not in hanging}
    commands = []
    for group in (solid, hanging):
        for state, x0, y0, z0, x1, y1, z1 in sorted(_limited(fill_boxes(group)), key=lambda b: (b[2], b[1], b[3])):
            short = state.removeprefix("minecraft:")
            if (x0, y0, z0) == (x1, y1, z1):
                commands.append(f"setblock {x0} {y0} {z0} {short}")
            else:
                commands.append(f"fill {x0} {y0} {z0} {x1} {y1} {z1} {short}")
    return commands


def split_stages(blocks: dict[Pos, str]) -> list[tuple[str, dict[Pos, str]]]:
    """Etapas de STAGE_CELL x STAGE_CELL blocos, fileira por fileira (de norte a sul, de oeste a leste)."""
    cells: dict[tuple[int, int], dict[Pos, str]] = defaultdict(dict)
    for (x, y, z), state in blocks.items():
        cells[(z // STAGE_CELL, x // STAGE_CELL)][(x, y, z)] = state
    stages = []
    for key in sorted(cells):
        part = cells[key]
        xs, zs = [p[0] for p in part], [p[2] for p in part]
        stages.append((f"x {min(xs)}..{max(xs)}, z {min(zs)}..{max(zs)}", part))
    return stages


def _say(text: str, color: str) -> str:
    return "tellraw @a " + json.dumps({"text": text, "color": color}, ensure_ascii=False)


def stage_functions(ns: str, title: str, stages: list[tuple[str, dict[Pos, str]]], prefix: str, end: str) -> dict[str, list[str]]:
    """Funções de cada etapa: <prefix>N carrega o pedaço; <prefix>Nb espera os chunks, constrói e chama a próxima."""
    files = {}
    for i, (label, blocks) in enumerate(stages):
        xs, zs = [p[0] for p in blocks], [p[2] for p in blocks]
        x0, x1, z0, z1 = min(xs), max(xs), min(zs), max(zs)
        files[f"{prefix}{i}"] = [f"forceload add {x0} {z0} {x1} {z1}", f"schedule function {ns}:{prefix}{i}b {SETTLE_TICKS}t"]
        waits = [f"execute unless loaded {cx * 16} 0 {cz * 16} run return run schedule function {ns}:{prefix}{i}b {RETRY_TICKS}t"
                 for cx in range(x0 >> 4, (x1 >> 4) + 1) for cz in range(z0 >> 4, (z1 >> 4) + 1)]
        after = f"{ns}:{prefix}{i + 1}" if i + 1 < len(stages) else f"{ns}:{end}"
        files[f"{prefix}{i}b"] = [*waits, *commands_for(blocks), f"forceload remove {x0} {z0} {x1} {z1}",
                                  _say(f"[{TAG}: {title}] {i + 1}/{len(stages)}: {label}", "aqua"),
                                  f"schedule function {after} {NEXT_TICKS}t"]
    return files


def pack_functions(ns: str, title: str, stages: list, undo: list) -> dict[str, list[str]]:
    """Todas as funções: construir (s0, s0b, s1...), fim, desfazer (d0, d0b...) e d_fim."""
    total = sum(len(blocks) for _, blocks in stages)
    files = {
        "construir": [_say(f"[{TAG}: {title}] Construindo {total} blocos em {len(stages)} etapas...", "gold"),
                      f"schedule function {ns}:s0 {START_TICKS}t"],
        "fim": [_say(f"[{TAG}: {title}] {DONE}", "gold")],
        "desfazer": [_say(f"[{TAG}: {title}] Desfazendo...", "gold"), f"schedule function {ns}:d0 {START_TICKS}t"],
        "d_fim": [_say(f"[{TAG}: {title}] {UNDONE}", "gold")],
    }
    files.update(stage_functions(ns, title, stages, "s", "fim"))
    files.update(stage_functions(ns, title, undo, "d", "d_fim"))
    return files


def write_pack(folder: Path, ns: str, files: dict[str, list[str]], pack_format: int, manifest: dict[str, Any]) -> None:
    functions = folder / "data" / ns / ("function" if pack_format >= SINGULAR_FOLDER_FROM else "functions")
    functions.mkdir(parents=True)
    for name, lines in files.items():
        (functions / f"{name}.mcfunction").write_text("\n".join(lines) + "\n", encoding="utf-8")
    description = f"[{TAG}] {manifest['nome']} - /function {ns}:construir"
    if pack_format >= NEW_PACK_SCHEMA:
        meta = {"description": description, "min_format": pack_format, "max_format": pack_format}
    else:
        meta = {"description": description, "pack_format": pack_format}
    (folder / "pack.mcmeta").write_text(json.dumps({"pack": meta}, ensure_ascii=False), encoding="utf-8")
    (folder / MANIFEST).write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")


# ---------------------------------------------------------------- jogo
def jar_info(world: Path) -> tuple[int, frozenset[str]]:
    """(formato de datapack, nomes de todos os blocos) lidos do jar da versão que abriu o mundo."""
    version = mc_world.game_version(world) or "?"
    jar = mc_world.game_dir(world) / "versions" / version / f"{version}.jar"
    if not jar.is_file():
        raise TonyError(f"Não achei o jogo da versão {version} ({jar}).",
                        "O Tony lê o formato do datapack e os nomes dos blocos desse arquivo; abra o mundo nessa versão.")
    with zipfile.ZipFile(jar) as archive:
        info = json.loads(archive.read("version.json"))
        names = frozenset("minecraft:" + Path(n).stem for n in archive.namelist()
                          if n.startswith("assets/minecraft/blockstates/") and n.endswith(".json"))
    pack = info.get("pack_version")
    return int(pack.get("data_major", pack.get("data", 0)) if isinstance(pack, dict) else pack), names


def _run_function(world: Path, ns: str, title: str, function: str, done: str, stages: int,
                  limit: float | None = None) -> dict[str, Any]:
    """/reload e /function pelo chat; acompanha as mensagens do datapack no log até a última.

    limit = segundos de espera pelo fim (None = estimado pelo número de etapas, até MAX_TIMEOUT_SECONDS).
    """
    log = mc_log.log_path(world)
    if log is None:
        raise TonyError("Não achei o log do jogo (logs/latest.log).", "O Tony acompanha a obra pelo log do jogo.")
    offset = mc_log.log_end(log)
    mc_play.chat("/reload")
    time.sleep(RELOAD_SECONDS)
    lines, offset = mc_log.read_since(log, offset)
    problems = [line for line in lines if ns in line and "ERROR" in line]
    if problems:
        raise TonyError("O jogo recusou o datapack: " + problems[0][-240:], "Isso é um bug do Tony: reporte com a mensagem.")
    prefix, seen, started = f"[{TAG}: {title}]", [], False
    for _ in range(START_TRIES):  # o /reload pode demorar: tenta de novo se a função ainda não existe
        mc_play.chat(f"/function {ns}:{function}")
        more, offset, started = mc_log.follow(log, offset, lambda text: text.startswith(prefix), START_WAIT_SECONDS)
        seen += more
        if started:
            break
    if not started:
        raise TonyError(f"O jogo não rodou /function {ns}:{function}. Respostas: " + (" | ".join(seen[-4:]) or "nenhuma"),
                        "O mundo precisa aceitar comandos (Permitir comandos, ou Abrir para LAN com comandos) "
                        "e o jogo precisa ser 1.20.3 ou mais novo.")
    final = f"{prefix} {done}"
    finished = final in seen  # obra pequena: o "Pronto!" pode ter vindo junto com a 1ª mensagem
    if not finished:
        wait = limit or min(MAX_TIMEOUT_SECONDS, BASE_TIMEOUT_SECONDS + SECONDS_PER_STAGE * stages)
        more, offset, finished = mc_log.follow(log, offset, lambda text: text == final, wait)
        seen += more
    progress = [text for text in seen if text.startswith(prefix)]
    return {"finished": finished, "progress": progress[-MAX_EXAMPLES:], "messages": len(progress)}


def _check_ready(folder: Path, title: str) -> None:
    if not mc_play.game_window_open():
        raise TonyError("O Minecraft não está aberto.", 'Abra o jogo e entre no mundo (tony "joga minecraft").')
    if folder.exists():
        raise TonyError(f"Já existe uma obra '{title}' neste mundo ({folder.name}).",
                        f'Desfaça antes (tony "desfaz a obra {title} no minecraft") ou use outro "nome" no plano.')


def _split_work(plan: dict[Pos, str], before: dict[Pos, str | None], replace: bool) -> tuple[dict[Pos, str], int, int]:
    """(o que construir, quantos já estavam certos, quantos blocos existentes foram preservados)."""
    todo, ready, kept = {}, 0, 0
    for pos, state in plan.items():
        old = before.get(pos)
        if old is not None and same_block(state, old):
            ready += 1
        elif old is not None and (old == UNKNOWN or old.startswith("legacy:") or
                                  (not replace and block_name(old) not in SOFT)):
            kept += 1  # nunca destrói o que já existe, a não ser que a frase diga "substituindo"
        else:
            todo[pos] = state
    return todo, ready, kept


def build(plan: str, replace: bool = False, cwd: str | None = None) -> dict[str, Any]:
    """Constrói o plano no mundo aberto no jogo (com backup antes e conferência depois)."""
    file, data = read_plan_file(plan, cwd)
    if isinstance(data, dict) and "etapas" in data:  # obra grande por etapas de comandos
        from tony import mc_jobs  # import local: o mc_jobs usa este módulo

        return mc_jobs.build(file, data)
    title, blocks = parse_plan(file, data)
    world = mc_world.newest_world()  # o mundo aberto no jogo é o último que foi salvo
    ns = PREFIX + _slug(title)
    folder = world / "datapacks" / ns
    _check_ready(folder, title)
    pack_format, names = jar_info(world)
    unknown = sorted({block_name(state) for state in blocks.values()} - names)
    if unknown:
        raise TonyError("Blocos que não existem nesta versão do jogo: " + ", ".join(unknown[:10]),
                        "Corrija os nomes no plano (mesmos nomes do comando /setblock).")
    backup = mc_play.backup_world(world)
    if backup["saved_first"] is not True:
        raise TonyError(f"O mundo '{world.name}' não regravou ao pausar: ele está aberto no jogo?",
                        f"Entre nesse mundo e tente de novo (backup feito em {backup['backup']}).")
    before = mc_scan.blocks_at(world, blocks)
    todo, ready, kept = _split_work(blocks, before, replace)
    result: dict[str, Any] = {"world": world.name, "name": title, "planned": len(blocks), "already_there": ready,
                              "kept_existing": kept, "backup": backup["backup"]}
    if not todo:
        return {**result, "built": 0, "note": "nada a construir: o resto já estava no lugar ou foi preservado"}
    stages = split_stages(todo)
    undo = [(f"desfaz {label}", {pos: before.get(pos) or AIR_STATE for pos in part}) for label, part in stages]
    manifest = {"nome": title, "namespace": ns, "etapas": len(stages), "blocos": len(todo),
                "criado": time.strftime("%Y-%m-%d %H:%M:%S"), "backup": backup["backup"], "substituindo": replace}
    write_pack(folder, ns, pack_functions(ns, title, stages, undo), pack_format, manifest)
    run = _run_function(world, ns, title, "construir", DONE, len(stages))
    saved = mc_play.save_world(world)
    after = mc_scan.blocks_at(world, todo)
    wrong = [pos for pos, state in todo.items() if not same_block(state, after.get(pos))]
    return {**result, "built": len(todo) - len(wrong), "stages": len(stages), "datapack": str(folder), **run,
            "verified_after_save": saved, "wrong": len(wrong),
            "wrong_examples": [{"pos": list(p), "planned": todo[p], "found": after.get(p)} for p in wrong[:MAX_EXAMPLES]],
            "undo": f'tony "desfaz a obra {title} no minecraft"'}


def _tony_packs(world: Path) -> list[tuple[Path, dict[str, Any]]]:
    found = []
    for folder in sorted((world / "datapacks").glob(PREFIX + "*")):
        try:
            found.append((folder, json.loads((folder / MANIFEST).read_text(encoding="utf-8"))))
        except (OSError, ValueError):
            continue  # pasta sem o arquivo do Tony: não é obra dele, não mexe
    return sorted(found, key=lambda item: str(item[1].get("criado", "")), reverse=True)


def undo(name: str | None = None) -> dict[str, Any]:
    """Desfaz uma obra do Tony (a mais recente, ou a do nome) e apaga o datapack dela."""
    world = mc_world.newest_world()
    packs = _tony_packs(world)
    if name:
        packs = [p for p in packs if _slug(str(p[1].get("nome", ""))) == _slug(name) or p[0].name == PREFIX + _slug(name)]
    if not packs:
        raise TonyError(f"Nenhuma obra do Tony {'chamada ' + repr(name) + ' ' if name else ''}no mundo '{world.name}'.",
                        "As obras ficam em <mundo>/datapacks/tony_*.")
    folder, manifest = packs[0]
    if manifest.get("tipo") == JOBS_KIND:
        raise TonyError(f"A obra '{manifest['nome']}' foi feita por comandos: não tem desfazer bloco a bloco.",
                        f"Para voltar atrás, restaure o backup de antes dela: {manifest.get('backup')}.")
    if not mc_play.game_window_open():
        raise TonyError("O Minecraft não está aberto.", "Entre no mundo para desfazer.")
    run = _run_function(world, manifest["namespace"], manifest["nome"], "desfazer", UNDONE, int(manifest.get("etapas", 1)))
    if run["finished"]:
        shutil.rmtree(folder)  # só a pasta que o próprio Tony criou (tem o tony.json)
    return {"world": world.name, "name": manifest["nome"], **run, "datapack_removed": run["finished"],
            "backup_before_build": manifest.get("backup")}
