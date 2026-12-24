"""Arquivos do PC: procurar (nome/conteúdo), copiar, mover, renomear, lixeira, zip, espaço, maiores, recentes.

Segurança:
- "apagar" SEMPRE manda para a lixeira (dá para recuperar), nunca apaga de vez.
- copiar/mover/renomear NUNCA sobrescrevem um arquivo existente.
- buscas têm limite de tempo e de resultados e pulam pastas de sistema/caches.
"""

from __future__ import annotations

import fnmatch
import os
import shutil
import subprocess
import sys
import tarfile
import time
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from tony.errors import TonyError
from tony.system import resolve_path
from tony.textutil import fold

SEARCH_TIME_LIMIT = 60.0
MAX_RESULTS = 200
MAX_GREP_FILE_BYTES = 2_000_000
# Pastas puladas nas buscas (caches, .git, node_modules...): deixam a busca lenta e não interessam.
SKIP_DIRS = {
    ".git", "node_modules", "__pycache__", ".cache", ".venv", "venv", ".tox", ".mypy_cache", ".npm",
    ".cargo", ".rustup", "proc", "sys", "dev", "run", "snap", ".snapshots", "lost+found", "$Recycle.Bin",
    "System Volume Information", "Windows", "AppData", "Library", "Trash",
}
# "downloads", "documentos"... -> pasta real, em qualquer idioma do sistema.
SPECIAL_DIRS = {
    "downloads": ("DOWNLOAD", "Downloads"), "download": ("DOWNLOAD", "Downloads"),
    "documentos": ("DOCUMENTS", "Documentos", "Documents"), "documents": ("DOCUMENTS", "Documents"),
    "area de trabalho": ("DESKTOP", "Área de trabalho", "Desktop"), "desktop": ("DESKTOP", "Desktop"),
    "imagens": ("PICTURES", "Imagens", "Pictures"), "fotos": ("PICTURES", "Imagens", "Pictures"),
    "musicas": ("MUSIC", "Músicas", "Music"), "musica": ("MUSIC", "Músicas", "Music"),
    "videos": ("VIDEOS", "Vídeos", "Videos"), "pessoal": ("",), "home": ("",), "inicio": ("",),
}


# ---------------------------------------------------------------- caminhos
def special_dir(name: str) -> Path | None:
    """'downloads' / 'pasta de documentos' -> caminho real em qualquer SO/idioma."""
    key = fold(name).strip(" /\\")
    for prefix in ("a pasta ", "pasta ", "de ", "do ", "da ", "minha ", "meus ", "minhas "):
        key = key.removeprefix(prefix)
    key = key.strip()
    if key not in SPECIAL_DIRS:
        return None
    xdg, *names = SPECIAL_DIRS[key]
    home = Path.home()
    if not xdg:
        return home
    if sys.platform.startswith("linux"):
        try:
            out = subprocess.run(["xdg-user-dir", xdg], capture_output=True, text=True, timeout=3).stdout.strip()
            if out and Path(out) != home and Path(out).is_dir():
                return Path(out)
        except (OSError, subprocess.SubprocessError):
            pass
    for candidate in names:
        if (home / candidate).is_dir():
            return home / candidate
    return home / names[-1]


def to_path(text: str, cwd: str | None) -> Path:
    return special_dir(text) or resolve_path(text, cwd)


# Onde procurar: o PC todo, uma pasta citada, ou a pasta atual.
def search_roots(whole_pc: bool, root: str | None, cwd: str | None) -> list[Path]:
    if root:
        return [to_path(root, cwd)]
    if not whole_pc:
        return [Path.home()]
    if sys.platform == "win32":
        return [Path(f"{d}:\\") for d in "CDEFGHIJ" if Path(f"{d}:\\").exists()]
    return [Path("/")]


# Percorre as pastas com os.scandir (rápido), pulando SKIP_DIRS e parando no prazo (SEARCH_TIME_LIMIT).
def _walk(roots: list[Path], deadline: float):
    """Percorre pastas pulando sistema/caches; para no prazo. Gera (Path, DirEntry)."""
    stack = list(roots)
    while stack:
        if time.monotonic() > deadline:
            return
        folder = stack.pop()
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if entry.name not in SKIP_DIRS:
                                stack.append(Path(entry.path))
                            yield Path(entry.path), entry
                        elif entry.is_file(follow_symlinks=False):
                            yield Path(entry.path), entry
                    except OSError:
                        continue
        except OSError:
            continue


# ---------------------------------------------------------------- busca
# Procura arquivos/pastas pelo nome (sem ligar para maiúsculas).
def find_files(name: str, roots: list[Path], folders: bool = False) -> dict[str, Any]:
    wanted = fold(name).strip()
    if not wanted:
        raise TonyError("Diga o nome a procurar.", 'Ex.: tony "procura o arquivo relatorio"')
    is_glob = any(ch in wanted for ch in "*?")
    deadline = time.monotonic() + SEARCH_TIME_LIMIT
    found = []
    for path, entry in _walk(roots, deadline):
        if folders != entry.is_dir(follow_symlinks=False):
            continue
        candidate = fold(entry.name)
        if fnmatch.fnmatch(candidate, wanted) if is_glob else wanted in candidate:
            found.append(str(path))
            if len(found) >= MAX_RESULTS:
                break
    return {"searched": [str(r) for r in roots], "count": len(found), "results": found,
            "incomplete": time.monotonic() > deadline or len(found) >= MAX_RESULTS}


# Procura um TEXTO dentro dos arquivos (pula arquivos grandes e binários).
def grep(text: str, roots: list[Path]) -> dict[str, Any]:
    wanted = text.lower()
    deadline = time.monotonic() + SEARCH_TIME_LIMIT
    matches = []
    for path, entry in _walk(roots, deadline):
        if not entry.is_file(follow_symlinks=False):
            continue
        try:
            if entry.stat().st_size > MAX_GREP_FILE_BYTES:
                continue
            raw = path.read_bytes()
        except OSError:
            continue
        if b"\x00" in raw[:2048]:
            continue  # binário
        content = raw.decode("utf-8", errors="ignore")
        index = content.lower().find(wanted)
        if index < 0:
            continue
        line_start = content.rfind("\n", 0, index) + 1
        line_end = content.find("\n", index)
        line = content[line_start: line_end if line_end >= 0 else len(content)]
        matches.append({"file": str(path), "line": content.count("\n", 0, index) + 1, "text": line.strip()[:200]})
        if len(matches) >= MAX_RESULTS // 2:
            break
    return {"text": text, "searched": [str(r) for r in roots], "count": len(matches), "matches": matches,
            "incomplete": time.monotonic() > deadline}


# ---------------------------------------------------------------- operações
def _existing(path_text: str, cwd: str | None) -> Path:
    path = to_path(path_text, cwd)
    if not path.exists():
        raise TonyError(f"Não existe: {path}", 'Procure com tony "procura o arquivo <nome>".')
    return path


# Para onde copiar/mover: se o destino é uma pasta, o arquivo vai para dentro dela.
def _destination(src: Path, dst_text: str, cwd: str | None) -> Path:
    dst = to_path(dst_text, cwd)
    if dst.is_dir():
        dst = dst / src.name
    if dst.exists():
        raise TonyError(f"Já existe: {dst}", "Escolha outro nome ou mova/apague o existente antes.")
    dst.parent.mkdir(parents=True, exist_ok=True)
    return dst


def copy(src_text: str, dst_text: str, cwd: str | None) -> dict[str, Any]:
    src = _existing(src_text, cwd)
    dst = _destination(src, dst_text, cwd)
    if src.is_dir():
        shutil.copytree(src, dst)
    else:
        shutil.copy2(src, dst)
    return {"copied": str(src), "to": str(dst)}


def move(src_text: str, dst_text: str, cwd: str | None) -> dict[str, Any]:
    src = _existing(src_text, cwd)
    dst = _destination(src, dst_text, cwd)
    shutil.move(str(src), str(dst))
    return {"moved": str(src), "to": str(dst)}


def rename(src_text: str, new_name: str, cwd: str | None) -> dict[str, Any]:
    src = _existing(src_text, cwd)
    if any(sep in new_name for sep in ("/", "\\")):
        return move(src_text, new_name, cwd)
    dst = src.with_name(new_name)
    if dst.exists():
        raise TonyError(f"Já existe: {dst}", "Escolha outro nome.")
    src.rename(dst)
    return {"renamed": str(src), "to": str(dst)}


# Manda para a LIXEIRA (dá para restaurar), nunca apaga de vez.
# Recusa a pasta pessoal e pastas do sistema.
def trash(path_text: str, cwd: str | None) -> dict[str, Any]:
    path = _existing(path_text, cwd).resolve()
    if path == Path.home().resolve() or len(path.parts) <= 2:
        raise TonyError(f"Recusei mandar {path} para a lixeira: é a pasta pessoal ou do sistema.",
                        "Escolha um arquivo ou pasta mais específico.")
    try:
        from send2trash import send2trash
    except ImportError as exc:
        raise TonyError("Lixeira indisponível (falta send2trash).", "Rode `tony doctor --fix`.") from exc
    send2trash(str(path))
    return {"trashed": str(path), "note": "Foi para a lixeira — dá para restaurar."}


# Cria um .zip da pasta ou arquivo.
def compress(src_text: str, dst_text: str | None, cwd: str | None) -> dict[str, Any]:
    src = _existing(src_text, cwd)
    target = to_path(dst_text, cwd) if dst_text else src.parent / f"{src.stem if src.is_file() else src.name}.zip"
    if target.suffix.lower() != ".zip":
        target = target.with_name(target.name + ".zip")
    if target.exists():
        raise TonyError(f"Já existe: {target}", "Escolha outro nome para o .zip.")
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as zf:
        if src.is_file():
            zf.write(src, src.name)
        else:
            for file in src.rglob("*"):
                if file.is_file():
                    zf.write(file, file.relative_to(src.parent))
    return {"zip": str(target), "size": human_size(target.stat().st_size)}


# Descompacta com proteção: nenhum arquivo de dentro pode sair da pasta de destino ("zip slip").
def extract(src_text: str, dst_text: str | None, cwd: str | None) -> dict[str, Any]:
    src = _existing(src_text, cwd)
    name = src.name.lower()
    base = src.name
    for suffix in (".tar.gz", ".tar.xz", ".tar.bz2", ".tgz", ".tar", ".zip"):
        if name.endswith(suffix):
            base = src.name[: -len(suffix)]
            break
    dst = to_path(dst_text, cwd) if dst_text else src.parent / base
    dst.mkdir(parents=True, exist_ok=True)
    root = dst.resolve()
    if name.endswith(".zip"):
        with zipfile.ZipFile(src) as zf:
            for member in zf.namelist():
                if not (root / member).resolve().is_relative_to(root):
                    raise TonyError("Zip com caminho perigoso (sai da pasta destino).", "Não extraia este arquivo.")
            zf.extractall(dst)
    elif name.endswith((".tar.gz", ".tgz", ".tar", ".tar.xz", ".tar.bz2")):
        with tarfile.open(src) as tf:
            tf.extractall(dst, filter="data")
    else:
        raise TonyError(f"Formato não suportado: {src.name}", "Suporto .zip, .tar, .tar.gz, .tgz, .tar.xz, .tar.bz2.")
    return {"extracted": str(src), "to": str(dst)}


# ---------------------------------------------------------------- informações
def info(path_text: str, cwd: str | None) -> dict[str, Any]:
    path = _existing(path_text, cwd)
    stat = path.stat()
    size = sum(f.stat().st_size for f in path.rglob("*") if f.is_file()) if path.is_dir() else stat.st_size
    return {"path": str(path), "type": "pasta" if path.is_dir() else "arquivo", "size": human_size(size),
            "size_bytes": size, "modified": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds")}


# Espaço total, usado e livre do disco.
def disk_usage() -> dict[str, Any]:
    if sys.platform == "win32":
        roots = [Path(f"{d}:\\") for d in "CDEFGH" if Path(f"{d}:\\").exists()]
    else:
        roots = [Path("/"), Path.home()]
    disks, seen = [], set()
    for root in roots:
        usage = shutil.disk_usage(root)
        if (usage.total, usage.free) in seen:
            continue  # mesma partição
        seen.add((usage.total, usage.free))
        disks.append({"path": str(root), "total": human_size(usage.total), "used": human_size(usage.used),
                      "free": human_size(usage.free), "used_percent": round(usage.used / usage.total * 100, 1)})
    return {"disks": disks}


# Os maiores arquivos de uma pasta (para liberar espaço).
def largest(root_text: str | None, cwd: str | None, limit: int = 20) -> dict[str, Any]:
    roots = [to_path(root_text, cwd)] if root_text else [Path.home()]
    deadline = time.monotonic() + SEARCH_TIME_LIMIT
    sizes = []
    for path, entry in _walk(roots, deadline):
        if entry.is_file(follow_symlinks=False):
            try:
                sizes.append((entry.stat().st_size, str(path)))
            except OSError:
                continue
    sizes.sort(reverse=True)
    return {"searched": [str(r) for r in roots],
            "largest": [{"path": p, "size": human_size(s)} for s, p in sizes[:limit]]}


# Arquivos modificados nas últimas N horas.
def recent(hours: float, root_text: str | None, cwd: str | None, limit: int = 50) -> dict[str, Any]:
    roots = [to_path(root_text, cwd)] if root_text else [Path.home()]
    since = (datetime.now() - timedelta(hours=hours)).timestamp()
    deadline = time.monotonic() + SEARCH_TIME_LIMIT
    files = []
    for path, entry in _walk(roots, deadline):
        if entry.is_file(follow_symlinks=False) and not entry.name.startswith("."):
            try:
                mtime = entry.stat().st_mtime
            except OSError:
                continue
            if mtime >= since and "/." not in str(path).replace("\\", "/"):
                files.append((mtime, str(path)))
    files.sort(reverse=True)
    return {"since_hours": hours, "files": [
        {"path": p, "modified": datetime.fromtimestamp(m).isoformat(timespec="minutes")} for m, p in files[:limit]]}


# Bytes -> texto legível (1536 -> "1.5 KB").
def human_size(size: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024:
            return f"{int(size)} B" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"
