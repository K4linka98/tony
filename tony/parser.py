"""Parser de frases (português e inglês) -> lista de ações estruturadas.

Exemplo:
    parse('abre o youtube e toca "lofi girl"')
    -> [Action('navigate', {'url': 'https://www.youtube.com'}),
        Action('youtube_play', {'query': 'lofi girl'})]

Regras de ouro:
- Cada passo é reconhecido pelo VERBO inicial (abre/abra/abrir, clica/clique...).
- Argumentos são recortados do texto ORIGINAL (mantém maiúsculas e acentos).
- O que não for entendido vira Action('unknown') — nunca adivinha uma ação perigosa.
"""

from __future__ import annotations

import re
import shutil
from collections.abc import Callable
from dataclasses import replace

from tony.actions import ARTICLES as _ARTICLES
from tony.actions import Action
from tony.actions import clean_arg as _clean_arg
from tony.actions import lead as _lead
from tony.actions import looks_like_path as _looks_like_path
from tony.agents_route import is_agents_phrase, parse_agents
from tony.everyday import everyday
from tony.games import games
from tony.parser_play import play
from tony.parser_more import files_advanced, network, web_extra, wifi_login
from tony.parser_window import in_window
from tony.sites import find_site, find_url, fuzzy_site, site_by_trailing_mention
from tony.textutil import (
    _mask_quotes,
    ORDINALS,
    all_quoted,
    first_quoted,
    fold,
    parse_duration_seconds,
    parse_keys,
    split_steps,
    strip_fillers,
)

# Limite de segurança: "espera 10 horas" vira no máximo 5 minutos.
MAX_WAIT_SECONDS = 300


# Todo "handler" recebe (frase original, frase dobrada) e devolve uma Action ou None.
# "Dobrada" (fold) = minúsculas e sem acentos, para comparar "Abre", "abre" e "ABRÉ" igual.
# None quer dizer "não é comigo": o parser tenta o próximo handler.
Handler = Callable[[str, str], "Action | None"]


# Frase inteira -> lista de ações. split_steps corta em "e", "depois", ";"...
# ex.: "abre o youtube e toca lofi" -> 2 passos.
def parse(text: str) -> list[Action]:
    """Converte uma frase (com um ou vários passos) em ações."""
    # Pedido para a equipe de agentes: vai inteiro (os agentes dividem o trabalho entre eles).
    if is_agents_phrase(strip_fillers(text)):
        return [parse_step(strip_fillers(text))]
    actions: list[Action] = []
    for step in split_steps(text):
        clean = strip_fillers(step)
        if clean:
            actions.append(parse_step(clean))
    # Exceção: a missão do Minecraft já abre o jogo; não precisa abrir de novo.
    if any(a.kind in ("mc_mission", "mc_new_world") for a in actions):  # a missão já abre o jogo
        actions = [a for a in actions if not (a.kind == "game_launch" and fold(a.params.get("name", "")) == "minecraft")]
    return actions


# Frases que começam com estes verbos NUNCA viram ação de rede/sistema por causa de palavras soltas
# (ex.: 'digita "ativa o boost de rede"' ou 'abre https://...texto-com-boost...').
_NOT_NETWORK_LEADS = re.compile(
    r"^(?:digita|digite|escreve|escreva|preenche|preencha|busca|busque|pesquisa|pesquise|procura|procure|"
    r"abre|abra|acessa|acesse|entra|entre|vai|va|navega|toca|toque|coloca|coloque|cria|crie|salva|salve|"
    r"executa|execute|roda|rode|clica|clique|baixa|baixe|envia|envie|type|open|search)\b")


def _open_link(step: str, folded: str) -> Action | None:
    """'abre https://…' / 'vai para site.com' com só um link: sempre abre o link."""
    end = _lead(folded, _OPEN_VERBS) or _lead(folded, _GO_VERBS, r"(?:\s+(?:para|pra|pro|em|no|na|ao|a|to))?")
    if not end:
        return None
    rest = step[end:].strip().strip("\"'“”")
    if re.match(r"^https?://\S+$", rest, re.I):
        return Action("navigate", {"url": rest})
    return None


# Um passo -> uma ação. Pergunta a cada handler, NA ORDEM de HANDLERS, até um aceitar.
# Se ninguém aceitar, vira "unknown" (o Tony nunca chuta uma ação perigosa).
def parse_step(step: str) -> Action:
    folded = fold(step)
    # Versão com o texto entre aspas apagado: 'digita "reinicia a rede"' não pode reiniciar a rede!
    masked = _mask_quotes(folded)
    # "... na janela do X": clicar/apertar/digitar numa janela que pode estar atrás (parser_window.py).
    windowed = in_window(step, parse_step)
    if windowed is not None:
        return replace(windowed, source=step)
    for handler in HANDLERS:
        if handler is network:
            if _NOT_NETWORK_LEADS.match(folded):
                continue
            action = handler(step, masked)  # palavras entre aspas não disparam ações de rede
        else:
            action = handler(step, folded)
        if action is not None:
            # replace() cria uma CÓPIA da Action com o texto original anotado (Action é imutável).
            return replace(action, source=step)
    return Action("unknown", {"text": step}, step)


# ------------------------------------------------------------------ helpers
def _exact_site(folded_rest: str):
    """'youtube' / 'o site do youtube' -> Site, mas 'vscode' -> None."""
    rest = re.sub(r"^(?:o\s+|a\s+)?(?:site\s+(?:do|da|de)\s+)?", "", folded_rest).strip(" .!?")
    site = find_site(rest)
    if site and any(rest == fold(alias) for alias in site.aliases):
        return site
    return None


# ------------------------------------------------------------------ handlers
# Cada _nome abaixo é um handler: tenta reconhecer UM tipo de frase com expressões regulares (re).
# Dica para ler regex: ^ = começo, \s+ = espaços, (?:a|b) = "a" ou "b", ? = opcional, \b = fim de palavra.
def _help(step: str, folded: str) -> Action | None:
    if re.match(r"^(?:ajuda|help|comandos|o\s+que\s+(?:voce\s+|vc\s+)?(?:sabe|consegue|pode)\s+fazer)\b", folded):
        return Action("help")
    return None


def _update(step: str, folded: str) -> Action | None:
    if re.match(r"^(?:atualiza|atualize|atualizar|update)\s+(?:o\s+)?tony\b", folded):
        return Action("update")
    return None


def _browser_control(step: str, folded: str) -> Action | None:
    if re.match(r"^(?:fecha|feche|fechar|close)\s+(?:o\s+)?(?:navegador|browser|chrome|chromium)\b", folded):
        return Action("close_browser")
    if re.match(r"^(?:fecha|feche|fechar|close)\s+(?:a\s+)?(?:aba|guia|tab)\b", folded):
        return Action("close_tab")
    if re.match(r"^(?:abre|abra|abrir|open)\s+(?:uma\s+)?(?:nova\s+)?(?:aba|guia|tab)\b", folded):
        url = find_url(step)
        return Action("new_tab", {"url": url} if url else {})
    if re.match(r"^(?:volta|volte|voltar|back|go\s+back)\b", folded):
        return Action("back")
    if re.match(r"^(?:avanca|avance|avancar|forward)\b", folded):
        return Action("forward")
    if re.match(r"^(?:recarrega|recarregue|recarregar|atualiza|atualize|reload|refresh)\b", folded):
        return Action("reload")
    if re.match(r"^(?:onde\s+(?:eu\s+)?estou|qual\s+(?:e\s+)?(?:a\s+|o\s+)?(?:url|titulo|pagina|endereco))", folded):
        return Action("page_info")
    return None


# Arquivos simples: criar (write_file), criar pasta, ler e listar.
# Observe: o caminho é recortado de "step" (original) usando a posição achada em "folded",
# por isso acentos e maiúsculas do nome do arquivo são preservados.
def _files(step: str, folded: str) -> Action | None:
    write = re.match(
        r"^(?:cria|crie|criar|salva|salve|salvar|escreve|escreva|escrever|grava|grave)\s+"
        r"(?:o\s+|um\s+)?(?:novo\s+)?arquivo\s+", folded)
    if write:
        rest = step[write.end():]
        quoted = all_quoted(rest)
        content_match = re.search(r"\s+com\s+(?:o\s+)?(?:conteudo|texto)?\s*:?\s*", fold(rest))
        if quoted:
            path = quoted[0]
            content = quoted[1] if len(quoted) > 1 else (rest[content_match.end():] if content_match else "")
        else:
            path = rest[: content_match.start()] if content_match else rest
            content = rest[content_match.end():] if content_match else ""
        if not (quoted and len(quoted) > 1):
            content = content.strip()  # sem aspas: texto como veio (aspas preservam pontuação exata)
        return Action("write_file", {"path": _clean_arg(path), "content": content})
    mkdir = re.match(r"^(?:cria|crie|criar)\s+(?:a\s+|uma\s+)?(?:nova\s+)?(?:pasta|diretorio)\s+", folded)
    if mkdir:
        return Action("make_dir", {"path": _clean_arg(step[mkdir.end():])})
    read = re.match(
        r"^(?:le|leia|ler|mostra|mostre|read|show|cat)\s+(?:o\s+)?(?:conteudo\s+(?:do|de)\s+)?(?:arquivo|file)\s+",
        folded)
    if read:
        return Action("read_file", {"path": _clean_arg(step[read.end():])})
    listing = re.match(
        r"^(?:lista|liste|listar|ls|dir|mostra|mostre)\s+(?:os\s+|as\s+|o\s+)?"
        r"(?:arquivos|pastas|conteudo|itens)\b(?:\s+(?:da|do|de|em|na|no)\s+(?:pasta|diretorio)?)?\s*", folded)
    if listing or re.match(r"^(?:lista|liste|listar|ls|dir)\s*$", folded):
        rest = step[listing.end():] if listing else ""
        return Action("list_files", {"path": _clean_arg(rest) or "."})
    return None


# "toca X" -> tocar X no YouTube (ou buscar em outro site se a frase terminar com "no spotify" etc.).
def _youtube(step: str, folded: str) -> Action | None:
    end = _lead(folded, "toca|toque|tocar|coloca|coloque|bota|bote|poe|ponha|play|reproduz|reproduza|"
                        "assiste|assista|assistir|watch")
    if end is None:
        video = re.match(r"^(?:abre|abra|abrir|open)\s+(?:um\s+|o\s+)?(?:video|clipe)\s+", folded)
        if not video or "youtube" not in folded:
            return None
        end = video.end()
    rest = step[end:]
    prefix = re.match(r"^(?:(?:um|uma|o|a)\s+)?(?:video|videos|musica|musicas|clipe|som|playlist|album)?\s*"
                      r"(?:de|do|da|sobre)?\s+", fold(rest))
    if prefix and prefix.end() > 0:
        rest = rest[prefix.end():]
    query, site = site_by_trailing_mention(rest)
    query = _clean_arg(query)
    if not query:
        return None
    if site and site.key not in ("youtube", "google"):
        return Action("navigate", {"url": site.search_url(query)})
    return Action("youtube_play", {"query": query})


# "busca X [no site Y]" -> pesquisa. Sem site citado, usa o Google.
def _search(step: str, folded: str) -> Action | None:
    end = _lead(folded, "busca|busque|buscar|pesquisa|pesquise|pesquisar|procura|procure|procurar|"
                        "search|googla|googlar|look\\s+up")
    if end is None:
        return None
    rest = step[end:]
    site = None
    lead_site = re.match(r"^(?:no|na|em|pelo|pela|on|in)\s+(?:o\s+|a\s+)?", fold(rest))
    if lead_site:
        candidate = find_site(rest[: 40])
        if candidate:
            alias_match = re.match(
                rf"^(?:no|na|em|pelo|pela|on|in)\s+(?:o\s+|a\s+)?(?:{'|'.join(re.escape(fold(a)) for a in candidate.aliases)})\b\s*(?:por\s+|sobre\s+)?",
                fold(rest))
            if alias_match:
                rest, site = rest[alias_match.end():], candidate
    rest = re.sub(r"^(?:por|sobre|for|about)\s+", "", rest, flags=re.IGNORECASE)
    if site is None:
        rest, site = site_by_trailing_mention(rest)
    query = _clean_arg(rest)
    if not query:
        return None
    return Action("search", {"query": query, "site": site.key if site else "google"})


def _focus(step: str, folded: str) -> Action | None:
    match = re.match(
        r"^(?:foca|foque|focar|ativa|ative|alterna|alterne|muda|mude|troca|troque|vai|va)\s+"
        r"(?:para\s+|pra\s+|na\s+|a\s+)?(?:a\s+)?janela\s+(?:do\s+|da\s+|de\s+)?", folded)
    if match:
        return Action("focus_window", {"title": _clean_arg(step[match.end():])})
    return None


_OPEN_VERBS = "abre|abra|abrir|abri|open|inicia|inicie|iniciar|launch|start"
_GO_VERBS = r"vai|va|ir|acessa|acesse|acessar|entra|entre|navega|navegue|visita|visite|go\s+to|visit|browse"


# "abre X": decide se X é terminal, arquivo/pasta, link, site conhecido ou programa.
# A ordem dos testes abaixo é a ordem de prioridade.
def _open(step: str, folded: str) -> Action | None:
    is_open = _lead(folded, _OPEN_VERBS)
    is_go = None if is_open is not None else _lead(folded, _GO_VERBS, r"(?:\s+(?:para|pra|pro|em|no|na|ao|a|to))?")
    end = is_open if is_open is not None else is_go
    if end is None:
        return None
    rest = step[end:].strip()
    rest_f = fold(rest)
    if not rest:
        return None
    if is_open is not None and re.match(
            r"^(?:um\s+|uma\s+|o\s+|a\s+)?(?:novo\s+)?(?:terminal|console|prompt|cmd|powershell|konsole|shell)\b", rest_f):
        return Action("open_terminal")
    target = re.match(r"^(?:o\s+|a\s+)?(?:arquivo|pasta|diretorio|file|folder)\s+", rest_f)
    if target:
        return Action("open_path", {"path": _clean_arg(rest[target.end():])})
    if _looks_like_path(rest):
        return Action("open_path", {"path": _clean_arg(rest)})
    url = find_url(rest)
    if url:
        return Action("navigate", {"url": url})
    site = _exact_site(rest_f)
    if site:
        return Action("navigate", {"url": site.home})
    if is_go is not None:
        return Action("search", {"query": _clean_arg(rest), "site": "google"})
    app = re.sub(r"^(?:o\s+|a\s+)?(?:aplicativo|app|programa|software)\s+(?:do\s+|da\s+|de\s+)?", "", rest_f)
    name = _clean_arg(rest[len(rest) - len(app):])
    # Corrige erros de digitação de sites ("yutube"), mas só se não existir um programa com esse nome.
    typo_site = fuzzy_site(name) if app == rest_f.removeprefix("o ").removeprefix("a ") else None
    if typo_site and not shutil.which(fold(name)):  # 'abre o yutube' -> youtube (se não for um programa)
        return Action("navigate", {"url": typo_site.home, "corrected": typo_site.key})
    return Action("open_app", {"name": name})


# "aperta ctrl+c" -> lista de teclas ['ctrl', 'c'].
def _keys(step: str, folded: str) -> Action | None:
    end = _lead(folded, "pressiona|pressione|pressionar|tecla|teclas|atalho|hotkey|press|da|de|manda|mande|"
                        "envia|envie|aperta|aperte|apertar|hit")
    if end is None:
        return None
    rest = re.sub(r"^(?:um\s+|uma\s+|o\s+|a\s+)?(?:tecla|teclas|atalho)?\s*", "", folded[end:])
    # tira "no desktop" ANTES de ler as teclas, senão "enter no desktop" não é reconhecido
    desktop = bool(re.search(_DESKTOP_RE, rest))
    keys = parse_keys(re.sub(_DESKTOP_RE, "", rest))
    return Action("press_keys", {"keys": keys, "desktop": desktop}) if keys else None


# "clica em X": coordenadas (100,200), ordinais ("primeiro resultado"), seletor CSS entre aspas,
# ou, no caso comum, o TEXTO visível do botão/link.
def _click(step: str, folded: str) -> Action | None:
    end = _lead(folded, "clica|clique|clicar|click|aperta|aperte|apertar|pressiona|pressione|seleciona|selecione",
                r"(?:\s+(?:em|no|na|nos|nas|sobre|on))?")
    if end is None:
        return None
    rest = step[end:].strip()
    rest_f = fold(rest)
    # Separador entre x e y: vírgula, "x", "×", ";" OU só espaço ("clica em 1064 659").
    # Sem aceitar o espaço, "1064 659" virava clique no TEXTO "1064 659" (OCR) e o Tony
    # clicava onde esse texto aparecesse na tela (ex.: no terminal que mostrava o comando).
    coords = re.search(r"(\d{1,5})(?:\s*[,x×;]\s*|\s+)(\d{1,5})|x\s*=?\s*(\d{1,5})\s+y\s*=?\s*(\d{1,5})", rest_f)
    if coords and (re.match(r"^(?:posicao|coordenada|ponto|pixel|x)", rest_f) or re.fullmatch(r"[\d\s,x×]+", rest_f)):
        nums = [int(n) for n in coords.groups() if n is not None]
        button = "right" if "direito" in folded or "right" in folded else "left"
        return Action("mouse_click", {"x": nums[0], "y": nums[1], "button": button})
    ordinal = re.match(r"^(\w+)\s*(resultado|link|video|item|produto|botao|opcao)?\b", rest_f)
    if ordinal and ordinal.group(1) in ORDINALS and (ordinal.group(2) or rest_f.strip() in ORDINALS):
        return Action("click_nth", {"n": ORDINALS[ordinal.group(1)], "what": ordinal.group(2) or "resultado"})
    quoted = first_quoted(rest)
    if quoted and re.match(r"^[.#\[]|.*[>=:]", quoted):
        return Action("click_selector", {"selector": quoted})
    role = None
    role_match = re.match(r"^(?:o\s+|a\s+)?(botao|link|aba|menu|campo|caixa)\s+(?:de\s+|do\s+|da\s+)?", rest_f)
    if role_match:
        role = {"botao": "button", "link": "link", "aba": "tab", "menu": "menuitem"}.get(role_match.group(1))
        rest = rest[role_match.end():]
    text = _clean_arg(rest)
    if not text:
        return None
    return Action("click_text", {"text": text, "role": role})


_DESKTOP_RE = r"\b(?:no desktop|na area de trabalho|na janela(?: ativa)?|global(?:mente)?|fora do navegador|no terminal|no app)\b"


# "digita X [no campo Y]": o texto entre aspas tem prioridade; senão, tudo até "no campo".
def _type(step: str, folded: str) -> Action | None:
    end = _lead(folded, "digita|digite|digitar|escreve|escreva|escrever|preenche|preencha|insere|insira|type|write|fill")
    if end is None:
        return None
    rest = step[end:]
    rest_f = fold(rest)
    desktop = bool(re.search(_DESKTOP_RE, folded))
    fill = re.match(r"^(?:o\s+|a\s+)?(?:campo|caixa)\s+(.+?)\s+com\s+(.+)$", rest_f)
    if fill:
        return Action("type_text", {"text": _clean_arg(rest[fill.start(2):]),
                                    "field": _clean_arg(rest[fill.start(1):fill.end(1)]), "desktop": False})
    quoted = all_quoted(rest)
    field_match = re.search(r"\s+(?:no|na|em)\s+(?:o\s+|a\s+)?(?:campo|caixa|input|barra)(?:\s+(?:de|do|da))?\s+", rest_f)
    field_name = None
    if field_match:
        field_name = _clean_arg(rest[field_match.end():])
    if quoted:
        text = quoted[0]
    else:
        cut = re.search(rf"\s+(?:no|na|em)\s+(?:o\s+|a\s+)?(?:campo|caixa|input|barra)\b|\s*{_DESKTOP_RE}", rest_f)
        text = rest[: cut.start()] if cut else rest
        text = text.strip()
    if not text:
        return None
    return Action("type_text", {"text": text, "field": field_name, "desktop": desktop})


def _scroll(step: str, folded: str) -> Action | None:
    end = _lead(folded, "rola|role|rolar|desce|desca|descer|sobe|suba|subir|scroll")
    if end is None:
        return None
    direction = "down"
    if re.match(r"^(?:sobe|suba|subir)", folded) or re.search(r"\b(?:cima|up)\b", folded):
        direction = "up"
    if re.search(r"\b(?:topo|inicio|top)\b", folded):
        direction = "top"
    elif re.search(r"\b(?:fim|final|bottom|ate embaixo|tudo)\b", folded):
        direction = "bottom"
    times = re.search(r"(\d+)\s*vez", folded)
    return Action("scroll", {"direction": direction, "times": int(times.group(1)) if times else 1})


def _wait(step: str, folded: str) -> Action | None:
    if _lead(folded, "espera|espere|esperar|aguarda|aguarde|aguardar|wait") is None:
        return None
    return Action("wait", {"seconds": min(parse_duration_seconds(folded, 2.0), MAX_WAIT_SECONDS)})


def _screenshot(step: str, folded: str) -> Action | None:
    if not re.match(r"^(?:(?:tira|tire|faz|faca|bate|bata|take)\s+(?:um\s+|uma\s+|a\s+)?)?"
                    r"(?:print|printa|printe|screenshot|captura\s+(?:de\s+|da\s+)?tela|capture)", folded):
        return None
    if re.search(r"\b(?:do jogo|no jogo|do minecraft|no minecraft|da janela do jogo)\b", folded):
        return Action("game_shot", {})
    named = re.search(r"\b(?:da janela do|da janela da|da janela de|do programa|do app|do aplicativo)\s+([\w.\- ]+?)\s*$", folded)
    if named:
        return Action("window_shot", {"name": named.group(1).strip()})
    if re.search(r"\b(?:janela ativa|janela da frente|janela aberta|janela atual|dessa janela|desta janela|da janela)\b", folded):
        return Action("window_shot", {"name": None})
    desktop = bool(re.search(r"\b(?:tela inteira|desktop|area de trabalho|monitor|computador|pc|sistema)\b", folded))
    return Action("screenshot", {"desktop": desktop})


def _delete_screenshot(step: str, folded: str) -> Action | None:
    # "apaga o print", "exclui o último print", 'apaga o print "/caminho.png"' — passo final do loop da IA
    if not re.match(r"^(?:apaga|apague|apagar|exclui|exclua|excluir|deleta|delete|deletar|remove|remova)\s+"
                    r"(?:(?:o|a|os|as|esse|essa|esta|este|ultimo|ultima)\s+)*"
                    r"(?:print|prints|screenshot|screenshots|captura|capturas|imagem)\b", folded):
        return None
    match = re.search(r"(/[^\s\"']+\.png)", step)
    return Action("delete_screenshot", {"path": first_quoted(step) or (match.group(1) if match else None)})


_READ_TARGETS = (
    (r"\bocr\b", "ocr"),
    (r"\blinks?\b", "read_links"),
    (r"\bbot(?:ao|oes)\b|\bbuttons?\b", "read_buttons"),
    (r"\bformularios?\b|\bcampos\b|\bforms?\b", "read_forms"),
    (r"\bimagens?\b|\bfotos?\b|\bimages?\b", "read_images"),
    (r"\btabelas?\b|\btables?\b", "read_tables"),
    (r"\bacessibilidade\b|\baria\b|\baccessibility\b", "read_accessibility"),
    (r"\btela\b|\bpagina\b|\bsite\b|\btudo\b|\bscreen\b|\bpage\b", "read_page"),
    (r"\btexto\b|\btext\b|\bconteudo\b|\bresultados?\b", "read_text"),
)


# "lê a tela", "mostra os links"...: _READ_TARGETS (acima) mapeia a palavra para o tipo de leitura.
def _read(step: str, folded: str) -> Action | None:
    if re.match(r"^(?:faz|faca|roda|rode)\s+(?:um\s+)?ocr\b|^ocr\b", folded):
        return Action("ocr")
    end = _lead(folded, r"le|leia|ler|mostra|mostre|ve|veja|ver|read|show|diz|diga|fala|fale|quais(?:\s+sao)?|"
                        r"extrai|extraia|extrair|pega|pegue|pegar|coleta|colete|scrape|extract|lista|liste|listar")
    if end is None:
        return None
    rest = step[end:]
    quoted = first_quoted(rest)
    if quoted and re.match(r"^(?:extrai|extraia|extrair|pega|pegue|pegar|coleta|colete|scrape|extract)", folded):
        return Action("extract", {"selector": quoted})
    for pattern, kind in _READ_TARGETS:
        if re.search(pattern, fold(rest)):
            return Action(kind)
    return Action("read_text")


# "executa \"git status\"" ou "$ git status" -> roda um comando no terminal.
def _run(step: str, folded: str) -> Action | None:
    if step.startswith("$ "):
        return Action("run_command", {"command": step[2:].strip()})
    end = _lead(folded, "executa|execute|executar|roda|rode|rodar|run|exec", r"(?:\s+(?:o|a))?(?:\s+(?:comando|command))?")
    if end is None:
        match = re.match(r"^(?:comando|command)\s*:?\s*", folded)
        if not match:
            return None
        end = match.end()
    rest = step[end:]
    if re.match(r"^(?:o\s+|a\s+)?(?:programa|aplicativo|app)\s+", fold(rest)):
        return _open("abre " + rest, "abre " + fold(rest))
    command = first_quoted(rest)
    command = command if command is not None else rest.strip()
    return Action("run_command", {"command": command}) if command else None


def _mouse_move(step: str, folded: str) -> Action | None:
    match = re.match(r"^(?:move|mova|mexe|mexa)\s+o\s+mouse\s+(?:para|pra|ate)?\s*(\d{1,5})\s*[,x ]\s*(\d{1,5})", folded)
    if match:
        return Action("mouse_move", {"x": int(match.group(1)), "y": int(match.group(2))})
    return None


# A ordem importa: intenções mais específicas primeiro.
# Para ensinar uma frase nova: escreva um handler e coloque-o aqui na posição certa
# (antes de handlers mais genéricos que "roubariam" a frase, como _open e _read).
HANDLERS: tuple[Handler, ...] = (
    parse_agents, _help, _update, play, games, _open_link, _delete_screenshot, files_advanced, web_extra, wifi_login, network, _browser_control, everyday, _files, _focus,
    _mouse_move, _screenshot,
    _youtube, _search, _keys, _click, _type, _scroll, _wait, _run, _open, _read,
)
