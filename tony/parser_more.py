"""Frases de arquivos avançados, rede e web extra (complementa tony/parser.py).

Cada função recebe (passo original, passo "dobrado" sem acento/minúsculo) e devolve Action ou None.
"""

from __future__ import annotations

import re

from tony.actions import Action, clean_arg
from tony.sites import find_site, find_url
from tony.textutil import all_quoted, fold

# Pedaços de frase que dizem ONDE procurar: "no pc todo", "da pasta X", "na pasta X".
_WHOLE_PC = re.compile(r"\s+(?:em\s+)?(?:todo\s+o\s+|no\s+)?(?:pc|computador|sistema|disco)(?:\s+(?:todo|inteiro))?\s*$")
_OF_FOLDER = re.compile(r"\s+(?:da|do|de|na|no|em)\s+(?:pasta\s+(?:de\s+|do\s+|da\s+)?)?(.+)$")
_IN_FOLDER = re.compile(r"\s+(?:na|no|em|dentro\s+d[aoe])\s+(?:pasta\s+(?:de\s+|do\s+|da\s+)?)?(.+)$")


# Recorta um pedaço do texto ORIGINAL usando posições achadas no texto dobrado (mesmo tamanho).
def _slice(step: str, folded: str, start: int, end: int | None = None) -> str:
    return step[start:end if end is not None else len(step)]


_HERE = {"", "pasta", "aqui", "atual", "pasta atual", "esta pasta", "essa pasta", "nesta pasta", "."}


def _folder(text: str) -> str:
    """'pasta atual' / 'aqui' / '.' -> '.'; senão o nome da pasta."""
    value = clean_arg(text)
    return "." if fold(value) in _HERE or value.strip() == "." else value


# Separa "<o que procurar> [no pc todo | na pasta X]" em três partes.
def _scope(step: str, folded: str, start: int) -> tuple[str, bool, str | None]:
    """Recorta '<alvo> [no pc todo | na pasta X]' -> (alvo, pc_todo, pasta)."""
    rest_f = folded[start:]
    whole = _WHOLE_PC.search(rest_f)
    if whole:
        return clean_arg(_slice(step, folded, start, start + whole.start())), True, None
    quoted = all_quoted(step[start:])
    folder = _IN_FOLDER.search(rest_f)
    if folder and not (quoted and len(quoted) == 1 and quoted[0] in step[start + folder.start():]):
        target = clean_arg(_slice(step, folded, start, start + folder.start()))
        return target, False, _folder(_slice(step, folded, start + folder.start(1)))
    return clean_arg(step[start:]), False, None


# ---------------------------------------------------------------- arquivos
# Handler de arquivos avançados: procurar por nome/conteúdo, copiar, mover, renomear, lixeira, zip, espaço...
def files_advanced(step: str, folded: str) -> Action | None:
    m = re.match(r"^(?:procura|procure|procurar|acha|ache|achar|encontra|encontre|encontrar|busca|busque|buscar|"
                 r"localiza|localize|find)\s+(?:o\s+|a\s+|os\s+|as\s+)?(arquivos?|pastas?|diretorios?)"
                 r"\s+(?:chamad[oa]s?\s+|com\s+o\s+nome\s+|de\s+nome\s+)?", folded)
    if m:
        target, whole, folder = _scope(step, folded, m.end())
        return Action("find_files", {"name": target, "whole_pc": whole, "root": folder,
                                     "folders": m.group(1).startswith(("pasta", "diretorio"))})
    m = re.match(r"^(?:procura|procure|busca|busque|acha|ache|encontra|encontre)\s+(?:o\s+)?(?:texto|palavra|frase)\s+"
                 r"|^(?:quais|que)\s+arquivos\s+(?:tem|contem|contém)\s+(?:o\s+texto\s+|a\s+palavra\s+)?", folded)
    if m:
        target, whole, folder = _scope(step, folded, m.end())
        target = re.sub(r"\s+(?:nos|em)\s+arquivos\s*$", "", target)
        return Action("grep_files", {"text": target, "whole_pc": whole, "root": folder})
    m = re.match(r"^(?!.*\bmouse\b)(?:copia|copie|copiar|copy|move|mova|mover|renomeia|renomeie|renomear|rename)\s+"
                 r"(?:o\s+|a\s+)?(?:arquivo\s+|pasta\s+)?", folded)
    if m:
        verb = folded.split()[0]
        kind = "copy_file" if verb.startswith("cop") else "rename_file" if verb.startswith(("renom", "rename")) else "move_file"
        sep = re.search(r"\s+(?:para|pra|pro|to|como)\s+(?:a\s+|o\s+)?(?:pasta\s+)?", folded[m.end():])
        quoted = all_quoted(step[m.end():])
        if len(quoted) >= 2:
            src, dst = quoted[0], quoted[1]
        elif sep:
            src = clean_arg(step[m.end(): m.end() + sep.start()])
            dst = clean_arg(step[m.end() + sep.end():])
        else:
            return None
        return Action(kind, {"src": src, "dst": dst})
    m = re.match(r"^(?:apaga|apague|apagar|deleta|delete|deletar|exclui|exclua|excluir|remove|remova|remover|"
                 r"joga|jogue|manda|mande)\s+(?:o\s+|a\s+)?(?:arquivo\s+|pasta\s+)?", folded)
    if m and (not re.match(r"^(?:joga|jogue|manda|mande)\b", folded) or re.search(r"\blixeira\b", folded)):
        target = re.sub(r"\s+(?:para|pra|na)\s+(?:a\s+)?lixeira\s*$", "", step[m.end():], flags=re.I)
        if target.strip():
            return Action("trash", {"path": clean_arg(target)})
    m = re.match(r"^(?:compacta|compacte|compactar|zipa|zipe|zipar|comprime|comprima|comprimir|zip)\s+"
                 r"(?:o\s+|a\s+)?(?:arquivo\s+|pasta\s+)?", folded)
    if m:
        sep = re.search(r"\s+(?:em|como|para|pra)\s+", folded[m.end():])
        src = step[m.end(): m.end() + sep.start()] if sep else step[m.end():]
        dst = clean_arg(step[m.end() + sep.end():]) if sep else None
        return Action("compress", {"src": clean_arg(src), "dst": dst})
    m = re.match(r"^(?:descompacta|descompacte|descompactar|extrai|extraia|extrair|deszipa|unzip)\s+"
                 r"(?:o\s+|a\s+)?(?:arquivo\s+)?(?=.*\.(?:zip|tar|tgz|gz|xz|bz2)\b)", folded)
    if m:
        sep = re.search(r"\s+(?:em|na|no|para|pra)\s+(?:a\s+)?(?:pasta\s+)?", folded[m.end():])
        src = step[m.end(): m.end() + sep.start()] if sep else step[m.end():]
        dst = clean_arg(step[m.end() + sep.end():]) if sep else None
        return Action("extract_archive", {"src": clean_arg(src), "dst": dst})
    if re.search(r"\b(?:espaco|armazenamento)\s+(?:em\s+|no\s+|livre|do\s+)?(?:disco|hd|ssd|pc)?|\bquanto\s+espaco\b"
                 r"|\bdisco\s+(?:cheio|livre)\b", folded):
        return Action("disk_usage")
    m = re.search(r"\b(?:maiores|mais\s+pesados)\s+arquivos\b", folded)
    if m:
        folder = _OF_FOLDER.search(folded[m.end():])
        return Action("largest_files", {"root": _folder(step[m.end() + folder.start(1):]) if folder else None})
    m = re.search(r"\barquivos\s+(?:recentes|modificados|alterados|novos)\b", folded)
    if m:
        hours = 24.0
        span = re.search(r"(\d+)\s*(hora|dia|semana)", folded)
        if span:
            hours = float(span.group(1)) * {"hora": 1, "dia": 24, "semana": 168}[span.group(2)]
        elif re.search(r"\bsemana\b", folded):
            hours = 168
        folder = _OF_FOLDER.search(folded[m.end():])
        folder_text = step[m.end() + folder.start(1):] if folder else None
        if folder_text and re.match(r"^(?:\d+|ultim|hoje|ontem|semana|mes)", fold(folder_text)):
            folder_text = None
        return Action("recent_files", {"hours": hours, "root": _folder(folder_text) if folder_text else None})
    m = re.match(r"^(?:qual\s+o\s+tamanho\s+(?:d[oa]\s+)?|tamanho\s+d[oa]\s+|informacoes\s+d[oa]\s+|"
                 r"detalhes\s+d[oa]\s+|info\s+(?:d[oa]\s+)?)(?:arquivo\s+|pasta\s+)?", folded)
    if m:
        return Action("file_info", {"path": clean_arg(step[m.end():])})
    return None


# ---------------------------------------------------------------- rede
_FIX_VERBS = (r"conserta|conserte|consertar|arruma|arrume|arrumar|corrige|corrija|corrigir|repara|repare|reparar|"
              r"resolve|resolva|resolver|destrava|destrave|destravar|ajeita|ajeite|ajeitar")
_NET_NOUN = r"(?:internet|rede|wi-?fi|dns|conexao)"
# "não funciona", "nenhum site abre", "não consigo entrar": a falha vem logo depois da negação (até 2 palavras)
# Reconhece reclamações tipo "nada funciona", "nenhum site abre" (falha descrita com negação).
_NEGATED_FAILURE = re.compile(r"\b(?:nao|nada|nenhum|nenhuma)\s+(?:\S+\s+){0,2}?(?:funcion\w*|conect\w*|naveg\w*|"
                              r"abr\w*|abre|entr\w*|carreg\w*|acess\w*|pega\w*|vai)\b")
# "estou sem internet", "fica sem conexão" — mas não "conecta no wifi sem senha" nem "lista as redes sem internet"
_NO_INTERNET = re.compile(r"(?:^|\b(?:estou|to|fiquei|fico|ficou|fica|estamos|esta|ta|continua|continuo|deu)\s+)"
                          r"sem\s+(?:internet|conexao)\b")
_NET_OR_SITE = re.compile(r"\b(?:internet|rede|wi-?fi|wlan|conexao|dns|sites?|paginas?|claude|chatgpt|curso|"
                          r"plataforma)\b|\b[a-z0-9-]+\.(?:com|br|ai|org|net|io|app|dev|edu|gov)\b")


# Quais sites a pessoa citou na reclamação (para testar exatamente esses).
def _sites_mentioned(step: str, folded: str) -> list[str]:
    """Sites citados na reclamação ('o claude não abre', 'meucurso.com.br não entra')."""
    found = [re.sub(r"^https?://", "", url).split("/")[0] for url in (find_url(step),) if url]
    site = find_site(step)
    if site:
        found.append(re.sub(r"^https?://", "", site.home).split("/")[0])
    if re.search(r"\bclaude\b", folded):
        found.append("claude.ai")
    return list(dict.fromkeys(found))


# "a internet não funciona": diagnosticar; "conserta": consertar; "desfaz": reverter.
def _network_repair(step: str, folded: str) -> Action | None:
    """Internet que não funciona numa rede: desfazer o conserto, consertar ou diagnosticar."""
    if re.search(r"\b(?:reverte|reverta|reverter|desfaz|desfaca|desfazer|desativa|desative|cancela|cancele)\s+"
                 rf"(?:o\s+|a\s+)?(?:conserto|correcao|reparo)\s+d[aoe]\s+{_NET_NOUN}\b", folded):
        return Action("net_fix_revert")
    if re.search(rf"\b(?:{_FIX_VERBS})\s+(?:(?:o|a|minha|meu|essa|esse|esta|este)\s+)?(?:problema\s+d[aoe]\s+)?"
                 rf"{_NET_NOUN}\b", folded) \
            or re.search(r"\b(?:faz|faca|fazer)\s+(?:a\s+|o\s+)?(?:internet|rede|wi-?fi)\s+funcionar\b", folded):
        return Action("net_fix")
    if (_NEGATED_FAILURE.search(folded) and _NET_OR_SITE.search(folded)) or _NO_INTERNET.search(folded):
        sites = _sites_mentioned(step, folded)
        return Action("net_troubleshoot", {"sites": sites} if sites else {})
    return None


_WIFI_LOGIN = re.compile(
    r"\b(?:faz|faca|fazer|efetua|efetue)\s+(?:o\s+)?login\b.*\b(?:wi-?fi|rede|internet|portal)\b"
    r"|\b(?:loga|logar|logue|autentica|autentique|autenticar)\b.*\b(?:wi-?fi|rede|internet)\b"
    r"|\b(?:pagina|tela|portal)\s+de\s+(?:login|acesso|autenticacao)\s+d[aoe]\s+(?:wi-?fi|rede|internet)\b"
    r"|\blogin\s+(?:no|na|do|da)\s+(?:wi-?fi|rede|internet)\b")
_TEXT_LEADS = re.compile(r"^(?:digita|digite|escreve|escreva|preenche|preencha|busca|busque|pesquisa|pesquise|"
                         r"procura|procure|type|search|write)\b")


# "faz login no wifi": abre a página de login da rede (portal) para a pessoa entrar.
def wifi_login(step: str, folded: str) -> Action | None:
    """Wi-Fi com página de login (portal): 'faz login no wifi [para abrir site.com]'."""
    if _TEXT_LEADS.match(folded) or not _WIFI_LOGIN.search(folded):
        return None
    url = find_url(step)
    return Action("net_portal_login", {"site": re.sub(r"^https?://", "", url).split("/")[0]} if url else {})


# Handler de rede: status, IP, ping, velocidade, Wi-Fi, boost, diagnóstico...
def network(step: str, folded: str) -> Action | None:
    if re.search(r"\b(?:reverte|reverta|reverter|desfaz|desfaca|desfazer)\s+tudo\b", folded):
        return Action("revert_all")
    if re.search(r"\bo\s+que\s+(?:o\s+tony\s+|voce\s+)?(?:ativou|mudou|alterou|configurou)\b"
                 r"|\b(?:mostra|lista)\s+(?:o\s+que\s+(?:foi|esta)\s+ativado|as\s+ativacoes)\b", folded):
        return Action("list_activated")
    repair = _network_repair(step, folded)
    if repair:
        return repair
    net_words = r"\b(?:rede|internet|wi-?fi|wlan|conexao|sinal|ethernet|cabo)\b"
    if re.search(r"\b(?:reverte|reverta|reverter|desfaz|desfaca|desfazer|desativa|desative|remove|remova|tira|tire|"
                 r"cancela|cancele|volta|volte)\b", folded) and (re.search(r"\bboost\b|otimiza", folded)
                                                                or re.search(r"\b(?:rede|internet)\s+(?:ao|pro)\s+normal", folded)):
        return Action("net_revert")
    if re.search(r"\b(?:reverte|reverta|reverter|desfaz|desfaca|desfazer|desativa|desative)\s+(?:a\s+)?"
                 r"(?:aceleracao|boost|turbo)\s+d[oa]s?\s+(?:downloads?|instalac)", folded):
        return Action("downloads_revert")
    if re.search(r"\b(?:acelera|acelere|acelerar|turbina|turbine|melhora|melhore)\s+(?:os\s+|as\s+)?"
                 r"(?:downloads?|instalac(?:ao|oes)|espelhos|mirrors|atualizac(?:ao|oes))\b"
                 r"|\b(?:espelhos|mirrors)\s+mais\s+rapidos\b", folded):
        return Action("net_mirrors")
    if re.search(r"\bboost\b|\bturbin|\b(?:otimiza|otimize|otimizar|acelera|acelere|acelerar|melhora|melhore|melhorar|"
                 r"aumenta|aumente|aumentar|potencializa)\b", folded) and re.search(net_words, folded):
        medium = ("ambos" if re.search(r"\b(?:os\s+dois|ambos|cabo\s+e\s+wi-?fi|wi-?fi\s+e\s+cabo)\b", folded)
                  else "cabo" if re.search(r"\b(?:cabo|ethernet|cabead[oa])\b", folded)
                  else "wifi" if re.search(r"\b(?:wi-?fi|wlan|wireless|sem\s+fio)\b", folded) else None)
        return Action("net_boost", {"medium": medium} if medium else {})
    if re.search(r"\b(?:diagnostica|diagnostique|diagnosticar|diagnostico|analisa|analise|analisar)\b", folded) \
            and re.search(net_words, folded) or re.search(r"\bcomo\s+(?:esta|ta)\s+o\s+sinal\b", folded):
        return Action("net_diagnose")
    if re.search(r"velocidade|speed", folded) and re.search(r"\b(?:no\s+site|fast(?:\.com)?|pelo\s+site|navegador)\b", folded):
        return Action("site_speed")
    if re.search(r"\b(?:teste?|testa|velocidade)\s+(?:de\s+|da\s+)?(?:velocidade|internet|conexao)\b|\bspeed\s*test\b", folded) \
            and re.search(r"velocidade|speed", folded):
        return Action("net_speed")
    if re.search(r"\b(?:meu|qual\s+(?:e\s+)?o\s+(?:meu\s+)?)\s*ip\b|\bip\s+(?:publico|local|do\s+pc)\b|\bendereco\s+ip\b", folded):
        return Action("net_status")
    if re.search(r"\b(?:internet|conexao|rede)\b.*\b(?:funcionando|ok|caiu|esta\s+on|ta\s+on|online|status)\b"
                 r"|\b(?:testa|teste|verifica|verifique|checa|cheque)\s+(?:a\s+)?(?:internet|conexao|rede)\b"
                 r"|\b(?:tem|to\s+com|estou\s+com|ta\s+com)\s+internet\b|\bstatus\s+da\s+rede\b", folded):
        return Action("net_status")
    m = re.match(r"^(?:pinga|pingue|ping|pingar)\s+(?:o\s+|a\s+|no\s+|na\s+|em\s+)?", folded)
    if m:
        return Action("ping", {"host": clean_arg(step[m.end():])})
    m = re.search(r"\b(?:o\s+site\s+|o\s+)?(\S+\.\S+)\s+(?:esta|ta|tá)\s+(?:no\s+ar|fora\s+do\s+ar|online|offline|funcionando|caido)",
                  folded)
    if m or re.match(r"^(?:verifica|verifique|checa|cheque|testa|teste)\s+(?:se\s+)?(?:o\s+)?site\s+", folded):
        url = find_url(step) or (clean_arg(step[m.start(1):m.end(1)]) if m else None)
        if url:
            return Action("site_check", {"url": url})
    m = re.match(r"^(?:dns\s+(?:de|do|da)?|resolve|resolva|qual\s+o\s+ip\s+(?:de|do|da))\s+", folded)
    if m:
        return Action("dns_lookup", {"host": clean_arg(step[m.end():])})
    if re.search(r"\b(?:redes?\s+wi-?fi|wi-?fis?)\b", folded) and re.search(
            r"\b(?:lista|liste|mostra|mostre|quais|ver|escaneia|procura)\b|disponive", folded):
        return Action("wifi_list")
    m = re.match(r"^(?:conecta|conecte|conectar|liga|ligue)\s+(?:no|na|ao|a)\s+(?:rede\s+)?(?:wi-?fi\s+)?", folded)
    if m and re.search(r"wi-?fi|rede", folded):
        quoted = all_quoted(step[m.end():])
        pw = re.search(r"\s+(?:com\s+(?:a\s+)?senha|senha)\s+", folded[m.end():])
        if quoted:
            ssid = quoted[0]
            password = quoted[1] if len(quoted) > 1 else (clean_arg(step[m.end() + pw.end():]) if pw else None)
        else:
            ssid = clean_arg(step[m.end(): m.end() + pw.start()] if pw else step[m.end():])
            password = clean_arg(step[m.end() + pw.end():]) if pw else None
        return Action("wifi_connect", {"ssid": ssid, "password": password})
    if re.search(r"\b(?:dispositivos|aparelhos|quem\s+esta)\b.*\b(?:rede|wi-?fi|conectados?)\b", folded):
        return Action("net_devices")
    if re.search(r"\bportas?\s+(?:abertas|em\s+uso|escutando)\b", folded):
        return Action("open_ports")
    return None


# ---------------------------------------------------------------- web extra
# Handler de web extra: baixar, salvar página, selecionar opção, enviar arquivo, abas.
def web_extra(step: str, folded: str) -> Action | None:
    m = re.match(r"^(?:baixa|baixe|baixar|download|faz\s+(?:o\s+)?download\s+d[eo]a?)\s+(?:o\s+|a\s+)?"
                 r"(?:arquivo\s+|link\s+)?", folded)
    if m:
        url = find_url(step)
        folder = re.search(r"\s+(?:na|no|para|pra)\s+(?:a\s+)?pasta\s+(.+)$", folded)
        target = url or clean_arg(step[m.end(): m.end() + (folder.start() - m.end()) if folder else None]
                                  if folder else step[m.end():])
        target = re.sub(r"^(?:clicando\s+em|do\s+botao|do\s+link)\s+", "", target, flags=re.I)
        return Action("download", {"target": target, "folder": clean_arg(step[folder.start(1):]) if folder else None})
    m = re.match(r"^(?:salva|salve|salvar|exporta|exporte|imprime|imprima)\s+(?:a\s+|esta\s+|essa\s+)?(?:pagina|site)", folded)
    if m:
        fmt = "mhtml" if re.search(r"\b(?:mhtml|html|completa|offline)\b", folded) else "pdf"
        name = all_quoted(step)
        return Action("save_page", {"format": fmt, "name": name[0] if name else None})
    m = re.match(r"^(?:seleciona|selecione|selecionar|escolhe|escolha|escolher|select)\s+(?:a\s+opcao\s+|o\s+item\s+)?", folded)
    if m:
        rest = step[m.end():]
        field = re.search(r"\s+(?:no|na|em)\s+(?:campo|lista|menu)\s+", fold(rest))
        option = rest[: field.start()] if field else rest
        return Action("select_option", {"option": clean_arg(option),
                                        "field": clean_arg(rest[field.end():]) if field else None})
    m = re.match(r"^(?:envia|envie|enviar|anexa|anexe|anexar|sobe|suba|upload|faz\s+upload\s+d[oa])\s+"
                 r"(?:o\s+|a\s+)?(?:arquivo\s+)", folded)
    if m:
        return Action("upload", {"path": clean_arg(step[m.end():])})
    m = re.match(r"^(?:passa|passe|coloca|coloque|poe)\s+o\s+mouse\s+(?:em\s+cima\s+)?(?:em|no|na|sobre)\s+|^hover\s+", folded)
    if m:
        return Action("hover", {"text": clean_arg(step[m.end():])})
    if re.match(r"^(?:lista|liste|mostra|mostre|quais)\s+(?:sao\s+)?(?:as\s+)?(?:abas|guias|tabs)\b", folded):
        return Action("list_tabs")
    m = re.match(r"^(?:vai|va|muda|mude|troca|troque|alterna|alterne)\s+(?:para|pra|de)\s+(?:a\s+)?(?:aba|guia|tab)\s+"
                 r"(\d+|ultima|primeira)|^(?:vai|va|muda|mude|troca|troque)\s+(?:para|pra)\s+a\s+(ultima|primeira)\s+(?:aba|guia|tab)",
                 folded)
    if m:
        word = m.group(1) or m.group(2)
        n = {"ultima": -1, "primeira": 1}.get(word)
        return Action("switch_tab", {"n": n if n is not None else int(word)})
    return None
