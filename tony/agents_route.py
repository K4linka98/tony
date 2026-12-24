"""Roteador da equipe de agentes: lê o pedido e decide QUAIS equipes acordar, e em que ordem.

COMO LER ESTE ARQUIVO (para aprender):
Cada equipe tem uma lista de palavras-gatilho (regex). Procuramos todas no pedido e
ordenamos pela POSIÇÃO em que aparecem: "programa um script e depois testa" -> programar,
revisar. Regras extras:
- programar sempre é seguido de revisar (os agentes conferem o código que escreveram);
- se nenhuma equipe casar, o pedido vai para o "controlar" (age no PC com frases do Tony).
"""

from __future__ import annotations

import re
from typing import Any

from tony.textutil import fold

# Gatilhos de cada equipe (texto já "achatado": minúsculo e sem acento).
TRIGGERS: dict[str, str] = {
    "limpar": r"\b(?:limpa|limpe|limpar|limpeza|lixo|lixos|faxina|sujeira|restos?)\b",
    "logs": r"\b(?:logs?|registros?|journal)\b",
    "corrigir": r"\b(?:erros?|corrige|corrija|corrigir|conserta|conserte|consertar|bugs?|falhas?|quebrou|"
                r"quebrado|arruma|arrume)\b",
    "revisar": r"\b(?:revisa|revise|revisar|revisao|testa|teste|testes|testar|confere|confira|valida|valide)\b",
    # "programa" só vale como VERBO ("programa um script"): em "instala o programa vlc" é substantivo.
    "programar": r"\b(?:(?<!\bo )(?<!\bum )(?<!\bdo )(?<!\bno )(?<!\besse )programa|programe|programar|codigo|codigos|script|scripts|funcao|"
                 r"(?:cria|crie|criar|faz|faca|fazer|escreve|escreva)\s+(?:um|uma|o|a)?\s*"
                 r"(?:projeto|app|aplicativo|programa|site|pagina|bot|jogo|api|classe|funcao|script))\b",
    "pesquisar": r"\b(?:pesquisa|pesquise|pesquisar|busca|busque|buscar|procura|procure|procurar|acha|ache|"
                 r"baixa|baixe|baixar|download|instala|instale|instalar|install)\b",
}
# Sub-tarefa da pesquisa: instalar, baixar ou só buscar.
_INSTALL_RE = re.compile(r"\b(?:instala|instale|instalar|install)\b")
_DOWNLOAD_RE = re.compile(r"\b(?:baixa|baixe|baixar|download)\b")
_URL_RE = re.compile(r"https?://\S+")
# Palavras que não fazem parte do assunto ("pesquisa SOBRE o python" -> "python").
_STOP = re.compile(
    r"\b(?:agentes?|equipe|por favor|pra mim|para mim|pesquisa|pesquise|pesquisar|busca|busque|buscar|procura|"
    r"procure|procurar|acha|ache|baixa|baixe|baixar|download|instala|instale|instalar|install|sobre|na internet|"
    r"no google|o|a|os|as|um|uma|de|do|da|e|depois|programa|o programa)\b", re.I)


# ---------------------------------------------------------------- frases que chamam a equipe
# Apelidos das equipes nas frases ("desliga os agentes de limpeza" -> limpar).
TEAM_ALIASES = {
    "programar": "programar", "programacao": "programar", "codigo": "programar",
    "pesquisar": "pesquisar", "pesquisa": "pesquisar", "busca": "pesquisar", "download": "pesquisar",
    "downloads": "pesquisar", "instalacao": "pesquisar", "revisar": "revisar", "revisao": "revisar",
    "teste": "revisar", "testes": "revisar", "corrigir": "corrigir", "erros": "corrigir", "erro": "corrigir",
    "correcao": "corrigir", "correcoes": "corrigir", "logs": "logs", "log": "logs", "limpar": "limpar",
    "limpeza": "limpar", "lixo": "limpar", "controlar": "controlar", "controle": "controlar", "pc": "controlar",
}
_ON = r"liga|ligue|ligar|ativa|ative|ativar|habilita|habilite|habilitar|acorda|acorde"
_OFF = r"desliga|desligue|desligar|desativa|desative|desativar|desabilita|desabilite|desabilitar"
_TOGGLE_RE = re.compile(
    rf"^(?:({_ON})|({_OFF}))\s+(?:a\s+|os\s+|as\s+)?(?:equipe\s+de\s+)?agentes(?:\s+(?:de|da|do|dos|das)\s+(\w+))?\s*$")
_TOGGLE_AFTER_RE = re.compile(rf"^(?:agentes|equipe)\s+(?:({_ON})|({_OFF}))(?:\s+(?:os\s+de\s+|a\s+de\s+)?(\w+))?\s*$")
_STATUS_RE = re.compile(r"^(?:(?:agentes|equipe(?:\s+de\s+agentes)?)(?:\s+status)?|(?:lista|mostra|quais|ver)\s+"
                        r"(?:sao\s+)?(?:os\s+)?agentes|status\s+dos\s+agentes)\s*[?.!]*$")
_REQUEST_RE = re.compile(r"^(?:(?:agentes?|equipe(?:\s+de\s+agentes)?)\s*[,:]?\s+|(?:pede|peca|manda|usa|use|chama)\s+"
                         r"(?:pros|para\s+os|aos|os|a)\s+(?:equipe\s+de\s+)?agentes\s+(?:para\s+|pra\s+)?)(?=\S)")


def is_agents_phrase(text: str) -> bool:
    """A frase é para a equipe de agentes? (aí o Tony NÃO divide a frase em passos)."""
    folded = fold(text).strip()
    return bool(_REQUEST_RE.match(folded) or _STATUS_RE.match(folded) or _TOGGLE_RE.match(folded)
                or _TOGGLE_AFTER_RE.match(folded))


def parse_agents(step: str, folded: str) -> Any:
    """Handler do parser: frases da equipe -> Action('agents' | 'agents_status' | 'agents_toggle')."""
    from tony.actions import Action

    folded = folded.strip()
    for regex in (_TOGGLE_RE, _TOGGLE_AFTER_RE):
        match = regex.match(folded)
        if match:
            team = TEAM_ALIASES.get(match.group(3) or "", None)
            if match.group(3) and team is None:
                return None
            return Action("agents_toggle", {"on": bool(match.group(1)), "team": team})
    if _STATUS_RE.match(folded):
        return Action("agents_status")
    match = _REQUEST_RE.match(folded)
    if match:
        return Action("agents", {"request": step[match.end():].strip()})
    return None


def route(request: str) -> list[dict[str, Any]]:
    """Pedido -> lista ordenada de passos [{'equipe': ..., + detalhes}]."""
    folded = fold(request)
    found: list[tuple[int, str]] = []
    for team, pattern in TRIGGERS.items():
        match = re.search(pattern, folded)
        if match:
            found.append((match.start(), team))
    teams = [team for _, team in sorted(found)]
    # "corrige os erros do log" é corrigir; "vê os logs" é logs — se os dois casarem, fica a ordem da frase.
    if "programar" in teams and "revisar" not in teams:
        teams.insert(teams.index("programar") + 1, "revisar")
    if not teams:
        teams = ["controlar"]
    return [_details(team, request, folded) for team in teams]


def _details(team: str, request: str, folded: str) -> dict[str, Any]:
    step: dict[str, Any] = {"equipe": team}
    path = _path_in(request)
    if path:
        step["pasta"] = path
    if team == "pesquisar":
        url = _URL_RE.search(request)
        if _INSTALL_RE.search(folded):
            step["modo"], step["alvo"] = "instalar", _subject(request)
        elif _DOWNLOAD_RE.search(folded):
            step["modo"], step["alvo"] = "baixar", url.group(0) if url else _subject(request)
        else:
            step["modo"], step["alvo"] = "buscar", _subject(request)
    elif team == "controlar":
        step["frase"] = re.sub(r"^\s*(?:agentes?|equipe)\s*[,:]?\s*", "", request, flags=re.I)
    return step


def _subject(request: str) -> str:
    """O assunto do pedido, sem verbos e palavras de ligação: 'pesquisa sobre o python' -> 'python'."""
    text = _URL_RE.sub(" ", request)
    first_clause = re.split(r"\s+e\s+(?:depois\s+)?(?=\w+[ae]\b)", text, maxsplit=1)[0]
    words = [w for w in re.split(r"\s+", first_clause) if w and not _STOP.fullmatch(fold(w).strip(",.:;!?"))]
    return " ".join(words).strip(" ,.:;!?\"'") or request.strip()


def _path_in(request: str) -> str | None:
    """Acha um caminho de pasta no pedido ('revisa ~/proj'); com espaços, precisa de aspas."""
    quoted = re.search(r"[\"']((?:~|/|[A-Za-z]:\\)[^\"']+)[\"']", request)
    if quoted:
        return quoted.group(1)
    bare = re.search(r"(?:^|\s)((?:~|/|[A-Za-z]:\\)\S+)", request)
    return bare.group(1).rstrip(".,;") if bare else None
