"""Sites conhecidos: nome falado -> página inicial e URL de busca."""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass
from urllib.parse import quote, quote_plus

from tony.textutil import fold


# dataclass cria a classe com __init__ automático; frozen=True = imutável (não dá para mudar depois de criado).
@dataclass(frozen=True)
class Site:
    key: str
    home: str
    search: str | None  # {q}=a+b  {p}=a%20b  {dash}=a-b ; None = busca via Google
    aliases: tuple[str, ...]

    # Monta a URL de busca trocando {q}/{p}/{dash} pela pesquisa codificada (espaços viram + ou %20 ou -).
    def search_url(self, query: str) -> str:
        host = self.home.split("//", 1)[1]
        template = self.search or "https://www.google.com/search?q={q}+site:" + host
        return (
            template.replace("{q}", quote_plus(query))
            .replace("{p}", quote(query))
            .replace("{dash}", quote(query.replace(" ", "-")))
        )


# A tabela de sites conhecidos. Para ensinar um site novo ao Tony, adicione uma linha aqui.
SITES: tuple[Site, ...] = (
    Site("google", "https://www.google.com", "https://www.google.com/search?q={q}", ("google",)),
    Site("youtube", "https://www.youtube.com", "https://www.youtube.com/results?search_query={q}", ("youtube", "yt")),
    Site("mercadolivre", "https://www.mercadolivre.com.br", "https://lista.mercadolivre.com.br/{dash}",
         ("mercado livre", "mercadolivre", "ml")),
    Site("github", "https://github.com", "https://github.com/search?q={q}", ("github",)),
    Site("amazon", "https://www.amazon.com.br", "https://www.amazon.com.br/s?k={q}", ("amazon",)),
    Site("shopee", "https://shopee.com.br", "https://shopee.com.br/search?keyword={q}", ("shopee",)),
    Site("wikipedia", "https://pt.wikipedia.org", "https://pt.wikipedia.org/w/index.php?search={q}",
         ("wikipedia", "wiki")),
    Site("bing", "https://www.bing.com", "https://www.bing.com/search?q={q}", ("bing",)),
    Site("duckduckgo", "https://duckduckgo.com", "https://duckduckgo.com/?q={q}", ("duckduckgo", "duck duck go")),
    Site("spotify", "https://open.spotify.com", "https://open.spotify.com/search/{p}", ("spotify",)),
    Site("netflix", "https://www.netflix.com", "https://www.netflix.com/search?q={q}", ("netflix",)),
    Site("gmail", "https://mail.google.com", None, ("gmail", "email do google")),
    Site("whatsapp", "https://web.whatsapp.com", None, ("whatsapp", "whats", "zap")),
    Site("instagram", "https://www.instagram.com", None, ("instagram", "insta")),
    Site("facebook", "https://www.facebook.com", None, ("facebook", "face")),
    Site("x", "https://x.com", "https://x.com/search?q={q}", ("twitter", "x.com")),
    Site("linkedin", "https://www.linkedin.com", None, ("linkedin",)),
    Site("chatgpt", "https://chatgpt.com", None, ("chatgpt", "chat gpt")),
    Site("claude", "https://claude.ai", None, ("claude.ai",)),
    Site("kimi", "https://www.kimi.com", None, ("kimi",)),
    Site("maps", "https://www.google.com/maps", "https://www.google.com/maps/search/{p}",
         ("google maps", "maps", "mapa", "mapas")),
    Site("translate", "https://translate.google.com", None, ("google tradutor", "tradutor", "translate")),
)

# Todos os apelidos, do MAIS LONGO para o mais curto: assim "google maps" é testado antes de "google".
_ALIAS_INDEX = sorted(((fold(a), s) for s in SITES for a in s.aliases), key=lambda p: -len(p[0]))

COMMON_TLDS = (
    "com", "br", "org", "net", "io", "dev", "app", "ai", "gov", "edu", "co", "me", "tv",
    "info", "xyz", "gg", "us", "uk", "pt", "de", "fr", "es", "it", "jp", "site", "online", "store",
)
_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
# Regex de domínio (algo.com.br). O (?<![@\w.]) no começo evita pegar o domínio de um e-mail.
_DOMAIN_RE = re.compile(r"(?<![@\w.])((?:[a-z0-9-]+\.)+([a-z]{2,10}))(/\S*)?", re.IGNORECASE)


# Acha o site pelo apelido como palavra inteira: "ml" não pode casar dentro de "html".
def find_site(text: str) -> Site | None:
    """Acha um site pelo nome falado, como palavra inteira ('no mercado livre')."""
    folded = fold(text)
    for alias, site in _ALIAS_INDEX:
        if re.search(rf"(?<![\w.]){re.escape(alias)}(?![\w])", folded):
            return site
    return None


FUZZY_MIN_LENGTH = 4
FUZZY_CUTOFF = 0.8


# Corrige erros de digitação com difflib (compara a semelhança entre textos; 0.8 = 80% parecido).
def fuzzy_site(name: str) -> Site | None:
    """Nome de site escrito errado: 'yutube' -> youtube, 'gogle' -> google. Só nomes curtos (1-2 palavras)."""
    folded = fold(name).strip(" .!?")
    if len(folded) < FUZZY_MIN_LENGTH or len(folded.split()) > 2 or "." in folded:
        return None
    candidates = [alias for alias, _ in _ALIAS_INDEX
                  if len(alias) >= FUZZY_MIN_LENGTH and abs(len(alias) - len(folded)) <= 1]
    match = difflib.get_close_matches(folded, candidates, n=1, cutoff=FUZZY_CUTOFF)
    return dict(_ALIAS_INDEX)[match[0]] if match else None


# Separa a busca do site citado no FIM da frase: "x no mercado livre" -> ("x", mercadolivre).
def site_by_trailing_mention(text: str) -> tuple[str, Site | None]:
    """'notebook gamer no mercado livre' -> ('notebook gamer', mercadolivre). Aceita erro de digitação."""
    folded = fold(text)
    for alias, site in _ALIAS_INDEX:
        pattern = rf"\s+(?:no|na|em|pelo|pela|on|in|at)\s+(?:o\s+|a\s+)?{re.escape(alias)}\s*$"
        match = re.search(pattern, folded)
        if match:
            return text[: match.start()].strip(), site
    tail = re.search(r"\s+(?:no|na|pelo|pela|on|at)\s+(?:o\s+|a\s+)?([a-z0-9]+)\s*$", folded)
    if tail:
        site = fuzzy_site(tail.group(1))
        if site:
            return text[: tail.start()].strip(), site
    return text.strip(), None


# Acha um link (https://...) ou um domínio solto (g1.globo.com) e devolve sempre com https://.
def find_url(text: str) -> str | None:
    """URL explícita ou domínio (google.com, g1.globo.com/x). Retorna com https://."""
    match = _URL_RE.search(text)
    if match:
        return match.group(0).rstrip(".,;)")
    for match in _DOMAIN_RE.finditer(text):
        if match.group(2).lower() in COMMON_TLDS:
            return "https://" + match.group(0).rstrip(".,;)")
    return None
