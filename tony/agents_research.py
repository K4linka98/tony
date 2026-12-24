"""Equipe de pesquisa: Explorador e Bibliotecário — buscam, baixam e instalam.

COMO LER ESTE ARQUIVO (para aprender):
- BUSCAR: o Explorador procura na web (Bing); o Bibliotecário em fontes de referência
  (Wikipédia e GitHub). Um confere se os links do outro abrem de verdade; o resultado
  final põe primeiro o que os DOIS acharam (concordância = mais confiança).
- BAIXAR: o Explorador baixa o arquivo; o Bibliotecário confere o link antes (HTTPS, tipo,
  tamanho) e o arquivo depois (o conteúdo bate com a extensão? um ".exe" que na verdade é
  uma página HTML é jogado fora).
- INSTALAR: o Explorador usa o gerenciador do sistema (winget, pacman, apt, dnf, brew); o
  Bibliotecário procura alternativas (flatpak, scoop, pip). O debate prefere o que não pede
  senha de administrador. Se precisar de admin, o Tony NÃO roda: devolve o comando para a
  IA pedir permissão ao usuário (regra de segurança do Tony).
Nada disso usa IA: são requisições HTTP e programas do sistema.
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import re
import shutil
import subprocess
import sys
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from tony.agents import Agent, Critique, Proposal, debate
from tony.config import load_settings
from tony.errors import TonyError
from tony.textutil import fold

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Safari/537.36"
HTTP_TIMEOUT = 15
LINK_CHECK_TIMEOUT = 6
MAX_RESULTS = 6
INSTALL_TIMEOUT = 900
SEARCH_TIMEOUT = 60
# Assinaturas ("números mágicos") do começo de cada tipo de arquivo, para conferir um download.
MAGIC = {
    "exe": (b"MZ",), "msi": (b"\xd0\xcf\x11\xe0",), "zip": (b"PK",), "jar": (b"PK",), "apk": (b"PK",),
    "docx": (b"PK",), "xlsx": (b"PK",), "pptx": (b"PK",), "pdf": (b"%PDF",), "png": (b"\x89PNG",),
    "jpg": (b"\xff\xd8",), "jpeg": (b"\xff\xd8",), "gif": (b"GIF8",), "gz": (b"\x1f\x8b",), "tgz": (b"\x1f\x8b",),
    "7z": (b"7z\xbc\xaf",), "rar": (b"Rar!",), "iso": (b"",), "deb": (b"!<arch>",), "rpm": (b"\xed\xab\xee\xdb",),
    "appimage": (b"\x7fELF",), "mp3": (b"ID3", b"\xff\xfb", b"\xff\xf3"), "mp4": (b"",), "dmg": (b"",),
}


# ---------------------------------------------------------------- HTTP
def http_get(url: str, limit: int = 3_000_000, timeout: float = HTTP_TIMEOUT) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # URL montada aqui, só http(s)
            return response.read(limit)
    except OSError as exc:
        raise TonyError(f"Sem resposta de {urllib.parse.urlparse(url).netloc}: {exc}", "Confira a internet.") from exc


def link_alive(url: str) -> bool:
    try:
        request = urllib.request.Request(url, headers={"User-Agent": UA}, method="HEAD")
        with urllib.request.urlopen(request, timeout=LINK_CHECK_TIMEOUT) as response:
            return response.status < 400
    except OSError:
        try:  # alguns sites recusam HEAD: tenta um GET curtinho
            http_get(url, limit=512, timeout=LINK_CHECK_TIMEOUT)
            return True
        except TonyError:
            return False


def _domain(url: str) -> str:
    return urllib.parse.urlparse(url).netloc.lower().removeprefix("www.")


# ---------------------------------------------------------------- buscar
def bing_search(query: str) -> list[dict[str, str]]:
    page = http_get("https://www.bing.com/search?" + urllib.parse.urlencode({"q": query, "setlang": "pt-br"}))
    results = []
    for href, title in re.findall(r'<h2[^>]*><a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', page.decode("utf-8", "replace")):
        url = _unwrap_bing(html.unescape(href))
        if url.startswith("http") and "bing.com" not in _domain(url):
            results.append({"titulo": html.unescape(re.sub(r"<[^>]+>", "", title)).strip(), "url": url})
    return results[:MAX_RESULTS]


def _unwrap_bing(href: str) -> str:
    """O Bing esconde o link real em ...&u=a1<base64>; aqui desembrulhamos."""
    match = re.search(r"[?&]u=a1([^&]+)", href)
    if not match:
        return href
    data = match.group(1)
    try:
        return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")
    except (ValueError, UnicodeError):
        return href


def reference_search(query: str) -> list[dict[str, str]]:
    results: list[dict[str, str]] = []
    for lang in ("pt", "en"):
        try:
            data = json.loads(http_get(f"https://{lang}.wikipedia.org/w/api.php?" + urllib.parse.urlencode(
                {"action": "opensearch", "search": query, "limit": 3, "format": "json"})))
            results += [{"titulo": f"Wikipédia: {t}", "url": u} for t, u in zip(data[1], data[3])]
        except (TonyError, ValueError, IndexError):
            continue
    try:
        data = json.loads(http_get("https://api.github.com/search/repositories?" + urllib.parse.urlencode(
            {"q": query, "sort": "stars", "per_page": 3})))
        results += [{"titulo": f"GitHub: {r['full_name']} ({r['stargazers_count']}★)", "url": r["html_url"]}
                    for r in data.get("items", [])]
    except (TonyError, ValueError, KeyError):
        pass
    return results[:MAX_RESULTS]


def _search_proposal(name: str, finder: Any, task: dict[str, Any]) -> Proposal:
    found = finder(task["alvo"])
    return Proposal(name, f"achei {len(found)} resultado(s)", {"resultados": found}, min(10.0, 4 + len(found)))


def _check_links(name: str, other: Proposal) -> Critique:
    links = [r["url"] for r in other.result.get("resultados", [])[:3]]
    if not links:
        return Critique(-2.0, "você não trouxe nada")
    with ThreadPoolExecutor(max_workers=3) as pool:
        alive = list(pool.map(link_alive, links))
    dead = len(alive) - sum(alive)
    return Critique(-1.5 * dead, f"{sum(alive)}/{len(alive)} dos seus primeiros links abrem" if dead else
                    "conferi seus primeiros links: todos abrem")


def relevance(result: dict[str, str], query: str) -> int:
    """Quantas palavras da busca aparecem no título ou no link (mais = mais no assunto)."""
    text = fold(f"{result['titulo']} {urllib.parse.unquote(result['url'])}")
    return sum(1 for word in set(re.findall(r"\w{3,}", fold(query))) if word in text)


def _merge_search(a: Proposal, b: Proposal, query: str = "") -> dict[str, Any] | None:
    ra, rb = a.result.get("resultados", []), b.result.get("resultados", [])
    if not ra and not rb:
        return None
    domains_b = {_domain(r["url"]) for r in rb}
    both = [r for r in ra if _domain(r["url"]) in domains_b]
    seen = {r["url"] for r in both}
    rest = [r for r in ra + rb if r["url"] not in seen and not seen.add(r["url"])]  # type: ignore[func-returns-value]
    # Primeiro o que fala do assunto exato; no empate, vale a ordem (os que os DOIS acharam na frente).
    ranked = sorted(both + rest, key=lambda r: -relevance(r, query))
    return {"resultados": ranked[:MAX_RESULTS], "concordam_em": [_domain(r["url"]) for r in both],
            "mensagem": f"{len(both + rest)} resultado(s); {len(both)} achado(s) pelos dois agentes"}


# ---------------------------------------------------------------- baixar
def _downloads_dir() -> Path:
    folder = load_settings().output / "downloads"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _download(task: dict[str, Any]) -> Proposal:
    url = task["alvo"]
    if not re.match(r"^https?://", url):
        found = bing_search(f"{url} download site oficial")
        return Proposal("Explorador", "sem link: achei candidatos, mas não baixo sem o link certo",
                        {"candidatos": found, "mensagem": "Mande o link que os agentes baixam e conferem."}, 3.0)
    name = Path(urllib.parse.unquote(urllib.parse.urlparse(url).path)).name or "download"
    target = _downloads_dir() / name
    digest, size = hashlib.sha256(), 0
    request = urllib.request.Request(url, headers={"User-Agent": UA})
    try:  # baixa em pedaços de 1 MB direto para o disco (não enche a memória com arquivos grandes)
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT) as response, open(target, "wb") as out:
            while chunk := response.read(1 << 20):
                out.write(chunk)
                digest.update(chunk)
                size += len(chunk)
    except OSError as exc:
        target.unlink(missing_ok=True)
        raise TonyError(f"O download falhou: {exc}", "Confira o link e a internet.") from exc
    return Proposal("Explorador", f"baixei {name} ({size // 1024} KB)",
                    {"arquivo": str(target), "bytes": size, "sha256": digest.hexdigest()}, 7.0)


def _precheck(task: dict[str, Any]) -> Proposal:
    url = task["alvo"]
    if not re.match(r"^https?://", url):
        return Proposal("Bibliotecário", "sem link para conferir", {}, 1.0)
    notes = ["HTTPS ok" if url.startswith("https://") else "atenção: link sem HTTPS"]
    notes.append("o link abre" if link_alive(url) else "o link NÃO abre")
    return Proposal("Bibliotecário", "; ".join(notes), {"conferencia_do_link": notes},
                    6.0 if "NÃO" not in notes[-1] else 1.0)


def _verify_file(other: Proposal, task: dict[str, Any]) -> Critique:
    path = other.result.get("arquivo")
    if not path:
        return Critique(0.0, "nada baixado para conferir")
    file = Path(path)
    ext = file.suffix.lower().lstrip(".")
    head = file.read_bytes()[:16] if file.exists() else b""
    if not head:
        return Critique(-6.0, "o arquivo veio vazio")
    looks_html = head.lstrip().lower().startswith((b"<!doctype", b"<html"))
    expected = MAGIC.get(ext)
    if expected is not None and looks_html:
        file.unlink(missing_ok=True)
        return Critique(-8.0, f"o '.{ext}' era uma página HTML disfarçada: apaguei")
    if expected and expected != (b"",) and not head.startswith(expected):
        return Critique(-3.0, f"o conteúdo não parece um .{ext} de verdade (confira antes de abrir)")
    return Critique(1.0, "conferi o conteúdo: bate com a extensão")


def _merge_download(a: Proposal, b: Proposal) -> dict[str, Any] | None:
    if not a.result.get("arquivo") or not Path(a.result["arquivo"]).exists():
        return None
    return {**a.result, **b.result, "mensagem": f"baixado e conferido: {a.result['arquivo']}"}


# ---------------------------------------------------------------- instalar
def _run(cmd: list[str], timeout: int = SEARCH_TIMEOUT) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=timeout, check=False)


def _plan(manager: str, name: str) -> dict[str, Any] | None:
    """Procura o programa num gerenciador e devolve o plano de instalação (ou None)."""
    if not shutil.which(manager.split()[0]):
        return None
    slug = name.lower().replace(" ", "-")
    try:
        if manager == "winget":
            lines = _run(["winget", "search", name, "--accept-source-agreements"]).stdout.splitlines()
            sep = next((i for i, line in enumerate(lines) if line.startswith("---")), None)
            cols = re.split(r"\s{2,}", lines[sep + 1].strip()) if sep is not None and sep + 1 < len(lines) else []
            if len(cols) < 2:
                return None
            pkg_id = cols[1]  # tabela do winget: Nome | Id | Versão
            return {"gerenciador": "winget", "pacote": pkg_id, "admin": False,
                    "comando": ["winget", "install", "-e", "--id", pkg_id, "--accept-package-agreements",
                                "--accept-source-agreements"]}
        if manager == "flatpak":
            out = _run(["flatpak", "search", "--columns=application", name]).stdout.split()
            app = next((a for a in out if "." in a), None)
            return app and {"gerenciador": "flatpak", "pacote": app, "admin": False,
                            "comando": ["flatpak", "install", "--user", "-y", "flathub", app]}
        if manager == "brew":
            ok = _run(["brew", "info", slug]).returncode == 0
            return ok and {"gerenciador": "brew", "pacote": slug, "admin": False, "comando": ["brew", "install", slug]}
        checks = {"pacman": (["pacman", "-Si", slug], ["sudo", "pacman", "-S", "--needed", "--noconfirm", slug]),
                  "apt": (["apt-cache", "show", slug], ["sudo", "apt", "install", "-y", slug]),
                  "dnf": (["dnf", "info", slug], ["sudo", "dnf", "install", "-y", slug]),
                  "scoop": (["scoop", "info", slug], ["scoop", "install", slug])}
        probe, install = checks[manager]
        if _run(probe).returncode != 0:
            return None
        return {"gerenciador": manager, "pacote": slug, "admin": install[0] == "sudo", "comando": install}
    except (OSError, subprocess.TimeoutExpired, IndexError, StopIteration):
        return None


def _system_managers() -> list[str]:
    if sys.platform == "win32":
        return ["winget"]
    if sys.platform == "darwin":
        return ["brew"]
    return ["pacman", "apt", "dnf"]


def _alt_managers() -> list[str]:
    return ["scoop"] if sys.platform == "win32" else ["brew"] if sys.platform == "darwin" else ["flatpak"]


def _install_proposal(agent: str, managers: list[str], task: dict[str, Any]) -> Proposal:
    name = task["alvo"]
    if shutil.which(name.lower().replace(" ", "-")):
        return Proposal(agent, f"'{name}' já está instalado", {"ja_instalado": True, "mensagem": f"{name} já está instalado"}, 9.0)
    for manager in managers:
        plan = _plan(manager, name)
        if plan:
            score = 7.0 if not plan["admin"] else 5.0
            return Proposal(agent, f"achei no {manager} ({plan['pacote']})", plan, score)
    return Proposal(agent, f"não achei '{name}' em {', '.join(managers)}", {}, 0.0)


def _install_critique(other: Proposal, task: dict[str, Any]) -> Critique:
    if other.result.get("ja_instalado"):
        return Critique(0.5, "concordo: já está instalado")
    if not other.result:
        return Critique(0.0, "você não achou nada")
    if other.result.get("admin"):
        return Critique(-1.0, "o seu pede senha de administrador")
    return Critique(0.5, "o seu não pede administrador: ótimo")


def _execute_install(result: dict[str, Any]) -> dict[str, Any]:
    if not result or result.get("ja_instalado"):
        return result or {"erro": "Nenhum dos dois agentes achou o programa.", "dica": "Confira o nome."}
    command = result["comando"]
    if result.get("admin"):
        return {**result, "precisa_admin": True, "comando": " ".join(command),
                "mensagem": "Precisa de administrador: peça permissão ao usuário antes de rodar o comando."}
    proc = _run(command, timeout=INSTALL_TIMEOUT)
    ok = proc.returncode == 0
    return {**result, "comando": " ".join(command), "instalado": ok,
            "mensagem": "instalado" if ok else "a instalação falhou", "saida": (proc.stdout + proc.stderr)[-1500:]}


# ---------------------------------------------------------------- a equipe
def run(team: str, task: dict[str, Any]) -> dict[str, Any]:
    mode = task.get("modo", "buscar")
    if mode == "baixar":
        explorer = Agent("Explorador", _download, lambda other, t: Critique(0.0, "ok"))
        librarian = Agent("Bibliotecário", _precheck, _verify_file)
        return debate(team, explorer, librarian, task, _merge_download)
    if mode == "instalar":
        explorer = Agent("Explorador", lambda t: _install_proposal("Explorador", _system_managers(), t),
                         _install_critique)
        librarian = Agent("Bibliotecário", lambda t: _install_proposal("Bibliotecário", _alt_managers(), t),
                          _install_critique)
        outcome = debate(team, explorer, librarian, task)
        return {**outcome, "resultado": _execute_install(outcome["resultado"])}
    explorer = Agent("Explorador", lambda t: _search_proposal("Explorador", bing_search, t),
                     lambda other, t: _check_links("Explorador", other))
    librarian = Agent("Bibliotecário", lambda t: _search_proposal("Bibliotecário", reference_search, t),
                      lambda other, t: _check_links("Bibliotecário", other))
    return debate(team, explorer, librarian, task, lambda a, b: _merge_search(a, b, task["alvo"]))
