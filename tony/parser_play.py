"""Frases de tela, estudo de programas e Minecraft (complementa tony/parser.py e tony/games.py).

  analisa a tela · clica em "Um jogador" na tela · espera aparecer "Criar novo mundo"
  analisa o minecraft · estuda o gimp · aprende a usar o kdenlive
  entra no minecraft · cria um novo mundo no minecraft · onde estou no minecraft
  onde tem diamante no minecraft · pega diamante no minecraft (num mundo novo)
  vai até 100 64 -20 no minecraft · usa o comando "/time set day" no minecraft
  escaneia o mundo O_O no minecraft · faz backup do mundo no minecraft
  constrói o plano "/caminho/muralha.json" no minecraft · desfaz a última obra no minecraft
"""

from __future__ import annotations

import re
from typing import Any

from tony.actions import Action, clean_arg
from tony.textutil import first_quoted

MAX_SCREEN_WAIT_SECONDS = 300
DEFAULT_SCREEN_WAIT_SECONDS = 60
# Comandos do "sempre de dia": põe meio-dia e congela o tempo.
ALWAYS_DAY_COMMANDS = ("/time set noon", "/gamerule advance_time false")
_ON_SCREEN = re.compile(r"\s+(?:na\s+tela|no\s+jogo|no\s+programa|na\s+janela)\s*$")
_MINECRAFT = re.compile(r"\s+(?:no|do|dentro\s+do)\s+minecraft\s*$")
_ORE_WORDS = r"(diamantes?|ferro|ouro|carvao|esmeraldas?|redstone|lapis|cobre|netherita)"


# Handler principal deste arquivo: tenta cada handler menor e devolve a primeira ação reconhecida.
def play(step: str, folded: str) -> Action | None:
    for handler in (_keyboard_block, _mine_vision, _vision, _screen, _study, _minecraft):
        action = handler(step, folded)
        if action is not None:
            return action
    return None


# "libera o teclado" / "bloqueia o teclado" (Kaspersky).
def _keyboard_block(step: str, folded: str) -> Action | None:
    if re.match(r"^(?:libera|libere|liberar|desbloqueia|desbloqueie|destrava|destrave)\s+(?:o\s+)?teclado\b", folded) or \
            re.match(r"^(?:passa|passar|burla|contorna)\s+(?:pel[oa]\s+)?kaspersky\b", folded) or \
            re.search(r"\bteclado\s+(?:do\s+tony\s+)?(?:nao|não)\s+funciona\b", folded) or \
            re.search(r"kaspersky\s+(?:esta\s+)?bloqueando", folded):
        return Action("allow_keyboard")
    if re.match(r"^(?:bloqueia|bloqueie|bloquear|religa|religue|trava|trave)\s+(?:o\s+)?teclado\b", folded):
        return Action("block_keyboard")
    return None


_VISION_CUE = re.compile(r"\b(?:que\s+(?:voce\s+)?(?:ve|enxerga|esta\s+vendo)|na\s+tela|com\s+a\s+visao|"
                         r"usando\s+a\s+visao|pela\s+visao)\b")


# "minera a madeira que você vê" -> minerar usando a visão (mc_harvest).
def _mine_vision(step: str, folded: str) -> Action | None:
    # "minera a madeira que você vê" / "mina o diamante na tela" / "quebra a árvore com a visão"
    m = re.match(r"^(?:minera|mine|minerar|mina|cava|cave|cavar|quebra|quebre|quebrar|coleta|colete|pega|pegue)\s+"
                 r"(?:o\s+|a\s+|os\s+|as\s+|um\s+|uma\s+)?(.+)$", folded)
    if not m or not _VISION_CUE.search(folded):
        return None
    body = _VISION_CUE.sub("", folded[m.start(1):])              # tira "que você vê"/"na tela"
    body = re.sub(r"\b\d+\s*(?:vezes|blocos?|rodadas?)\b", "", body)  # tira "3 vezes"
    thing = re.sub(r"\s+(?:o|a|os|as)\s*$", "", body).strip()
    if not thing:
        return None
    rounds = re.search(r"(\d+)\s*(?:vezes|blocos?|rodadas?)", folded)
    params: dict[str, Any] = {"thing": thing}
    if rounds:
        params["rounds"] = min(int(rounds.group(1)), 40)
    return Action("mc_harvest", params)


# "o que você vê na tela" / "acha X na tela" -> reconhecimento de imagens.
def _vision(step: str, folded: str) -> Action | None:
    # "o que você vê na tela" -> descreve tudo que o Tony reconhece por imagem
    if re.search(r"\bo\s+que\s+(?:voce\s+)?(?:ve|enxerga|esta\s+vendo)\b", folded):
        return Action("vision_describe")
    # "acha/procura/enxerga/vê <coisa> na tela" (por imagem, não por texto)
    m = re.match(r"^(?:acha|ache|achar|procura|procure|procurar|enxerga|enxergue|ve|veja|"
                 r"localiza|localize|encontra|encontre)\s+(?:o\s+|a\s+|os\s+|as\s+|um\s+|uma\s+)?(.+)$", folded)
    if m and re.search(r"\bna\s+tela\b", folded):
        thing = clean_arg(re.sub(r"\s+na\s+tela\b.*$", "", step[m.start(1):]))
        if thing:
            return Action("vision_see", {"thing": thing})
    return None


# Frases de tela do PC: "analisa a tela", "clica em X na tela", "espera aparecer X".
def _screen(step: str, folded: str) -> Action | None:
    if re.match(r"^(?:analisa|analise|escaneia|escaneie|examina|examine|interpreta|interprete)\s+(?:a\s+)?tela\b|"
                r"^o\s+que\s+(?:tem|aparece|esta)\s+na\s+tela\b", folded):
        return Action("screen_scan")
    click = re.match(r"^(?:clica|clique|clicar)\s+(?:em|no|na)\s+(?:botao\s+)?(.+)$", folded)
    if click and _ON_SCREEN.search(folded):
        text = first_quoted(step) or clean_arg(step[click.start(1):len(step) - len(_ON_SCREEN.search(folded).group(0))])
        return Action("screen_click", {"text": text}) if text else None
    wait = re.match(r"^(?:espera|espere|aguarda|aguarde)\s+(?:ate\s+)?(?:aparecer|surgir|mostrar)\s+(.+)$", folded)
    if wait:
        text = first_quoted(step) or clean_arg(re.sub(r"\s+(?:por\s+)?\d+\s*(?:s|seg|segundos?)\s*$", "",
                                                      step[wait.start(1):]))
        seconds = re.search(r"(\d+)\s*(?:s|seg|segundos?)\b", folded)
        timeout = min(int(seconds.group(1)), MAX_SCREEN_WAIT_SECONDS) if seconds else DEFAULT_SCREEN_WAIT_SECONDS
        return Action("screen_wait", {"text": text, "seconds": timeout}) if text else None
    return None


# "estuda o gimp" -> aprender os atalhos de um programa.
def _study(step: str, folded: str) -> Action | None:
    match = re.match(r"^(?:analisa|analise|estuda|estude|examina|examine|aprende\s+a\s+usar|aprenda\s+a\s+usar|"
                     r"le\s+os\s+arquivos\s+d[oa]|analisa\s+os\s+arquivos\s+d[oa])\s+(?:o\s+|a\s+)?"
                     r"(?:programa\s+|jogo\s+|aplicativo\s+|app\s+)?(.+)$", folded)
    if not match or re.match(r"^(?:tela|rede|internet|wifi|mundo)\b", match.group(1)):
        return None
    name = clean_arg(step[match.start(1):])
    return Action("app_study", {"name": name}) if name else None


# Nome do mundo no fim da frase ("... o mundo O_O"): do texto original, para manter maiúsculas.
def _world_param(step: str, match: re.Match[str]) -> dict[str, Any]:
    if not match.group(1):
        return {}
    name = first_quoted(step) or clean_arg(step[match.start(1):match.end(1)])
    return {"world": name} if name else {}


# Mundo inteiro: varredura, backup, obra a partir de um plano e desfazer uma obra.
def _world_tools(step: str, body: str) -> Action | None:
    scan = re.match(r"^(?:escaneia|escaneie|escanear|varre|varra|varrer|mapeia|mapeie|mapear|analisa|analise|analisar)\s+"
                    r"(?:o\s+|todo\s+o\s+)?mundo(?:\s+(?:inteiro|todo|completo))?(?:\s+(.+?))?$", body)
    if scan:
        return Action("mc_scan", _world_param(step, scan))
    backup = re.match(r"^(?:faz|faca|fazer|cria|crie|criar)\s+(?:um\s+)?(?:backup|copia\s+de\s+seguranca)\s+"
                      r"(?:do\s+|de\s+)?(?:o\s+)?mundo(?:\s+(.+?))?$", body)
    if backup:
        return Action("mc_backup", _world_param(step, backup))
    build = re.match(r"^(?:constroi|construa|construir|monta|monte|montar)\s+(?:no\s+minecraft\s+)?(?:o\s+|a\s+)?"
                     r"(?:plano|obra|projeto|arquivo)\s+(.+?)(?:\s+substituindo.*)?$", body)
    if build:
        plan = first_quoted(step) or clean_arg(step[build.start(1):build.end(1)])
        return Action("mc_build", {"plan": plan, "replace": "substituindo" in body}) if plan else None
    undo = re.match(r"^(?:desfaz|desfaca|desfazer)\s+(?:a\s+)?(?:ultima\s+)?(?:obra|construcao)(?:\s+(.+?))?$", body)
    if undo:
        name = clean_arg(step[undo.start(1):undo.end(1)]) if undo.group(1) else ""
        return Action("mc_build_undo", {"name": name} if name else {})
    return None


# Frases do Minecraft: missão de minérios, mundo novo, posição do jogador, comandos de chat.
def _minecraft(step: str, folded: str) -> Action | None:
    suffix = _MINECRAFT.search(folded)
    body = folded[: suffix.start()] if suffix else folded
    if re.match(r"^(?:entra|entre|entrar|abre|abra|abrir|inicia|inicie)\s+(?:no\s+|o\s+)?minecraft\s*$", folded):
        return Action("game_launch", {"name": "minecraft"})
    ore = re.search(rf"\b(?:pega|pegue|pegar|minera|minere|minerar|consegue|conseguir|coleta|colete|coletar|"
                    rf"busca|buscar|achar|ache)\s+(?:(?:um|uns|uma|o|a|os|as|de|\d+)\s+)*{_ORE_WORDS}\b", body)
    mentions_mc = bool(suffix) or "minecraft" in folded
    if ore and (mentions_mc or re.search(r"\bmundo\b", folded)):
        new_world = bool(re.search(r"\b(?:novo\s+mundo|mundo\s+novo)\b", folded))
        amount = re.search(rf"(\d+)\s+(?:\w+\s+)?{_ORE_WORDS}", body)  # "10 diamantes", "uns 10 diamantes"
        params = {"ore": ore.group(1), "new_world": new_world}
        if amount:
            params["count"] = int(amount.group(1))
        return Action("mc_mission", params)
    if not mentions_mc:
        return None
    world_tool = _world_tools(step, body)
    if world_tool:
        return world_tool
    where_ore =re.match(rf"^(?:onde\s+(?:tem|ha|esta|estao|fica)|procura|procure|localiza|localize)\s+"
                         rf"(?:o\s+|os\s+|um\s+)?{_ORE_WORDS}", body)
    if where_ore:
        return Action("mc_find", {"ore": where_ore.group(1)})
    if re.match(r"^(?:onde\s+(?:eu\s+)?estou|qual\s+(?:e\s+)?(?:a\s+)?minha\s+posicao)", body):
        return Action("mc_where")
    if re.match(r"^(?:cria|crie|criar|faz|faca)\s+(?:um\s+)?(?:novo\s+mundo|mundo\s+novo)", body):
        return Action("mc_new_world")
    # "deixa sempre de dia no minecraft": meio-dia + para o relógio do jogo (regra advance_time,
    # o antigo doDaylightCycle). "volta o ciclo do dia" religa. Precisa de Allow Commands: ON.
    if re.match(r"^(?:deixa|deixe|fica|fique|coloca|coloque|poe|ponha)\s+(?:o\s+jogo\s+|o\s+mundo\s+)?"
                r"(?:sempre\s+)?de\s+dia\b", body):
        return Action("mc_command", {"commands": list(ALWAYS_DAY_COMMANDS)})
    if re.match(r"^(?:volta|volte|religa|religue|liga|ligue)\s+(?:o\s+)?ciclo\s+(?:do\s+|de\s+)?dia", body):
        return Action("mc_command", {"commands": ["/gamerule advance_time true"]})
    goto = re.match(r"^(?:vai|va|teleporta|teleporte|tp)\s+(?:ate|para|pra|pro)?\s*(-?\d+)\s+(-?\d+)\s+(-?\d+)\s*$", body)
    if goto:
        return Action("mc_command", {"command": f"/tp @s {goto.group(1)} {goto.group(2)} {goto.group(3)}"})
    command = re.match(r"^(?:usa|use|executa|execute|roda|rode|manda|mande|digita|digite)\s+(?:o\s+)?(?:comando\s+)?(.+)$",
                       body)
    if command:
        text = first_quoted(step) or clean_arg(step[command.start(1):len(body)])
        if text.startswith("/"):
            return Action("mc_command", {"command": text})
    return None
