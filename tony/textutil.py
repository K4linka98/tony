"""Utilitários de texto para o parser: normalização, aspas, divisão em passos, teclas.

A normalização (`fold`) preserva o tamanho do texto: cada caractere vira
exatamente um caractere. Assim um índice encontrado no texto normalizado
serve para recortar o texto original (mantendo maiúsculas e acentos do que
vai ser digitado ou buscado).
"""

from __future__ import annotations

import re
import unicodedata

# Acha texto entre aspas de vários tipos ("...", “...”, «...», '...'). Cada tipo é um grupo ( ) na regex.
QUOTE_RE = re.compile(r'"([^"]*)"|“([^”]*)”|«([^»]*)»|(?<!\w)\'([^\']+)\'(?!\w)|‘([^’]*)’')

# Verbos que iniciam um novo passo quando aparecem depois de " e " ou ",".
# Verbos que podem começar um passo novo: ajudam a cortar "abre X e busca Y" em dois passos.
STEP_VERBS = (
    "abre|abra|abrir|abri|acessa|acesse|acessar|entra|entre|vai|va|navega|navegue|inicia|inicie|"
    "busca|busque|buscar|pesquisa|pesquise|pesquisar|procura|procure|procurar|"
    "toca|toque|tocar|coloca|coloque|bota|bote|poe|ponha|assiste|assista|assistir|"
    "clica|clique|clicar|aperta|aperte|apertar|pressiona|pressione|pressionar|"
    "digita|digite|digitar|escreve|escreva|escrever|preenche|preencha|"
    "executa|execute|executar|roda|rode|rodar|"
    "rola|role|rolar|desce|desca|sobe|suba|"
    "espera|espere|esperar|aguarda|aguarde|aguardar|"
    "le|leia|ler|mostra|mostre|extrai|extraia|pega|pegue|tira|printa|"
    "lista|liste|listar|cria|crie|criar|salva|salve|"
    "fecha|feche|fechar|volta|volte|voltar|avanca|recarrega|recarregue|atualiza|atualize|"
    "foca|foque|ativa|ative|alterna|muda|move|mova|"
    "baixa|baixe|baixar|seleciona|selecione|escolhe|escolha|envia|envie|anexa|anexe|passa|passe|"
    "copia|copie|renomeia|renomeie|apaga|apague|deleta|delete|exclui|exclua|compacta|compacte|"
    "descompacta|descompacte|pinga|testa|teste|verifica|verifique|conecta|conecte|troca|troque|manda|mande|"
    "aumenta|aumente|abaixa|abaixe|diminui|diminua|muta|silencia|encerra|encerre|"
    "pula|pule|anda|ande|caminha|caminhe|corre|corra|agacha|agache|minera|minere|quebra|quebre|cava|cave|"
    "ataca|ataque|olha|olhe|vira|vire|come|coma|solta|solte|joga|jogue|pausa|"
    "open|go|search|play|click|press|type|write|run|scroll|wait|read|show|close|back|reload"
)

# Separadores de passos: ";", quebra de linha, "e depois", "e então"...
_SEPARATOR_RE = re.compile(
    r"\s*(?:;|\n)\s*"
    r"|,?\s+e\s+(?:depois|entao|em\s+seguida)(?:\s+disso)?\s+"
    r"|,?\s+(?:depois|em\s+seguida|entao|and\s+then|then)\s+"
    rf"|,?\s+e\s+(?=(?:{STEP_VERBS})\b)"
    rf"|,?\s+and\s+(?=(?:{STEP_VERBS})\b)"
    rf"|,\s*(?=(?:{STEP_VERBS})\b)"
)

# Palavras de enchimento no começo ("por favor", "você pode") que não mudam o pedido.
_FILLER_RE = re.compile(
    r"^(?:/?tony\b[,:]?\s*"
    r"|por\s+favor[,]?\s+|por\s+gentileza[,]?\s+|pfv[,]?\s+|please[,]?\s+"
    r"|(?:voce\s+|vc\s+)?(?:pode|poderia|consegue|conseguiria)\s+"
    r"|(?:can|could)\s+you\s+"
    r"|(?:eu\s+)?quero\s+(?:que\s+(?:voce\s+|vc\s+)?)?"
    r"|(?:eu\s+)?gostaria\s+(?:que\s+(?:voce\s+|vc\s+)?|de\s+)?"
    r"|preciso\s+(?:que\s+(?:voce\s+|vc\s+)?)?"
    r"|me\s+(?=(?:mostra|mostre|diz|diga|fala|fale|le|leia)\b)"
    r"|agora\s+|entao\s+|e\s+)+"
)
_TRAILING_RE = re.compile(r"(?:[,\s]+(?:por\s+favor|pfv|pra\s+mim|para\s+mim|please))*[\s.!?]*$")


def _fold_char(char: str) -> str:
    base = unicodedata.normalize("NFD", char)[0]
    lowered = base.lower()
    return lowered if len(lowered) == 1 else base


# Minúsculas e sem acento SEM mudar o tamanho do texto: assim a posição achada no texto dobrado
# vale também no texto original (o parser recorta argumentos do original para manter os acentos).
def fold(text: str) -> str:
    """Minúsculas e sem acento, com o MESMO tamanho do texto original."""
    return "".join(_fold_char(c) for c in text)


# Primeiro trecho entre aspas, ou None.
def first_quoted(text: str) -> str | None:
    match = QUOTE_RE.search(text)
    if not match:
        return None
    return next(g for g in match.groups() if g is not None)


def all_quoted(text: str) -> list[str]:
    return [next(g for g in m.groups() if g is not None) for m in QUOTE_RE.finditer(text)]


# Esconde o conteúdo das aspas: um "e" DENTRO de aspas não pode dividir a frase em dois passos.
def _mask_quotes(text: str) -> str:
    """Troca o conteúdo entre aspas por '#', para que separadores dentro de aspas sejam ignorados."""

    def repl(match: re.Match[str]) -> str:
        start, end = match.span()
        return text[start] + "#" * (end - start - 2) + text[end - 1]

    return QUOTE_RE.sub(repl, text)


# Divide a frase em passos usando os separadores (ignorando o que está entre aspas).
def split_steps(text: str) -> list[str]:
    """Divide uma frase em passos: 'abre o youtube e toca lofi' -> 2 passos."""
    masked = _mask_quotes(fold(text))
    steps: list[str] = []
    cursor = 0
    for match in _SEPARATOR_RE.finditer(masked):
        steps.append(text[cursor : match.start()])
        cursor = match.end()
    steps.append(text[cursor:])
    return [s.strip() for s in steps if s.strip(" ,.;!?\n\t")]


# Tira "por favor", "pra mim"... do começo e do fim do passo.
def strip_fillers(step: str) -> str:
    """Remove 'por favor', '/tony', 'você pode', 'pra mim'... preservando o resto."""
    folded = fold(step)
    match = _FILLER_RE.match(folded)
    start = match.end() if match else 0
    trailing = _TRAILING_RE.search(folded, start)
    end = trailing.start() if trailing else len(step)
    return step[start:end].strip()


# ---------------------------------------------------------------- teclas
# Nomes falados de teclas -> nome padrão ("controle" -> "ctrl", "enter"/"entra" -> "enter").
KEY_ALIASES = {
    "ctrl": "ctrl", "control": "ctrl", "controle": "ctrl", "contrl": "ctrl",
    "alt": "alt", "altgr": "altgr", "shift": "shift",
    "super": "super", "win": "super", "windows": "super", "meta": "super",
    "cmd": "command", "command": "command",
    "enter": "enter", "return": "enter", "tab": "tab",
    "esc": "escape", "escape": "escape",
    "espaco": "space", "space": "space", "barra": "space",
    "backspace": "backspace", "delete": "delete", "del": "delete",
    "cima": "up", "up": "up", "baixo": "down", "down": "down",
    "esquerda": "left", "left": "left", "direita": "right", "right": "right",
    "home": "home", "inicio": "home", "end": "end", "fim": "end",
    "pageup": "pageup", "pagedown": "pagedown",
    **{f"f{i}": f"f{i}" for i in range(1, 13)},
}
_KEY_FILLER = {"a", "o", "as", "os", "tecla", "teclas", "seta", "para", "pra", "de", "um", "uma", "e", "no", "na", "atalho"}


# "ctrl+shift+t" -> ['ctrl', 'shift', 't']. Se alguma palavra não for tecla, devolve [] (não era um atalho).
def parse_keys(text: str) -> list[str]:
    """'ctrl+shift+t' / 'alt tab' / 'enter' -> ['ctrl','shift','t']. Lista vazia se não for tecla."""
    tokens = [t for t in re.split(r"[\s+]+", fold(text).strip()) if t and t not in _KEY_FILLER]
    keys: list[str] = []
    for token in tokens:
        if token in KEY_ALIASES:
            keys.append(KEY_ALIASES[token])
        elif len(token) == 1 and token.isalnum():
            keys.append(token)
        else:
            return []
    return keys


# Palavras de ordem -> número ("primeiro" -> 1), usadas em "clica no segundo resultado".
ORDINALS = {
    "primeiro": 1, "primeira": 1, "1o": 1, "1a": 1, "1": 1, "first": 1,
    "segundo": 2, "segunda": 2, "2o": 2, "2a": 2, "2": 2, "second": 2,
    "terceiro": 3, "terceira": 3, "3o": 3, "3a": 3, "3": 3, "third": 3,
    "quarto": 4, "quarta": 4, "4o": 4, "4": 4,
    "quinto": 5, "quinta": 5, "5o": 5, "5": 5,
    "ultimo": -1, "ultima": -1, "last": -1,
}


# "5 segundos" -> 5, "2 min" -> 120. Sem número na frase, usa o padrão.
def parse_duration_seconds(text: str, default: float) -> float:
    """'5 segundos' -> 5, '2 min' -> 120, '500ms' -> 0.5."""
    match = re.search(r"(\d+(?:[.,]\d+)?)\s*(ms|milissegundos?|s|seg|segundos?|min|minutos?|h|horas?)?\b", fold(text))
    if not match:
        return default
    value = float(match.group(1).replace(",", "."))
    unit = match.group(2) or "s"
    if unit.startswith("ms") or unit.startswith("mili"):
        return value / 1000
    if unit.startswith("min"):
        return value * 60
    if unit.startswith("h"):
        return value * 3600
    return value
