"""Jogar: frases de jogo -> teclas/mouse no jogo que está na frente.

  joga minecraft · anda pra frente 3 segundos · corre pra frente · pula 2 vezes · agacha
  minera 4 segundos · ataca · coloca o bloco · come · olha pra direita · vira pra trás
  seleciona o slot 3 · abre o inventário · solta o item · pausa o jogo
  (qualquer uma pode terminar com "no minecraft" / "no terraria" / "no jogo")
  aprende os programas do pc · o que você aprendeu

Segurança: só aperta algo se a janela da frente for um jogo conhecido (ou o jogo pedido,
que o Tony traz para a frente antes). Nunca manda teclas de jogo para outro programa.

COMO ESTE ARQUIVO SE ORGANIZA (para aprender):
  1) PARSER (começa em "def games"): transforma a frase ("pula 2 vezes") num Action.
  2) JOGO SELECIONADO: guarda num arquivo qual jogo você escolheu controlar.
  3) EXECUÇÃO ("def game_act" etc.): pega o Action e aperta a tecla certa no jogo.
Repare no padrão: PRIMEIRO entender a frase (sem fazer nada), DEPOIS agir. Separar as duas
coisas deixa o código fácil de testar (dá para checar o parser sem abrir jogo nenhum).
"""

from __future__ import annotations

import os  # os.access(...) verifica permissões de arquivo (ex.: "este programa é executável?").
import re  # regex: reconhecer os padrões das frases ("anda pra frente", "pula 3 vezes"...).
import shutil  # shutil.which(programa) -> o programa existe no PC?
from typing import Any

from tony import game_input, knowledge  # game_input = apertar teclas; knowledge = o que o Tony aprendeu dos programas.
from tony.actions import Action  # o objeto "intenção" que todo parser devolve.
from tony.config import tony_home  # pasta ~/.tony onde o Tony guarda seus dados.
from tony.errors import TonyError  # erro amigável (mensagem + dica).
# Do módulo de perfis de jogo:
#   PROFILES: dicionário com todos os jogos conhecidos ("minecraft" -> perfil do Minecraft).
#   GameProfile: a "ficha" de um jogo (nome, como reconhecer a janela, mapa ação->tecla).
#   profile_by_window(titulo): descobre o jogo pelo título da janela ativa.
#   profile_for(chave): devolve o perfil pela chave, já com as teclas que você configurou no jogo.
from tony.game_profiles import PROFILES, GameProfile, profile_by_window, profile_for
from tony.textutil import fold  # "achata" texto (minúsculo, sem acento) para comparar.

# Durações padrão (em segundos) quando a frase não diz o tempo. Ex.: "minera" sem número = 2 s.
DEFAULT_MOVE_SECONDS = 1.0
DEFAULT_MINE_SECONDS = 2.0
DEFAULT_EAT_SECONDS = 2.0
# Quanto a câmera gira conforme o advérbio: "olha um pouco" = 0,4x; "olha muito" = 2x; normal = 1x.
LOOK_AMOUNTS = {"um pouco": 0.4, "pouco": 0.4, "muito": 2.0}
TURN_AROUND_FACTOR = 4  # "vira pra trás" = girar 4x o passo normal (dá meia-volta).

# Regex (já compilado por velocidade) que acha um sufixo tipo "no minecraft"/"do terraria" no FIM da frase.
# `re.compile` prepara o padrão uma vez só; `(minecraft|terraria|jogo)` é um GRUPO que captura qual jogo.
_GAME_SUFFIX = re.compile(r"\s+(?:no|na|do|da)\s+(minecraft|terraria|jogo)\s*$")
# Pedaço de regex reaproveitável com as seis direções. O grupo `( ... )` guarda qual direção casou.
_DIRECTIONS = r"(frente|tras|esquerda|direita|cima|baixo)"


# ---------------------------------------------------------------- parser
def _seconds(folded: str, default: float) -> float:
    """Lê um número de segundos da frase ("minera 4 segundos" -> 4.0). Sem número, devolve `default`."""
    # Procura: dígitos, talvez com vírgula/ponto decimal, seguidos de s/seg/segundos.
    match = re.search(r"(\d+(?:[.,]\d+)?)\s*(?:s|seg|segundos?)\b", folded)
    # `.group(1)` é o número que casou; troca vírgula por ponto (3,5 -> 3.5) e vira float. Sem match -> default.
    return float(match.group(1).replace(",", ".")) if match else default


def _times(folded: str) -> int:
    """Lê quantas vezes ("pula 3 vezes" -> 3). Sem número, devolve 1."""
    match = re.search(r"(\d+)\s*(?:vez|vezes)\b", folded)
    return int(match.group(1)) if match else 1


def _game_action(control: str, folded: str, **extra: Any) -> Action:
    """Atalho para criar um Action do tipo "game_act" (apertar um controle do jogo).

    `**extra` é "keyword arguments extras": tudo que for passado além do control (ex.: seconds=3,
    times=2, sprint=True) entra no dicionário `extra` e é copiado para os params do Action.
    """
    return Action("game_act", {"control": control, **extra})


def _movement(folded: str) -> Action | None:
    """Reconhece andar/correr/nadar numa direção, ou girar a câmera. Devolve o Action ou None."""
    # ANDAR: verbo de movimento + (preposição opcional) + direção. Ex.: "corre pra frente".
    move = re.match(r"^(anda|ande|andar|caminha|caminhe|corre|corra|correr|vai|va|move|mova|nada|nade)\s+"
                    rf"(?:pra|para|pro|a|ao|em)?\s*(?:a\s+|o\s+)?{_DIRECTIONS}\b", folded)
    if move:
        sprint = move.group(1).startswith("corr")  # se o verbo começa com "corr", é correndo (sprint).
        # group(2) é a direção (o segundo grupo da regex). Monta o Action com tempo e sprint.
        return _game_action(move.group(2), folded, seconds=_seconds(folded, DEFAULT_MOVE_SECONDS), sprint=sprint)
    # OLHAR/GIRAR: verbo de câmera + advérbio opcional (um pouco/muito) + direção.
    look = re.match(rf"^(?:olha|olhe|olhar|mira|mire|vira|vire|gira|gire)\s+(?:um\s+pouco\s+|pouco\s+|muito\s+|bem\s+)?"
                    rf"(?:pra|para|pro|a)?\s*(?:a\s+|o\s+)?{_DIRECTIONS}\b",
                    folded)
    if look:
        # Descobre o "quanto" olhando se "um pouco"/"muito" aparece na frase; se não, 1.0 (normal).
        # `next((v for ...), 1.0)` pega o primeiro que casar, ou 1.0 se nenhum casar.
        amount = next((v for k, v in LOOK_AMOUNTS.items() if k in folded), 1.0)
        return Action("game_look", {"direction": look.group(1), "amount": amount})
    return None  # não é movimento nem câmera.


# Tabela de comandos "simples": (padrão de regex, nome do controle, estilo de execução).
# O "estilo" diz como executar: "tap" = tocar, "hold" = segurar por tempo, "mine" = segurar
# (duração padrão de mineração), "eat" = segurar (duração de comer). Guardar tudo numa tabela
# evita repetir um if gigante — para um comando novo, basta acrescentar uma linha aqui.
_SIMPLE = (
    (r"^(?:pula|pule|pular|salta|salte)\b", "pular", "tap"),
    (r"^(?:agacha|agache|agachar|abaixa|abaixe)\b(?!\s+o\s+(?:volume|som))", "agachar", "hold"),  # (?!...) = NÃO seguido de "o volume/som".
    (r"^(?:minera|minere|minerar|quebra|quebre|quebrar|cava|cave|cavar|corta|corte)\b", "atacar", "mine"),
    (r"^(?:ataca|ataque|atacar|bate|bata|golpeia|golpeie)\b", "atacar", "tap"),
    (r"^(?:coloca|coloque|bota|bote|poe|ponha)\s+(?:o\s+|um\s+|a\s+)?(?:bloco|item|tocha)\b", "usar", "tap"),
    (r"^(?:usa|use|usar)\s+(?:o\s+|a\s+)?(?:item|bloco|arco|escudo|porta|bau)\b", "usar", "tap"),
    (r"^(?:come|coma|comer|bebe|beba|beber)\b", "usar", "eat"),
    (r"^(?:abre|abra|abrir|fecha|feche|fechar)\s+(?:o\s+)?inventario\b", "inventario", "tap"),
    (r"^(?:solta|solte|soltar|dropa|drope|joga\s+fora|jogue\s+fora)\s+(?:o\s+|a\s+)?(?:item|bloco|coisa)\b", "soltar", "tap"),
    (r"^(?:pausa|pause|pausar)\s+(?:o\s+)?jogo\b|^(?:abre|abra)\s+o\s+menu\s+do\s+jogo\b", "menu", "tap"),
    (r"^(?:usa|use|solta|solte)\s+o\s+gancho\b", "gancho", "tap"),  # gancho = ação do Terraria.
    (r"^(?:troca|troque|passa|passe)\s+(?:de\s+|a\s+|pra\s+outra\s+)?mao\b", "trocar_mao", "tap"),
    (r"^(?:pega|pegue|copia|copie)\s+(?:o\s+|esse\s+|este\s+)?bloco\b", "pegar_bloco", "tap"),
    (r"^(?:muda|mude|troca|troque|alterna|alterne|vira|vire)\s+(?:a\s+|de\s+)?(?:camera|perspectiva|visao)\b", "perspectiva", "tap"),
    (r"^(?:tela\s+cheia|poe\s+em\s+tela\s+cheia|sai\s+da\s+tela\s+cheia|modo\s+tela\s+cheia|fullscreen)\b", "tela_cheia", "tap"),
    (r"^(?:jogadores|players|lista\s+(?:de\s+|dos\s+)?jogadores|abre\s+(?:a\s+)?(?:lista\s+de\s+)?jogadores)\b", "jogadores", "hold"),
    (r"^(?:abre|abra|mostra|mostre)\s+(?:as\s+)?conquistas\b", "conquistas", "tap"),
    (r"^(?:abre|abra)\s+(?:o\s+)?chat\b", "chat", "tap"),
    (r"^(?:solta|solte|dropa|drope|joga\s+fora|jogue\s+fora)\s+(?:a\s+pilha|tudo|o\s+monte|a\s+stack|o\s+resto)\b", "soltar_tudo", "tap"),
)


def _select_or_list(folded: str) -> Action | None:
    """Listar os jogos ou escolher qual o Tony controla (antes de tirar o sufixo 'do terraria')."""
    # "jogos" / "lista de jogos" -> mostrar a lista.
    if re.match(r"^(?:jogos|games|lista\s+(?:de\s+|os\s+)?jogos|quais?\s+(?:os\s+)?jogos|que\s+jogos)\b", folded):
        return Action("game_list")
    # "controla o minecraft" / "usa o perfil do terraria" -> escolher o jogo. O grupo (minecraft|...) captura qual.
    select = re.match(
        r"^(?:controla|controle|controlar|usa\s+o\s+perfil\s+(?:do|de)|joga\s+no\s+modo|modo\s+de\s+jogo|"
        r"seleciona\s+o\s+jogo|escolhe\s+o\s+jogo)\s+(?:o\s+|a\s+|do\s+|de\s+)?(minecraft|terraria|generico|wasd)\b",
        folded)
    if select:
        # "wasd" é apelido de "generico". Normaliza antes de montar o Action.
        return Action("game_select", {"game": "generico" if select.group(1) in ("generico", "wasd") else select.group(1)})
    return None


def games(step: str, folded: str) -> Action | None:
    """PONTO DE ENTRADA do parser de jogos. Recebe a frase (original `step` e achatada `folded`)
    e devolve o Action, ou None se a frase não for de jogo (aí outro parser tenta).
    """
    # 1) Listar/selecionar jogo é verificado ANTES de cortar o sufixo (senão "do terraria" seria cortado).
    special = _select_or_list(folded)
    if special is not None:
        return special
    # 2) Vê se a frase termina com "no minecraft"/"do terraria" e separa esse sufixo do corpo.
    suffix = _GAME_SUFFIX.search(folded)
    # `game` = o jogo pedido no sufixo (ou None). "no jogo" (genérico) não conta como jogo específico.
    game = suffix.group(1) if suffix and suffix.group(1) != "jogo" else None
    # `body` = a frase SEM o sufixo. `folded[:suffix.start()]` é "fatiar": pega do início até onde o sufixo começa.
    body = folded[: suffix.start()] if suffix else folded
    # 3) Entende o corpo da frase ("pula 2 vezes").
    action = _parse_body(step, body)
    if action is None:
        return None
    # 4) Se a ação é de jogo e veio um jogo no sufixo, anexa esse jogo aos params (para trazê-lo à frente).
    if action.kind in ("game_act", "game_look") and game:
        return Action(action.kind, {**action.params, "game": game})
    return action


def _parse_body(step: str, folded: str) -> Action | None:
    """Entende o CORPO da frase de jogo (já sem o sufixo "no minecraft"). Tenta os padrões em ordem."""
    # "aprende os programas do pc" -> ação de estudar os programas instalados.
    if re.match(r"^(?:aprende|aprenda|aprender|estuda|estude|le|leia)\s+(?:os\s+|todos\s+os\s+)?(?:programas|aplicativos|apps|jogos)\b",
                folded):
        return Action("learn")
    # "o que você aprendeu" -> resumo do que o Tony descobriu.
    if re.match(r"^(?:o\s+que|oque)\s+(?:voce|vc|o\s+tony)\s+(?:aprendeu|sabe\s+dos\s+programas)", folded):
        return Action("knowledge_summary")
    # "joga minecraft" / "play <jogo>" -> abrir o jogo. `(.+)$` captura o nome até o fim.
    launch = re.match(r"^(?:joga|jogue|jogar|play)\s+(?:o\s+|a\s+|um\s+pouco\s+de\s+)?(.+)$", folded)
    if launch and not re.match(r"^fora\b", launch.group(1)):  # "joga fora" não é abrir jogo (é descartar).
        # Recorta o nome da frase ORIGINAL (step), para preservar maiúsculas/acentos do nome do jogo.
        return Action("game_launch", {"name": step[len(step) - len(launch.group(1)):].strip(" .!?")})
    # "seleciona o slot 3" -> escolher um espaço da barra de itens (1 a 10). O grupo (\d{1,2}) captura o número.
    slot = re.match(r"^(?:(?:seleciona|selecione|pega|pegue|escolhe|escolha|troca|troque|muda|mude)\s+(?:pro\s+|para\s+o\s+|o\s+|a\s+)?)?"
                    r"(?:slot|espaco|item)\s+(\d{1,2})\b(?:\s+da\s+barra)?", folded)
    if slot and 1 <= int(slot.group(1)) <= 10:  # só aceita de 1 a 10 (a barra do Minecraft tem 9, +1).
        return _game_action(f"slot{int(slot.group(1))}", folded)
    # Movimento/câmera (função separada acima).
    movement = _movement(folded)
    if movement:
        return movement
    # Por fim, percorre a tabela _SIMPLE. O primeiro padrão que casar define o controle e o estilo.
    for pattern, control, style in _SIMPLE:  # "desempacota" cada tupla da tabela em três variáveis.
        if re.match(pattern, folded):
            if style == "hold":
                return _game_action(control, folded, seconds=_seconds(folded, DEFAULT_MOVE_SECONDS))
            if style == "mine":
                return _game_action(control, folded, seconds=_seconds(folded, DEFAULT_MINE_SECONDS))
            if style == "eat":
                return _game_action(control, folded, seconds=_seconds(folded, DEFAULT_EAT_SECONDS))
            return _game_action(control, folded, times=_times(folded))  # estilo "tap": usa o número de vezes.
    return None  # nenhuma frase de jogo reconhecida.


# ---------------------------------------------------------------- jogo selecionado (persistido)
# "Persistido" = guardado em disco, para lembrar a escolha mesmo depois de fechar o Tony.
def _selected_path():
    """Caminho do arquivinho que guarda o jogo escolhido: ~/.tony/jogo_atual.txt."""
    return tony_home() / "jogo_atual.txt"  # o `/` entre Paths monta o caminho (pathlib).


def selected_game() -> str | None:
    """Jogo que o usuário escolheu com 'controla o X' (None se nenhum ou inválido)."""
    try:
        key = _selected_path().read_text(encoding="utf-8").strip()  # lê o arquivo; .strip() tira quebra de linha.
    except OSError:
        return None  # arquivo não existe ainda -> nenhum jogo escolhido.
    return key if key in PROFILES else None  # só vale se for um jogo que o Tony conhece.


def set_selected_game(key: str) -> None:
    """Grava o jogo escolhido no arquivo (cria a pasta ~/.tony se faltar). `-> None` = não devolve nada."""
    home = tony_home()
    home.mkdir(parents=True, exist_ok=True)  # cria a pasta; parents=True cria as de cima, exist_ok evita erro se já existe.
    _selected_path().write_text(key, encoding="utf-8")


def game_list() -> dict[str, Any]:
    """Lista os jogos que o Tony controla, marcando o que está na frente e o selecionado."""
    title = game_input.active_window_title()  # título da janela ativa agora.
    front = profile_by_window(title) if title else None  # esse título é de algum jogo conhecido?
    chosen = selected_game()  # qual jogo foi escolhido/guardado.
    # Monta uma lista de dicionários, um por jogo. É uma list comprehension sobre PROFILES.values().
    jogos = [{"chave": prof.key, "nome": prof.name, "acoes": len(prof.controls),
              "na_frente": bool(front and front.key == prof.key), "selecionado": prof.key == chosen}
             for prof in PROFILES.values()]
    return {"jogos": jogos, "selecionado": chosen, "na_frente": front.name if front else None,
            "dica": 'Escolha com: tony "controla o minecraft" (ou terraria / generico).'}


def game_select(p: dict[str, Any]) -> dict[str, Any]:
    """Define o jogo que as frases de jogo controlam por padrão.

    `p` são os params do Action (ex.: {"game": "minecraft"}).
    """
    profile = profile_for(p["game"])  # pega o perfil do jogo pedido.
    set_selected_game(profile.key)  # grava a escolha em disco.
    return {"selecionado": profile.name, "acoes": len(profile.controls),
            "exemplos": sorted(profile.controls),  # lista ordenada das ações desse jogo (para você ver o que dá para fazer).
            "dica": f'Pronto: frases de jogo agora controlam o {profile.name}. Abra-o com: tony "joga {profile.key}".'}


# ---------------------------------------------------------------- execução
def _active_profile(game: str | None) -> GameProfile:
    """Jogo na frente, senão o selecionado (traz para a frente). Recusa se não houver jogo.

    Esta é a função-guardiã: ela decide (e garante) QUAL jogo vamos controlar antes de apertar tecla.
    Ordem de prioridade: 1) jogo específico pedido na frase; 2) jogo já na frente; 3) jogo selecionado.
    """
    title = game_input.active_window_title()
    current = profile_by_window(title) if title else None  # jogo que está na frente (ou None).
    if game is None:  # a frase não pediu um jogo específico ("no minecraft").
        if current:
            return current  # já tem um jogo na frente: usa esse.
        chosen = selected_game()
        if chosen:
            game = chosen  # cai no fluxo abaixo, que traz o jogo escolhido para a frente
        else:
            # Nem jogo na frente, nem escolhido: recusa com uma dica clara (nunca aperta tecla "no vazio").
            raise TonyError(f"Nenhum jogo na frente (janela ativa: '{title or 'desconhecida'}').",
                            'Escolha um jogo (tony "controla o minecraft"), abra o jogo (tony "joga minecraft"), '
                            'deixe a janela dele na frente, ou termine a frase com "no minecraft".')
    wanted = profile_for(game)  # o perfil do jogo que queremos.
    if current and current.key == wanted.key:
        return current  # o jogo desejado já está na frente: ótimo.
    # Import feito AQUI dentro (e não no topo) para evitar importação circular entre módulos.
    from tony.desktop import focus_window, focus_window_where

    def is_wanted(window_title: str) -> bool:  # a janela do JOGO (não o launcher, que também tem o nome)
        found = profile_by_window(window_title)
        return found is not None and found.key == wanted.key

    if not focus_window_where(wanted.name, is_wanted):
        focus_window(wanted.name)  # plano B: foco pelo nome (a primeira janela que tiver o nome)
    title = game_input.active_window_title()  # confere de novo quem está na frente.
    # Só confirma se agora o jogo certo está mesmo na frente. (o `# type: ignore` silencia um aviso do verificador de tipos)
    if title and profile_by_window(title) and profile_by_window(title).key == wanted.key:  # type: ignore[union-attr]
        return wanted
    raise TonyError(f"Não consegui trazer o {wanted.name} para a frente.",
                    f'O jogo está aberto? Abra com: tony "joga {wanted.key}".')


def _control(profile: GameProfile, name: str) -> str:
    """Traduz o nome de uma ação ("pular") para a tecla desse jogo ("space"). Erra claro se não existir."""
    key = profile.controls.get(name)  # .get devolve None se a ação não existe nesse jogo.
    if not key:
        raise TonyError(f"O {profile.name} não tem a ação '{name}'.",
                        "Ações deste jogo: " + ", ".join(sorted(profile.controls)))
    return key


def game_act(p: dict[str, Any]) -> dict[str, Any]:
    """EXECUTA um controle de jogo (apertar tecla/botão). `p` = params do Action."""
    profile = _active_profile(p.get("game"))  # garante o jogo (na frente ou traz à frente).
    control = p["control"]  # qual ação ("pular", "atacar", "soltar_tudo"...).
    if control == "soltar_tudo":  # soltar a pilha inteira = ctrl + soltar
        inputs = ["ctrl", _control(profile, "soltar")]
        return {"game": profile.name, "action": control, **game_input.tap(inputs, 1)}
    inputs = [_control(profile, control)]  # a tecla da ação (uma lista com um item).
    if p.get("sprint") and "correr" in profile.controls:  # se for correndo, adiciona a tecla de correr na frente.
        inputs.insert(0, profile.controls["correr"])
    if "seconds" in p:  # tem duração? então SEGURA por esse tempo.
        result = game_input.hold(inputs, p["seconds"])
    else:  # senão, TOCA o número de vezes (padrão 1).
        result = game_input.tap(inputs, p.get("times", 1))
    return {"game": profile.name, "action": control, **result}  # junta o que foi feito num dicionário de resposta.


def game_look(p: dict[str, Any]) -> dict[str, Any]:
    """EXECUTA um giro de câmera. Converte a direção + intensidade em movimento (dx, dy) do mouse."""
    profile = _active_profile(p.get("game"))
    step = int(profile.look_pixels * float(p.get("amount", 1.0)))  # quantos pixels mover (passo do jogo × intensidade).
    # Mapa direção -> (horizontal, vertical). Ex.: "cima" = mouse para cima = dy negativo.
    # O `[p["direction"]]` no fim pega direto a tupla da direção pedida.
    dx, dy = {"direita": (step, 0), "esquerda": (-step, 0), "cima": (0, -step), "baixo": (0, step),
              "frente": (0, 0), "tras": (step * TURN_AROUND_FACTOR, 0)}[p["direction"]]
    return {"game": profile.name, **game_input.look(dx, dy)}


def _launchable(command: list[str] | None) -> bool:
    """O programa do comando existe (no PATH ou caminho absoluto executável)?"""
    if not command:  # lista vazia ou None -> não dá para abrir.
        return False
    program = command[0]  # o primeiro item é o programa; o resto são argumentos.
    # Está no PATH (shutil.which) OU é um caminho absoluto que o sistema pode executar (os.access X_OK).
    return bool(shutil.which(program)) or (program.startswith("/") and os.access(program, os.X_OK))


def game_launch(name: str) -> dict[str, Any]:
    """Abre um jogo pelo nome. Usa o que o Tony aprendeu dos programas; relê se a informação estiver velha."""
    from tony.system import _spawn, open_app  # import local para evitar importação circular.

    data = knowledge.load()  # carrega o que o Tony já sabe dos programas/jogos.
    game = knowledge.find_game(name, data)  # procura o jogo pelo nome.
    if game is None and knowledge.is_stale():  # não achou e os dados estão velhos? então reaprende e procura de novo.
        knowledge.learn()
        game = knowledge.find_game(name)
    if game and _launchable(game.get("launch")):  # achou e dá para abrir o executável dele.
        _spawn(game["launch"])  # abre o jogo (sem travar o Tony esperando).
        return {"launched": game["name"], "store": game.get("store"),
                "next": "Espere o jogo abrir e clique em Jogar; depois use frases como 'anda pra frente 2 segundos'."}
    # Conhecemos o jogo (tem perfil), mas ele não está instalado: explica como resolver.
    if fold(name) in PROFILES and fold(name) != "generico":
        raise TonyError(f"O {PROFILES[fold(name)].name} não está instalado neste PC.",
                        "Instale o jogo (ex.: pela Steam) e rode `tony aprender`.")
    return open_app(name)  # último caso: tenta abrir como um programa qualquer.
