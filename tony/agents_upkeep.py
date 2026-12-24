"""Equipes de manutenção: (1) logs — Leitor do Tony e Leitor do sistema; (2) limpeza — Faxineiro e Fiscal.

COMO LER ESTE ARQUIVO (para aprender):
- LOGS: um agente lê os registros do próprio Tony (tony.log, errors.jsonl, update.log); o outro
  lê os do sistema (journalctl no Linux, Visualizador de Eventos no Windows, `log show` no macOS).
  No debate eles cruzam: um erro que aparece nos DOIS lados (mesmo minuto/mesma palavra) sobe
  para o topo da lista.
- LIMPEZA: o Faxineiro lista o lixo que sobrou (prints do Tony, caches de Python/testes na pasta
  do projeto, temporários "tony-*"). O Fiscal tem poder de VETO: só deixa apagar o que está dentro
  das pastas permitidas, não é link, não está dentro de .git e não foi mexido nos últimos minutos.
  Só o que passa pelos dois é apagado (tudo aqui é recriável: caches e prints).
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path
from typing import Any

from tony.agents import Agent, Critique, Proposal, debate
from tony.config import load_settings

LOG_TAIL_LINES = 400
SYSTEM_LOG_TIMEOUT = 30
TOP_ISSUES = 6
CACHE_DIR_NAMES = {"__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache"}
RECENT_SECONDS = 600  # o Fiscal não deixa apagar nada mexido nos últimos 10 minutos (exceto caches)
MAX_CANDIDATES = 2000


# ---------------------------------------------------------------- logs
def _tail(path: Path, lines: int = LOG_TAIL_LINES) -> list[str]:
    try:
        return path.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:]
    except OSError:
        return []


def _key(text: str) -> str:
    """Resumo de uma linha de erro para contar repetições (sem números, datas e caminhos)."""
    text = re.sub(r"\d+", "#", text)
    text = re.sub(r"(/[\w.\-]+)+|([A-Za-z]:\\[^\s]+)", "<caminho>", text)
    return text.strip()[:140]


def _tony_logs(task: dict[str, Any]) -> Proposal:
    logs = load_settings().logs_dir
    issues: Counter[str] = Counter()
    for line in _tail(logs / "tony.log") + _tail(logs / "update.log") + _tail(logs / "daemon.log"):
        if re.search(r"\b(ERROR|CRITICAL|Traceback|FALHA)\b", line):
            issues[_key(line.split(" - ")[-1])] += 1
    for line in _tail(logs / "errors.jsonl", 100):
        try:
            entry = json.loads(line)
            issues[_key(f"{entry.get('action')}: {entry.get('error')}")] += 1
        except ValueError:
            continue
    top = [{"problema": k, "vezes": n, "fonte": "Tony"} for k, n in issues.most_common(TOP_ISSUES)]
    return Proposal("Leitor do Tony", f"{sum(issues.values())} erro(s) nos logs do Tony",
                    {"problemas": top}, 5.0 + min(3.0, len(top) / 2))


def _system_log_lines() -> list[str]:
    if sys.platform == "win32":
        cmd = ["powershell", "-NoProfile", "-Command",
               "Get-WinEvent -FilterHashtable @{LogName='System','Application';Level=1,2} -MaxEvents 80 "
               "| ForEach-Object { $_.ProviderName + ': ' + $_.Message.Split([char]10)[0] }"]
    elif sys.platform == "darwin":
        cmd = ["log", "show", "--last", "30m", "--style", "compact", "--predicate", "messageType == error"]
    elif shutil.which("journalctl"):
        cmd = ["journalctl", "-p", "err", "-b", "-n", "150", "--no-pager", "-o", "cat"]
    else:
        return []
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=SYSTEM_LOG_TIMEOUT, check=False)
        return proc.stdout.splitlines()[-LOG_TAIL_LINES:]
    except (OSError, subprocess.TimeoutExpired):
        return []


def _system_logs(task: dict[str, Any]) -> Proposal:
    lines = _system_log_lines()
    issues = Counter(_key(line) for line in lines if line.strip())
    top = [{"problema": k, "vezes": n, "fonte": "sistema"} for k, n in issues.most_common(TOP_ISSUES)]
    return Proposal("Leitor do sistema", f"{len(lines)} erro(s) no log do sistema" if lines else "log do sistema vazio "
                    "ou sem permissão", {"problemas": top}, 4.0 + min(3.0, len(top) / 2) if lines else 1.0)


def _cross_logs(other: Proposal, task: dict[str, Any]) -> Critique:
    found = other.result.get("problemas", [])
    if not found:
        return Critique(0.0, "você não achou erros")
    noisy = sum(1 for p in found if p["vezes"] == 1)
    return Critique(-0.2 * noisy, "a maioria dos seus aparece uma vez só (ruído?)" if noisy > len(found) / 2
                    else "os seus se repetem: merecem atenção")


def _merge_logs(a: Proposal, b: Proposal) -> dict[str, Any]:
    tony, system = a.result.get("problemas", []), b.result.get("problemas", [])
    words = {w for p in tony for w in re.findall(r"[a-z]{5,}", p["problema"].lower())}
    shared = [p for p in system if words & set(re.findall(r"[a-z]{5,}", p["problema"].lower()))]
    ranked = shared + sorted(tony + [p for p in system if p not in shared], key=lambda p: -p["vezes"])
    message = "nenhum erro nos logs" if not ranked else f"{len(ranked)} problema(s); {len(shared)} aparece(m) nos dois logs"
    return {"problemas": ranked[:TOP_ISSUES * 2], "nos_dois_logs": shared, "mensagem": message}


# ---------------------------------------------------------------- limpeza
def _allowed_roots(task: dict[str, Any]) -> list[Path]:
    roots = [load_settings().screenshots_dir]
    if task.get("pasta"):
        roots.append(Path(task["pasta"]).expanduser())
    return [r.resolve() for r in roots if r.exists()]


def _janitor(task: dict[str, Any]) -> Proposal:
    found: list[Path] = []
    shots = load_settings().screenshots_dir
    if shots.is_dir():
        found += [p for p in shots.iterdir() if p.is_file() and p.suffix.lower() in (".png", ".jpg", ".jpeg")]
    if task.get("pasta"):
        root = Path(task["pasta"]).expanduser()
        for path in root.rglob("*"):
            if len(found) >= MAX_CANDIDATES:
                break
            if path.is_dir() and path.name in CACHE_DIR_NAMES:
                found.append(path)
            elif path.is_file() and path.suffix == ".pyc" and "__pycache__" not in path.parts:
                found.append(path)
    found += [p for p in Path(tempfile.gettempdir()).glob("tony-*") if p.exists()]
    size = sum(_size(p) for p in found)
    return Proposal("Faxineiro", f"achei {len(found)} item(ns) de lixo ({size // 1024} KB)",
                    {"candidatos": [str(p) for p in found]}, 6.0)


def _size(path: Path) -> int:
    try:
        if path.is_dir():
            return sum(f.stat().st_size for f in path.rglob("*") if f.is_file())
        return path.stat().st_size
    except OSError:
        return 0


def _inspector(task: dict[str, Any]) -> Proposal:
    roots = _allowed_roots(task)
    return Proposal("Fiscal", f"só permito apagar dentro de {len(roots) + 1} lugar(es) seguro(s)",
                    {"pastas_permitidas": [str(r) for r in roots]}, 5.0)


def safe_to_delete(path: Path, roots: list[Path], now: float | None = None) -> tuple[bool, str]:
    """As regras de veto do Fiscal."""
    now = time.time() if now is None else now
    if path.is_symlink():
        return False, "é um link"
    resolved = path.resolve()
    temp_ok = resolved.parent == Path(tempfile.gettempdir()).resolve() and resolved.name.startswith("tony-")
    if not temp_ok and not any(resolved.is_relative_to(r) for r in roots):
        return False, "fora das pastas permitidas"
    if ".git" in resolved.parts:
        return False, "dentro de .git"
    is_cache = resolved.name in CACHE_DIR_NAMES or resolved.suffix == ".pyc"
    try:
        if not is_cache and now - resolved.stat().st_mtime < RECENT_SECONDS:
            return False, "mexido agora há pouco"
    except OSError:
        return False, "não consegui ler"
    return True, "ok"


def _veto(other: Proposal, task: dict[str, Any]) -> Critique:
    items = other.result.get("candidatos", [])
    roots = _allowed_roots(task)
    vetoed = [p for p in items if not safe_to_delete(Path(p), roots)[0]]
    return Critique(-0.3 * len(vetoed), f"vetei {len(vetoed)} de {len(items)}" if vetoed else "aprovo todos")


def _clean(candidates: list[str], task: dict[str, Any]) -> dict[str, Any]:
    roots = _allowed_roots(task)
    freed, removed, vetoed = 0, 0, []
    for item in candidates:
        path = Path(item)
        ok, why = safe_to_delete(path, roots)
        if not ok:
            vetoed.append({"item": item, "motivo": why})
            continue
        size = _size(path)
        try:
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink()
            freed, removed = freed + size, removed + 1
        except OSError as exc:
            vetoed.append({"item": item, "motivo": str(exc)[:120]})
    return {"apagados": removed, "liberado_kb": freed // 1024, "vetados": vetoed[:20],
            "mensagem": f"apaguei {removed} item(ns), liberei {freed // 1024} KB; o Fiscal vetou {len(vetoed)}"}


def run(team: str, task: dict[str, Any]) -> dict[str, Any]:
    if team == "logs":
        return debate(team, Agent("Leitor do Tony", _tony_logs, _cross_logs),
                      Agent("Leitor do sistema", _system_logs, _cross_logs), task, _merge_logs)
    outcome = debate(team, Agent("Faxineiro", _janitor, lambda other, t: Critique(0.0, "entendido")),
                     Agent("Fiscal", _inspector, _veto), task, lambda a, b: {**a.result, **b.result})
    return {**outcome, "resultado": _clean(outcome["resultado"].get("candidatos", []), task)}
