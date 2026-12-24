"""Minecraft de verdade: abrir o jogo, criar mundo pelos menus (lendo a tela), comandos no chat e missões.

Missão "pega diamante num mundo novo":
  1. estuda os arquivos do Minecraft;  2. abre o launcher e clica em Jogar (lendo a tela);
  3. cria um mundo novo com comandos liberados;  4. espera a pasta do mundo surgir;
  5. salva (pausando o jogo: Esc) e lê o mundo região por região até achar diamante perto do jogador;
  6. dá uma picareta de ferro, abre espaço, teleporta em cima do minério e minera;
  7. salva de novo e CONFERE no arquivo do mundo se o diamante entrou no inventário.
Cada passo tem conferência e plano B (outro texto na tela, procurar mais longe, tentar de novo).
"""

from __future__ import annotations

import os
import shutil
import time
from typing import Any

from tony import clipboard, game_input, games, mc_log, mc_world, screen
from tony.errors import TonyError
from tony.game_profiles import profile_by_window
from tony.log import get_logger

LOG = get_logger("minecraft")
# Tempos máximos de espera de cada etapa (abrir launcher, carregar o jogo, gerar o mundo...).
LAUNCHER_WAIT_SECONDS = 90
GAME_WAIT_SECONDS = 600  # a 1ª vez o launcher baixa o jogo
MENU_WAIT_SECONDS = 30
WORLD_WAIT_SECONDS = 180
SAVE_TIMEOUT_SECONDS = 15  # no máximo isto esperando o jogo regravar o mundo depois de pausar
SAVE_POLL_SECONDS = 0.5
BACKUP_MARK = " - backup do Tony "  # pasta da cópia: "<mundo> - backup do Tony 2026-12-14 17-05-00"
PICKAXE = "minecraft:iron_pickaxe"
CHUNK_SETTLE_SECONDS = 8
MINE_SECONDS = 3.0
SEARCH_HOPS = 3
HOP_BLOCKS = 250

# Textos dos botões em português E inglês: o jogo pode estar em qualquer um dos dois idiomas.
PLAY = ("Jogar", "Play")
SINGLEPLAYER = ("Um jogador", "Singleplayer")
CREATE_WORLD = ("Criar novo mundo", "Create New World")
ALLOW_COMMANDS = ("Permitir comandos", "Allow Commands", "Allow Cheats", "Trapaças")
LOADING = ("Carregando", "Loading", "Gerando", "Generating", "Preparando", "Preparing")
LOGIN_WORDS = ("Entrar", "Sign in", "Log in", "Iniciar sess", "Criar conta", "Create account")
LAUNCHER_ERROR_WORDS = ("Whoops", "unexpected issue", "erro inesperado", "Device not authorized", "bug report")
TRY_AGAIN = ("Try again", "Tentar novamente", "Tente novamente")
PLAY_POLL_SECONDS = 180  # depois de clicar em Jogar, no máximo isto esperando a janela do jogo


# ---------------------------------------------------------------- janela e chat
# A janela do jogo (não a do launcher) já está aberta?
def game_window_open() -> bool:
    import shutil
    import subprocess

    if not shutil.which("kdotool"):
        title = game_input.active_window_title()
        return bool(title and profile_by_window(title))
    out = subprocess.run(["kdotool", "search", "--name", "Minecraft"], capture_output=True, text=True, timeout=5, check=False)
    for window_id in out.stdout.split():
        name = subprocess.run(["kdotool", "getwindowname", window_id], capture_output=True, text=True, timeout=5, check=False)
        if profile_by_window(name.stdout.strip()):
            return True
    return False


def _launcher_open() -> bool:
    import shutil
    import subprocess

    if not shutil.which("kdotool"):
        return False
    out = subprocess.run(["kdotool", "search", "--name", "Minecraft Launcher"], capture_output=True, text=True, timeout=5, check=False)
    return bool(out.stdout.strip())


# Abre o chat (tecla T), COLA o comando e aperta Enter. Colar evita erros de layout (ABNT2 x US).
def chat(command: str) -> dict[str, Any]:
    """Manda uma mensagem/comando no chat colando o texto (funciona em teclado ABNT2).

    "replies" = o que o jogo respondeu no chat logo depois (lido do logs/latest.log), ex.:
    ["Game rule advance_time is now set to false"] ou ["Unknown or incomplete command..."].
    """
    games._active_profile("minecraft")  # recusa se o jogo não estiver na frente
    log = mc_log.log_path()
    start = mc_log.log_end(log)
    previous = clipboard.get()
    clipboard.set_text(command)
    try:
        game_input.tap(["t"])
        time.sleep(0.4)
        game_input.hold(["ctrl", "v"], 0)
        time.sleep(0.2)
        game_input.tap(["enter"])
    finally:
        if previous is not None:
            clipboard.set_text(previous)
    time.sleep(0.5)
    if log is None:
        return {"chat": command}
    return {"chat": command, "replies": mc_log.chat_since(log, start)}


def chat_many(commands: list[str]) -> dict[str, Any]:
    """Vários comandos em sequência; junta o que foi digitado e todas as respostas do jogo."""
    results = [chat(command) for command in commands]
    return {"chat": [r["chat"] for r in results], "replies": [text for r in results for text in r.get("replies", [])]}


# Quando o mesmo texto aparece 2 vezes (título e botão), o botão costuma ser o mais de baixo.
def _bottom_most(options: tuple[str, ...]) -> dict[str, Any] | None:
    """O botão costuma ser o mais de baixo (o título da tela tem o mesmo texto)."""
    lines = screen.scan(keep=False, window=True)["lines"]
    found = [line for line in lines for option in options if screen.find(option, [line])]
    return max(found, key=lambda line: line["y"]) if found else None


# ---------------------------------------------------------------- abrir o jogo
# Abre o launcher, clica em Jogar e espera a janela do jogo; detecta telas de erro do launcher.
def open_game() -> list[str]:
    """Abre o launcher, clica em Jogar e espera a janela do jogo. Devolve o diário dos passos."""
    log = []
    if game_window_open():
        return ["O Minecraft já está aberto."]
    if _launcher_open():
        log.append("O launcher já estava aberto.")
    else:
        log.append(str(games.game_launch("minecraft").get("launched")))
    button = screen.wait_text(PLAY, LAUNCHER_WAIT_SECONDS, window=True)
    if button is None:
        lines = screen.scan(keep=False, window=True)["lines"]
        error_line = next((screen.find(word, lines) for word in LAUNCHER_ERROR_WORDS
                           if screen.find(word, lines)), None)
        if error_line:  # tela "Whoops!/Try again": clica em tentar de novo e procura Jogar mais uma vez
            retry = next((screen.find(word, lines) for word in TRY_AGAIN if screen.find(word, lines)), None)
            if retry:
                screen.click_at(retry["x"], retry["y"])
                log.append("O launcher estava com erro; cliquei em 'Try again'.")
                button = screen.wait_text(PLAY, LAUNCHER_WAIT_SECONDS, window=True)
        if button is None and any(screen.find(word, lines) for word in LOGIN_WORDS):
            raise TonyError("O Minecraft está na tela de login.",
                            "Entre na sua conta no launcher e repita o pedido. O Tony não faz login por você.")
        if button is None:
            raise TonyError("O launcher do Minecraft está com erro (tela 'Whoops'/'Device not authorized') ou sem o "
                            "botão Jogar.", "Abra o launcher, resolva o erro e deixe o jogo pronto para jogar; "
                            'depois repita. Veja a tela: tony "analisa a tela".')
    screen.click_at(button["x"], button["y"])
    log.append("Cliquei em Jogar no launcher.")
    deadline = time.monotonic() + GAME_WAIT_SECONDS
    last_check = time.monotonic() + PLAY_POLL_SECONDS
    while time.monotonic() < deadline and not game_window_open():
        if time.monotonic() > last_check:  # passou do tempo normal e ainda não abriu: pode estar baixando
            log.append("Ainda não abriu (pode estar baixando o jogo); seguindo a esperar.")
            last_check = deadline
        time.sleep(3)
    if not game_window_open():
        raise TonyError("O jogo não abriu a tempo.", "O launcher pode estar baixando o jogo; espere e repita.")
    from tony.desktop import focus_window

    focus_window("Minecraft")
    log.append("Janela do jogo aberta.")
    return log


# ---------------------------------------------------------------- mundo novo pelos menus
def _toggle_commands(log: list[str]) -> None:
    lines = screen.scan(keep=False, window=True)["lines"]
    for option in ALLOW_COMMANDS:
        line = screen.find(option, lines)
        if not line:
            continue
        if any(word in line["text"].lower() for word in ("sim", "on", "ativ")):
            log.append("Comandos já liberados.")
            return
        screen.click_at(line["x"], line["y"])
        time.sleep(0.5)
        log.append(f"Liguei '{line['text']}'.")
        return
    log.append("Não achei a opção de comandos na tela (talvez em outra aba): sigo sem ela.")


# Navega pelos menus lendo a tela (OCR) e confirma pela pasta nova do mundo no disco (prova real).
def create_world() -> dict[str, Any]:
    """Tela inicial -> Um jogador -> Criar novo mundo (com comandos) -> espera a pasta do mundo surgir."""
    log: list[str] = []
    known = {w.name for w in mc_world.worlds()}
    if screen.wait_text(SINGLEPLAYER, MENU_WAIT_SECONDS, window=True) is None:
        game_input.tap(["escape"])  # plano B: pode estar num submenu
        if screen.wait_text(SINGLEPLAYER, MENU_WAIT_SECONDS, window=True) is None:
            raise TonyError("Não achei o menu principal do Minecraft.", "Deixe o jogo na tela inicial e repita.")
    log.append(screen.click_text(*SINGLEPLAYER[:1], alternatives=SINGLEPLAYER[1:], window=True)["text"])
    if screen.wait_text(CREATE_WORLD, MENU_WAIT_SECONDS, window=True) is None:
        raise TonyError("Não apareceu 'Criar novo mundo'.", "Veja a tela com: tony \"analisa a tela\"")
    time.sleep(1)
    lines = screen.scan(keep=False, window=True)["lines"]
    if not any(screen.find(option, lines) for option in ALLOW_COMMANDS):
        button = _bottom_most(CREATE_WORLD)  # lista de mundos: abre a tela de criação
        if button:
            screen.click_at(button["x"], button["y"])
            time.sleep(1.5)
    _toggle_commands(log)
    button = _bottom_most(CREATE_WORLD)
    if button is None:
        raise TonyError("Não achei o botão de criar o mundo.", "Veja a tela com: tony \"analisa a tela\"")
    screen.click_at(button["x"], button["y"])
    log.append("Cliquei em Criar novo mundo.")
    world = mc_world.wait_new_world(known, WORLD_WAIT_SECONDS)
    if world is None:
        raise TonyError("A pasta do mundo novo não apareceu.", "O jogo pode ter mostrado um aviso: analise a tela.")
    log.append(f"Mundo novo: {world.name}")
    _wait_loaded(world)
    log.append("Mundo carregado.")
    return {"world": world.name, "path": str(world), "steps": log}


def _wait_loaded(world) -> None:
    deadline = time.monotonic() + WORLD_WAIT_SECONDS
    while time.monotonic() < deadline:
        regions = list(mc_world.region_dir(world).glob("*.mca"))  # vale p/ formato antigo e 26.x
        loading = screen.wait_text(LOADING, 1, window=True)
        if regions and loading is None:
            time.sleep(2)
            return
        time.sleep(2)


# ---------------------------------------------------------------- consultas e ações
def save_and_position(world) -> dict[str, Any]:
    """Salva o mundo e só lê a posição/inventário DEPOIS que o arquivo foi regravado.

    No modo um jogador o comando /save-all NÃO existe (é só de servidor dedicado: o jogo
    responde "Unknown or incomplete command"). O que salva na hora é PAUSAR: o Tony abre o
    menu de pausa (Esc), espera o arquivo do jogador ser regravado e fecha o menu (Esc).
    Sem isso o Tony lia o inventário antigo ("0 diamantes") e continuava minerando à toa.
    """
    save_world(world)
    return mc_world.player_position(world)


def save_world(world) -> bool:
    """Pausa (Esc) para o jogo gravar o mundo, espera os arquivos mudarem e despausa. True = regravou.

    False = o jogo não regravou ESTE mundo em SAVE_TIMEOUT_SECONDS (outro mundo aberto ou demora).
    """
    games._active_profile("minecraft")  # recusa se o jogo não estiver na frente
    before = mc_world.save_stamp(world)
    game_input.tap(["escape"])  # pausa -> o jogo grava o mundo
    deadline = time.monotonic() + SAVE_TIMEOUT_SECONDS
    while mc_world.save_stamp(world) <= before and time.monotonic() < deadline:
        time.sleep(SAVE_POLL_SECONDS)
    saved = mc_world.save_stamp(world) > before
    if not saved:
        LOG.warning("o mundo não foi regravado em %ss; usando o último salvamento", SAVE_TIMEOUT_SECONDS)
    time.sleep(SAVE_POLL_SECONDS)  # margem para terminar de gravar os outros arquivos
    game_input.tap(["escape"])  # despausa
    time.sleep(SAVE_POLL_SECONDS)
    return saved


def backup_world(world) -> dict[str, Any]:
    """Cópia do mundo inteiro ao lado dele ("<mundo> - backup do Tony <data hora>"), salvando antes se o jogo estiver aberto."""
    saved = save_world(world) if game_window_open() else None
    name = f"{world.name}{BACKUP_MARK}{time.strftime('%Y-%m-%d %H-%M-%S')}"
    target, copies = world.parent / name, 1
    while target.exists():  # dois backups no mesmo segundo: "... (2)"
        copies += 1
        target = world.parent / f"{name} ({copies})"
    shutil.copytree(world, target, ignore=shutil.ignore_patterns("session.lock"))
    level = target / "level.dat"
    if level.exists():  # 1 s mais velho que o original: o "mundo mais recente" continua sendo o original
        stamp = (world / "level.dat").stat().st_mtime - 1
        os.utime(level, (stamp, stamp))
    size = sum(f.stat().st_size for f in target.rglob("*") if f.is_file())
    result = {"world": world.name, "backup": str(target), "mb": round(size / 1e6, 1), "saved_first": saved}
    if saved is False:
        result["note"] = "o jogo não regravou este mundo (ele está aberto?); a cópia é do último salvamento"
    return result


# Lê os arquivos do mundo para achar onde estão os minérios (não precisa enxergar a tela).
def find_ore(ore: str, world=None) -> dict[str, Any]:
    world = world or mc_world.newest_world()
    position = mc_world.player_position(world)
    found = mc_world.find_ores(world, ore, position)
    return {"world": world.name, "player": position, "ore": mc_world.ore_key(ore), "found": found,
            "note": "Posição do último salvamento do jogo." if found else
                    "Nada nos chunks já gerados perto do jogador; ande para longe e procure de novo."}


# Tecla (1 a 9) da picareta na barra. Só dá uma picareta nova se não houver nenhuma na barra.
def _pickaxe_key(world) -> str:
    slot = mc_world.hotbar_slot(world, "_pickaxe")
    if slot is None:
        chat(f"/give @s {PICKAXE}")
        save_and_position(world)  # para ver em qual espaço ela caiu
        slot = mc_world.hotbar_slot(world, "_pickaxe")
    if slot is None:
        raise TonyError("Não consegui pôr uma picareta na barra.", "A barra (1 a 9) está cheia? Libere um espaço.")
    return str(slot + 1)


def _mine_at(target: dict[str, Any], world) -> None:
    x, y, z = target["x"], target["y"], target["z"]
    key = _pickaxe_key(world)
    chat(f"/fill {x - 1} {y + 1} {z - 1} {x + 1} {y + 2} {z + 1} minecraft:air")
    chat(f"/tp @s {x + 0.5} {y + 1} {z + 0.5} 0 90")  # em cima do minério, olhando para baixo
    time.sleep(1)
    game_input.tap([key])  # segura a picareta (o espaço onde ela está na barra)
    game_input.hold(["mouse_left"], MINE_SECONDS)
    time.sleep(1.5)  # o item cai e é coletado


# Missão completa: abrir, criar mundo, achar minério, ir até lá (comandos), minerar e conferir o inventário.
# Precisa de um mundo com comandos liberados.
def mission(ore: str = "diamante", new_world: bool = True, count: int = 1) -> dict[str, Any]:
    """Missão completa com diário de passos. Minera até juntar `count` do minério.

    Para no primeiro erro sem saída e diz onde parou.
    """
    from tony import app_study

    count = max(1, int(count))
    key = mc_world.ore_key(ore)
    diary: list[str] = []
    study = app_study.study("minecraft")
    diary.append(f"Estudei o Minecraft: {study.get('files_seen', 0)} arquivos, {study.get('controls_found', 0)} controles.")
    diary += open_game()
    world = mc_world.newest_world() if not new_world else None
    if new_world:
        created = create_world()
        diary += created["steps"]
        world = mc_world.newest_world()
    position = save_and_position(world)
    diary.append(f"Estou em {position['x']}, {position['y']}, {position['z']}.")
    item = mc_world.ORE_ITEMS[key]
    before = mc_world.inventory_count(world, item)
    got = 0
    diary.append(f"Meta: {count} {key}.")
    for hop in range(SEARCH_HOPS + 1):
        found = mc_world.find_ores(world, key, position)  # já exclui o que virou ar depois de minerar
        if not found and hop == SEARCH_HOPS:
            break
        for target in found:
            if got >= count:
                break
            _mine_at(target, world)
            position = save_and_position(world)
            got = mc_world.inventory_count(world, item) - before
            diary.append(f"Minerei em {target['x']},{target['y']},{target['z']}: {got}/{count} {key}.")
        if got >= count:
            diary.append(f"Conferido no arquivo do mundo: {got} {key} no inventário.")
            return {"ok": True, "world": world.name, "got": got, "target_count": count, "diary": diary}
        if hop < SEARCH_HOPS:  # plano B: procurar mais longe
            diary.append(f"Só {got}/{count} por aqui: indo {HOP_BLOCKS} blocos adiante.")
            chat(f"/spreadplayers ~{HOP_BLOCKS} ~ 0 1 false @s")
            time.sleep(CHUNK_SETTLE_SECONDS)
            position = save_and_position(world)
    if got > 0:  # juntou algum, mas não a meta toda
        return {"ok": True, "partial": True, "world": world.name, "got": got, "target_count": count, "diary": diary}
    raise TonyError(f"Não consegui coletar {key}.", " | ".join(diary[-4:]))
