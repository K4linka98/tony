"""Equipes de qualidade: (1) Testador e Revisor; (2) Diagnosticador e Verificador.

COMO LER ESTE ARQUIVO (para aprender):
- REVISAR: o Testador roda os testes do projeto (pytest, npm test, go test, cargo test) ou,
  sem testes, confere a sintaxe de cada arquivo. O Revisor lê o código sem rodar: lint (ruff),
  senhas esquecidas no código, arquivos gigantes. Um critica o outro ("os testes passaram, mas
  tem uma senha no código") e só é APROVADO se os dois aprovarem.
- CORRIGIR: o Diagnosticador lê o erro (da revisão, do pedido ou do log de erros do Tony) e
  reconhece padrões conhecidos (módulo faltando, comando não encontrado, erro de sintaxe...).
  O Verificador olha o ambiente (o programa existe? há ambiente virtual?) e confirma ou corrige
  o diagnóstico. Correções SEGURAS são aplicadas (ruff --fix, instalar o módulo que falta no
  ambiente virtual do projeto); erros de lógica voltam para a IA com arquivo:linha.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from tony.agents import Agent, Critique, Proposal, debate
from tony.agents_code import check_code
from tony.config import load_settings
from tony.errors import TonyError

TEST_TIMEOUT = 600
NESTED_ENV = "TONY_AGENTES_TESTANDO"  # avisa o processo filho de que ele já roda dentro do Testador
LINT_TIMEOUT = 120
MAX_FILES = 400
BIG_FILE_LINES = 800
SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache", ".ruff_cache", "dist", "build"}
EXT_LANG = {".py": "python", ".js": "javascript", ".sh": "bash", ".html": "html"}
# Módulos cujo nome no pip é diferente do nome no import.
PIP_NAMES = {"cv2": "opencv-python", "PIL": "pillow", "yaml": "pyyaml", "sklearn": "scikit-learn",
             "bs4": "beautifulsoup4", "dotenv": "python-dotenv"}
SECRET_RE = re.compile(r"(?i)(?:api[_-]?key|secret|password|senha|token)\s*[:=]\s*['\"][^'\"\s]{8,}['\"]")


def _target(task: dict[str, Any]) -> Path:
    folder = Path(task.get("pasta") or task.get("cwd") or ".").expanduser().resolve()
    if folder in (Path.home().resolve(), Path(folder.anchor)):  # a casa inteira/o disco todo: grande demais
        raise TonyError("Diga qual pasta revisar.", 'Ex.: tony "agentes: revisa ~/projetos/meu-app"')
    return folder


def _files(root: Path) -> list[Path]:
    found = []
    for path in root.rglob("*"):
        if len(found) >= MAX_FILES:
            break
        if path.is_file() and path.suffix in EXT_LANG and not SKIP_DIRS.intersection(path.relative_to(root).parts):
            found.append(path)
    return found


def _sh(cmd: list[str], cwd: Path, timeout: int, env: dict[str, str] | None = None) -> tuple[int, str]:
    try:
        proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=timeout, check=False, env=env)
        return proc.returncode, (proc.stdout + proc.stderr)[-3000:]
    except FileNotFoundError:
        return 127, f"{cmd[0]}: comando não encontrado"
    except subprocess.TimeoutExpired:
        return 124, f"passou de {timeout}s"


def project_python(root: Path) -> str:
    """O Python do projeto (o .venv dele, se existir); senão o do sistema."""
    for venv in (".venv", "venv"):
        for rel in ("bin/python", "Scripts/python.exe"):
            if (root / venv / rel).exists():
                return str(root / venv / rel)
    return shutil.which("python3") or shutil.which("python") or sys.executable


# ---------------------------------------------------------------- revisar
def _test_command(root: Path) -> list[str] | None:
    if (root / "package.json").exists():
        scripts = json.loads((root / "package.json").read_text(encoding="utf-8")).get("scripts", {})
        return ["npm", "test", "--silent"] if "test" in scripts else None
    if (root / "go.mod").exists():
        return ["go", "test", "./..."]
    if (root / "Cargo.toml").exists():
        return ["cargo", "test", "-q"]
    if (root / "tests").is_dir() or list(root.glob("test_*.py")) or (root / "pytest.ini").exists():
        return [project_python(root), "-m", "pytest", "-q", "-x"]
    return None


def _tester(task: dict[str, Any]) -> Proposal:
    root = _target(task)
    # Já estamos dentro de um teste que o Testador abriu? Então não abre outro (evita laço sem fim).
    command = None if os.environ.get(NESTED_ENV) else _test_command(root)
    if command:
        code, out = _sh(command, root, TEST_TIMEOUT, {**os.environ, NESTED_ENV: "1"})
        last = out.strip().splitlines()[-1] if out.strip() else ""
        ok = code == 0
        return Proposal("Testador", f"rodei {' '.join(command[-3:])}: {'passou' if ok else 'falhou'} ({last[:80]})",
                        {"aprovado": ok, "testes": last, "falhas": [] if ok else [out[-1500:]]}, 8.0 if ok else 3.0)
    failures = []
    files = _files(root)
    for path in files:
        ok, why = check_code(EXT_LANG[path.suffix], path.read_text(encoding="utf-8", errors="replace"))
        if not ok:
            failures.append(f"{path.relative_to(root)}: {why}")
    return Proposal("Testador", f"sem testes; conferi a sintaxe de {len(files)} arquivo(s), {len(failures)} com erro",
                    {"aprovado": not failures and bool(files), "falhas": failures, "arquivos": len(files)},
                    6.0 if not failures else 2.0)


def _reviewer(task: dict[str, Any]) -> Proposal:
    root = _target(task)
    issues: list[str] = []
    lint_ok = True
    if any(p.suffix == ".py" for p in _files(root)) and shutil.which("ruff"):
        code, out = _sh(["ruff", "check", "--quiet", "--select", "E9,F", "."], root, LINT_TIMEOUT)
        lint_ok = code == 0
        if not lint_ok:
            issues += out.strip().splitlines()[:10]
    for path in _files(root):
        text = path.read_text(encoding="utf-8", errors="replace")
        if SECRET_RE.search(text):
            issues.append(f"{path.relative_to(root)}: parece ter senha/token escrito no código")
        if text.count("\n") > BIG_FILE_LINES:
            issues.append(f"{path.relative_to(root)}: arquivo grande (> {BIG_FILE_LINES} linhas)")
    secrets = any("senha/token" in i for i in issues)
    approved = lint_ok and not secrets
    return Proposal("Revisor", f"li o código: {len(issues)} ponto(s) de atenção",
                    {"aprovado": approved, "pontos": issues[:15], "falhas": [] if approved else issues[:10]},
                    7.0 if approved else 3.0)


def _cross_review(other: Proposal, task: dict[str, Any]) -> Critique:
    if other.result.get("aprovado"):
        return Critique(0.0, "concordo com a sua aprovação")
    return Critique(1.0, "você achou problema de verdade: levo em conta")


def _merge_review(a: Proposal, b: Proposal) -> dict[str, Any]:
    approved = bool(a.result.get("aprovado")) and bool(b.result.get("aprovado"))
    failures = list(a.result.get("falhas", [])) + list(b.result.get("falhas", []))
    return {"aprovado": approved, "falhas": failures[:12], "testes": a.result.get("testes"),
            "pontos": b.result.get("pontos", []),
            "mensagem": "aprovado pelos dois agentes" if approved else f"reprovado: {len(failures)} problema(s)"}


# ---------------------------------------------------------------- corrigir
# Padrões de erro conhecidos -> (tipo, como extrair o detalhe).
PATTERNS = [
    ("modulo_faltando", re.compile(r"No module named ['\"]?([\w.]+)")),
    ("comando_faltando", re.compile(r"(?:command not found|não encontrado|is not recognized)[:\s]*['\"]?([\w.-]*)")),
    ("sintaxe", re.compile(r'File "([^"]+)", line (\d+).*?SyntaxError: (.+)', re.S)),
    ("lint", re.compile(r"^(.+?\.py):(\d+):\d+: ([A-Z]+\d+)", re.M)),
    ("permissao", re.compile(r"(?:Permission denied|PermissionError|Acesso negado)")),
    ("arquivo_faltando", re.compile(r"(?:No such file or directory|FileNotFoundError)[:\s]*['\"]?([^'\"\n]*)")),
]


def _error_text(task: dict[str, Any]) -> str:
    if task.get("falhas"):
        return "\n".join(task["falhas"])
    log = load_settings().logs_dir / "errors.jsonl"
    try:
        last = json.loads(log.read_text(encoding="utf-8").strip().splitlines()[-1])
        return f"{last.get('error', '')}\n{last.get('trace', '')}"
    except (OSError, ValueError, IndexError):
        return task.get("pedido", "")


def diagnose(text: str) -> list[dict[str, Any]]:
    found = []
    for kind, pattern in PATTERNS:
        match = pattern.search(text)
        if match:
            found.append({"tipo": kind, "detalhe": [g for g in match.groups() if g]})
    return found


def _diagnostician(task: dict[str, Any]) -> Proposal:
    found = diagnose(_error_text(task))
    if not found:
        return Proposal("Diagnosticador", "não reconheci o erro", {"diagnostico": [], "texto": _error_text(task)[-800:]}, 2.0)
    return Proposal("Diagnosticador", "achei: " + ", ".join(f["tipo"] for f in found), {"diagnostico": found}, 6.0)


def _maybe_target(task: dict[str, Any]) -> Path | None:
    try:
        return _target(task)
    except TonyError:
        return None


def _verifier(task: dict[str, Any]) -> Proposal:
    root = _maybe_target(task)
    system_python = shutil.which("python3") or shutil.which("python") or sys.executable
    facts = {"tem_venv": bool(root) and project_python(root) != system_python,
             "tem_ruff": bool(shutil.which("ruff")), "pasta_do_projeto": bool(root and root.is_dir())}
    return Proposal("Verificador", "olhei o ambiente: " + ", ".join(k for k, v in facts.items() if v), {"ambiente": facts}, 4.0)


def _check_diagnosis(other: Proposal, task: dict[str, Any]) -> Critique:
    items = other.result.get("diagnostico")
    if items is None:
        return Critique(0.0, "anotado")
    missing = [i["detalhe"][0] for i in items if i["tipo"] == "comando_faltando" and i["detalhe"]]
    really = [m for m in missing if not shutil.which(m)]
    if missing and not really:
        return Critique(-2.0, f"{missing[0]} existe neste PC: o problema deve ser outro (PATH?)")
    return Critique(1.0 if items else 0.0, "confirmei no ambiente" if items else "nada a confirmar")


def _apply(diag: list[dict[str, Any]], root: Path | None) -> list[dict[str, Any]]:
    """Aplica só correções seguras (dentro da pasta do projeto); o resto vira instrução para a IA."""
    done = []
    has_venv = root is not None and project_python(root) not in (shutil.which("python3"), shutil.which("python"),
                                                                    sys.executable)
    for item in diag:
        kind, detail = item["tipo"], item["detalhe"]
        if kind == "lint" and root is not None and shutil.which("ruff"):
            code, _ = _sh(["ruff", "check", "--fix", "--quiet", "."], root, LINT_TIMEOUT)
            done.append({"tipo": kind, "aplicado": "ruff --fix", "ok": code == 0})
        elif kind == "modulo_faltando" and detail and root is not None and has_venv:
            module = PIP_NAMES.get(detail[0].split(".")[0], detail[0].split(".")[0])
            code, out = _sh([project_python(root), "-m", "pip", "install", module], root, TEST_TIMEOUT)
            done.append({"tipo": kind, "aplicado": f"pip install {module}", "ok": code == 0, "saida": out[-300:]})
        elif kind == "comando_faltando" and detail:
            done.append({"tipo": kind, "sugestao": f'tony "agentes: instala {detail[0]}"'})
        elif kind == "sintaxe":
            done.append({"tipo": kind, "para_a_ia": f"{detail[0]}:{detail[1]} — {detail[2]}"})
        else:
            done.append({"tipo": kind, "para_a_ia": "corrija manualmente: " + " ".join(detail)})
    return done


def run(team: str, task: dict[str, Any]) -> dict[str, Any]:
    if team == "revisar":
        return debate(team, Agent("Testador", _tester, _cross_review), Agent("Revisor", _reviewer, _cross_review),
                      task, _merge_review)
    outcome = debate(team, Agent("Diagnosticador", _diagnostician, _check_diagnosis),
                     Agent("Verificador", _verifier, lambda other, t: Critique(0.0, "anotado")), task,
                     lambda a, b: {**a.result, **b.result})
    diag = outcome["resultado"].get("diagnostico", [])
    actions = _apply(diag, _maybe_target(task)) if diag else []
    message = (f"{sum(1 for a in actions if a.get('ok'))} correção(ões) aplicada(s)" if actions
               else "não reconheci o erro: veja 'texto' e corrija")
    return {**outcome, "resultado": {**outcome["resultado"], "acoes": actions, "mensagem": message}}
