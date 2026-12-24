"""Atualização via GitHub: `git pull --ff-only` na pasta instalada (ou, sem git, baixando o .zip).

- `tony atualizar`          -> atualiza agora
- `tony atualizar --checar` -> só diz se há versão nova
- automático: no máximo 1x por dia, em segundo plano (desligue com TONY_AUTO_UPDATE=0)
"""

from __future__ import annotations

import io
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

from tony.config import UPDATE_INTERVAL_SECONDS, Settings, load_settings, package_root
from tony.errors import TonyError
from tony.log import get_logger

LOG = get_logger("updater")
# Se o git demorar mais que isso (internet ruim), desistimos com uma mensagem clara.
GIT_TIMEOUT_SECONDS = 90


# A instalação só sabe se atualizar se for um repositório git (tem a pasta .git).
def repo_dir() -> Path | None:
    root = package_root()
    return root if (root / ".git").exists() else None


# Roda um comando git e transforma cada falha comum numa TonyError com dica.
# *args junta todos os argumentos extras numa tupla: _git(repo, "pull", "--ff-only").
def _git(repo: Path, *args: str, check: bool = True) -> str:
    try:
        proc = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, timeout=GIT_TIMEOUT_SECONDS)
    except FileNotFoundError as exc:
        raise TonyError("git não está instalado.", "Instale o git (https://git-scm.com) e tente de novo.") from exc
    except subprocess.TimeoutExpired as exc:
        raise TonyError("O git demorou demais (sem internet?).", "Tente de novo mais tarde.") from exc
    if check and proc.returncode != 0:
        raise TonyError(f"git {' '.join(args)} falhou: {proc.stderr.strip()[:500]}",
                        "Se você alterou arquivos do Tony à mão, rode `git -C ~/.tony/app stash` e atualize de novo.")
    return proc.stdout.strip()


def _require_repo() -> Path:
    repo = repo_dir()
    if repo is None:
        raise TonyError("Esta instalação não veio do git, então não pode se atualizar.",
                        "Reinstale com o instalador do GitHub (veja INSTALAR_NA_IA.md).")
    if not _git(repo, "remote", check=False):
        raise TonyError("Repositório sem remoto 'origin' configurado.",
                        "Cópia de desenvolvimento: publique no GitHub ou rode `git remote add origin <url>`.")
    return repo


# ---------------------------------------------------------------- instalação SEM git (.zip do GitHub)
# O instalador grava em app/.tony_commit: "local" (copiado de um pendrive), "zip" (baixado sem git)
# ou o sha do commit instalado. Com isso o Tony se atualiza mesmo num PC que não tem git.
COMMIT_MARKER = ".tony_commit"
HTTP_TIMEOUT_SECONDS = 60
# Parte de github.com/DONO/REPO(.git) -> grupos DONO e REPO.
_GITHUB_RE = re.compile(r"^https?://github\.com/([^/]+)/([^/]+?)(?:\.git)?/?$")


def _github_slug(url: str) -> str | None:
    """'https://github.com/dono/tony.git' -> 'dono/tony' (None se não for GitHub ou ainda for o modelo)."""
    match = _GITHUB_RE.match(url.strip())
    if not match or match.group(1) == "SEU_USUARIO":
        return None
    return f"{match.group(1)}/{match.group(2)}"


def _require_slug(settings: Settings) -> str:
    slug = _github_slug(settings.repo_url)
    if slug is None:
        raise TonyError("Esta cópia do Tony ainda não tem um endereço no GitHub para se atualizar.",
                        "Para atualizar, rode o instalador de novo a partir da pasta nova do Tony.")
    return slug


# Baixa uma URL inteira para a memória (bytes); qualquer falha de rede vira uma TonyError com dica.
def _http_get(url: str, accept: str | None = None) -> bytes:
    headers = {"User-Agent": "tony-updater", **({"Accept": accept} if accept else {})}
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT_SECONDS) as response:  # URL fixa do GitHub
            return response.read()
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise TonyError(f"Não consegui falar com o GitHub: {exc}", "Confira a internet e tente de novo.") from exc


# O GitHub devolve só o sha do último commit do ramo quando pedimos o tipo "application/vnd.github.sha".
def _remote_sha(slug: str, branch: str) -> str:
    url = f"https://api.github.com/repos/{slug}/commits/{branch}"
    return _http_get(url, "application/vnd.github.sha").decode().strip()


def _download_zip(slug: str, branch: str) -> bytes:
    return _http_get(f"https://codeload.github.com/{slug}/zip/refs/heads/{branch}")


def _installed_marker(root: Path) -> str:
    try:
        return (root / COMMIT_MARKER).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _zip_check(settings: Settings) -> dict[str, Any]:
    slug = _require_slug(settings)
    latest = _remote_sha(slug, settings.branch)
    current = _installed_marker(package_root())
    return {"update_available": latest != current, "current": current[:7] or "?", "latest": latest[:7]}


# Abre o .zip baixado numa pasta temporária e copia por cima da instalação.
# O GitHub põe tudo dentro de uma pasta "repo-ramo/"; usamos o conteúdo dela.
def _zip_update(settings: Settings) -> dict[str, Any]:
    slug = _require_slug(settings)
    root = package_root()
    latest = _remote_sha(slug, settings.branch)
    before = _installed_marker(root)
    _touch_stamp(settings)
    if latest == before:
        return {"updated": False, "version": latest[:7], "message": "O Tony já está na versão mais nova."}
    pyproject = root / "pyproject.toml"
    old_pyproject = pyproject.read_bytes() if pyproject.exists() else b""
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()
        with zipfile.ZipFile(io.BytesIO(_download_zip(slug, settings.branch))) as archive:
            for name in archive.namelist():  # segurança: nenhum arquivo pode sair da pasta temporária
                if not (base / name).resolve().is_relative_to(base):
                    raise TonyError("O pacote baixado tem caminhos estranhos; atualização cancelada.")
            archive.extractall(base)
        tops = [p for p in base.iterdir() if p.is_dir()]
        if len(tops) != 1:
            raise TonyError("O pacote baixado do GitHub veio num formato inesperado.")
        shutil.copytree(tops[0], root, dirs_exist_ok=True)
    (root / COMMIT_MARKER).write_text(latest + "\n", encoding="utf-8")
    if pyproject.exists() and pyproject.read_bytes() != old_pyproject:
        LOG.info("Dependências mudaram — reinstalando")
        subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--upgrade", "-e", str(root)],
                       check=False, timeout=900)
    from tony.skills import install_skills

    install_skills()
    LOG.info("Atualizado (zip) %s -> %s", before[:7] or "?", latest[:7])
    return {"updated": True, "from": before[:7] or "?", "to": latest[:7], "changes": []}


# "tony atualizar --checar": baixa as novidades (fetch) e conta quantos commits estamos atrás.
def check(settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or load_settings()
    if repo_dir() is None:
        return _zip_check(settings)
    repo = _require_repo()
    _git(repo, "fetch", "--quiet", "origin", settings.branch)
    behind = int(_git(repo, "rev-list", "--count", f"HEAD..origin/{settings.branch}") or 0)
    return {"update_available": behind > 0, "commits_behind": behind,
            "current": _git(repo, "rev-parse", "--short", "HEAD")}


# "tony atualizar": pull --ff-only (só avança, nunca mistura alterações locais).
# Se as dependências mudaram, reinstala; depois reinstala a skill nas IAs.
def update(settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or load_settings()
    if repo_dir() is None:
        return _zip_update(settings)
    repo = _require_repo()
    before = _git(repo, "rev-parse", "HEAD")
    _git(repo, "pull", "--ff-only", "--quiet", "origin", settings.branch)
    after = _git(repo, "rev-parse", "HEAD")
    _touch_stamp(settings)
    if before == after:
        return {"updated": False, "version": after[:7], "message": "O Tony já está na versão mais nova."}
    changed = _git(repo, "diff", "--name-only", before, after).splitlines()
    if any(name in ("pyproject.toml", "requirements.txt") for name in changed):
        LOG.info("Dependências mudaram — reinstalando")
        subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--upgrade", "-e", str(repo)],
                       check=False, timeout=900)
    from tony.skills import install_skills

    install_skills()
    changes = _git(repo, "log", "--oneline", f"{before}..{after}").splitlines()[:20]
    LOG.info("Atualizado %s -> %s", before[:7], after[:7])
    return {"updated": True, "from": before[:7], "to": after[:7], "changes": changes}


# Grava a hora da última checagem num arquivo ("carimbo"), para checar no máximo 1x por dia.
def _touch_stamp(settings: Settings) -> None:
    try:
        settings.home.mkdir(parents=True, exist_ok=True)
        settings.update_stamp.write_text(str(time.time()), encoding="utf-8")
    except OSError:
        pass


# Atualização automática em segundo plano: inicia OUTRO processo do Tony (Popen) e segue sem esperar.
# O processo filho é "desligado" do terminal (start_new_session / DETACHED_PROCESS) para não morrer junto.
def maybe_auto_update(settings: Settings) -> None:
    """Dispara uma atualização em segundo plano se a última checagem tiver mais de 1 dia."""
    if not settings.auto_update:
        return
    if repo_dir() is None and _github_slug(settings.repo_url) is None:
        return  # sem git e sem endereço no GitHub (cópia de pendrive): não há de onde atualizar
    try:
        last = float(settings.update_stamp.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        last = 0.0
    if time.time() - last < UPDATE_INTERVAL_SECONDS:
        return
    _touch_stamp(settings)
    settings.logs_dir.mkdir(parents=True, exist_ok=True)
    log = open(settings.logs_dir / "update.log", "ab")  # noqa: SIM115 — herdado pelo filho
    kwargs: dict[str, Any] = {"stdin": subprocess.DEVNULL, "stdout": log, "stderr": log}
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NO_WINDOW
    else:
        kwargs["start_new_session"] = True
    try:
        subprocess.Popen([sys.executable, "-I", "-m", "tony", "atualizar", "--silencioso"], **kwargs)
    except OSError as exc:
        LOG.warning("Não consegui iniciar a atualização automática: %s", exc)
    finally:
        log.close()
