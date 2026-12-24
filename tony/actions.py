"""Tipo Action e utilitários de recorte de argumentos usados por todos os parsers.

COMO LER ESTE ARQUIVO (para aprender):
O Tony funciona em duas etapas. Primeiro um "parser" lê a sua frase em português
e a transforma num objeto `Action` (uma INTENÇÃO: "o que você quer"). Depois o
"engine" pega esse `Action` e executa de verdade (aperta tecla, abre programa...).
Este arquivo define esse objeto `Action` e algumas funções-ajudantes que todos os
parsers usam para "limpar" os pedaços da frase. É um dos arquivos mais importantes,
porque TUDO no Tony vira um `Action`.
"""

# `from __future__ import annotations` faz o Python tratar as anotações de tipo
# (ex.: `int | None`) como texto, sem avaliá-las na hora. Isso evita erros de ordem
# de importação e deixa escrever tipos modernos mesmo em versões mais antigas.
from __future__ import annotations

import re  # "regular expressions": busca de padrões em texto (ex.: achar um verbo no começo da frase).
from dataclasses import dataclass, field  # dataclass: cria uma classe de dados sem escrever __init__ à mão.
from typing import Any  # Any = "qualquer tipo"; usado quando o valor pode ser de vários tipos.

# Duas funções do nosso módulo de texto:
#   first_quoted: pega o primeiro trecho entre aspas de uma frase (ex.: clica em "Jogar" -> Jogar).
#   fold: "achata" o texto -> minúsculo e sem acento (youtube == YouTube == Yóutúbe), para comparar fácil.
from tony.textutil import first_quoted, fold

# Lista de extensões de arquivo que o Tony reconhece. Serve para decidir se um pedaço
# de frase "parece um arquivo" (ex.: "abre foto.png" -> png está aqui, então é arquivo).
# É uma TUPLA (entre parênteses): como uma lista, mas imutável (não dá para mudar depois).
FILE_EXTENSIONS = (
    "txt", "pdf", "doc", "docx", "xls", "xlsx", "csv", "ppt", "pptx", "odt", "ods", "md", "json", "xml",
    "png", "jpg", "jpeg", "gif", "webp", "svg", "mp3", "mp4", "mkv", "avi", "wav", "flac", "zip", "rar",
    "7z", "gz", "tar", "iso", "py", "js", "ts", "html", "css", "sh", "exe", "deb", "rpm", "apk", "log",
)

# Pedaço de regex reaproveitável que casa um artigo opcional no começo ("o ", "a ", "um "...).
# O `r"..."` é uma "raw string": o `\s` (espaço) não é interpretado pelo Python, e sim pela regex.
# `(?:...)` é um grupo que NÃO guarda o que casou; `?` no fim faz o artigo ser opcional.
ARTICLES = r"(?:(?:o|a|os|as|um|uma|uns|umas)\s+)?"


# @dataclass transforma a classe abaixo numa "classe de dados": o Python cria sozinho
# o construtor, a comparação (==) e o texto de depuração. `frozen=True` deixa o objeto
# IMUTÁVEL (depois de criado, não dá para trocar os campos) — isso evita bugs, porque
# ninguém altera um Action por engano no meio do caminho.
@dataclass(frozen=True)
class Action:
    kind: str  # O NOME da intenção (ex.: "game_act", "open_app", "screenshot"). O engine usa isso para saber o que fazer.
    # `params`: um dicionário com os detalhes da ação (ex.: {"control": "pular", "times": 3}).
    # `field(default_factory=dict)` diz: "se ninguém passar params, comece com um dicionário vazio {}".
    # Usa-se default_factory (e não `= {}`) porque um {} fixo seria compartilhado entre todos os
    # objetos — uma armadilha clássica do Python. Assim cada Action ganha o SEU próprio dicionário.
    params: dict[str, Any] = field(default_factory=dict)
    source: str = ""  # A frase original que gerou esta ação (útil para mensagens e depuração). Padrão: texto vazio.


def lead(folded: str, verbs: str, tail: str = "") -> int | None:
    """Se a frase começa com um dos verbos, retorna o índice logo após verbo+artigo.

    Exemplo: lead("abre o youtube", "abre|abra") devolve 7 (a posição onde começa "youtube"),
    então quem chamou pode pegar o resto da frase a partir dali. Se a frase NÃO começa com o
    verbo, devolve None. O tipo de retorno `int | None` quer dizer "um número OU nada".

    Parâmetros:
      folded  -> a frase já "achatada" (minúscula, sem acento).
      verbs   -> os verbos aceitos, separados por | (ex.: "abre|abra|abrir").
      tail    -> um complemento opcional de regex depois do verbo (quase sempre vazio).
    """
    # Monta o padrão: (verbos) + limite de palavra \b + tail + espaços + artigo opcional.
    # `rf"..."` é raw string + f-string juntas: raw por causa da regex, f para inserir {verbs}/{tail}.
    match = re.match(rf"(?:{verbs})\b{tail}\s*{ARTICLES}", folded)
    # `match.end()` é a posição logo depois do trecho que casou. Se não casou, `match` é None
    # e devolvemos None. Esta é a forma curta do if/else: "valor_se_sim if condição else valor_se_não".
    return match.end() if match else None


def clean_arg(text: str) -> str:
    """Limpa um argumento: prefere o que estiver entre aspas; senão, tira pontuação das pontas.

    Exemplo: clean_arg('"Meu Arquivo".') -> 'Meu Arquivo'  (pegou o que estava entre aspas)
             clean_arg('  youtube! ')     -> 'youtube'      (tirou espaços e pontuação)
    """
    quoted = first_quoted(text)  # tenta achar algo entre aspas.
    # Se achou algo entre aspas (não é None), usa isso. Senão, tira das pontas espaços, aspas e pontuação.
    # `.strip(caracteres)` remove do INÍCIO e do FIM qualquer um dos caracteres listados.
    return quoted if quoted is not None else text.strip(" \"'“”.,!?")


def looks_like_path(text: str) -> bool:
    """Diz (True/False) se o texto parece um caminho de arquivo/pasta ou um nome de arquivo.

    Serve para o Tony distinguir "abre /home/foto.png" (um arquivo) de "abre o youtube" (um site/app).
    """
    candidate = clean_arg(text)  # primeiro limpa o texto (tira aspas/pontuação).
    # Caso 1: começa como um caminho? `~` (pasta do usuário), `/` (raiz), `./` ou `../` (relativo),
    # `C:\` (Windows) ou `\\` (rede). Se sim, já é um caminho.
    if re.match(r"^(?:~|/|\./|\.\./|[a-zA-Z]:[\\/]|\\\\)", candidate):
        return True
    # Caso 2: termina com uma extensão conhecida? Ex.: "relatorio.pdf".
    # `'|'.join(FILE_EXTENSIONS)` junta a tupla com "|" no meio: "txt|pdf|doc|...", virando opções da regex.
    # `bool(...)` transforma o resultado do re.search (um match ou None) em True/False.
    return bool(re.search(rf"\.(?:{'|'.join(FILE_EXTENSIONS)})$", fold(candidate)))
