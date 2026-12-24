"""Equipe de programação: Construtor e Arquiteto.

COMO LER ESTE ARQUIVO (para aprender):
- Escrever código de verdade precisa de um "cérebro" de IA. Para NÃO gastar tokens da IA
  que chamou o Tony, os agentes usam um modelo LOCAL (Ollama) quando o PC tem um:
  o Construtor pede o código "direto ao ponto"; o Arquiteto pede "com cuidado" (funções,
  tratamento de erro). Cada um testa o código do OUTRO (compila? roda a checagem de sintaxe?)
  e o juiz fica com o melhor. Só o caminho do arquivo volta para a IA.
- Sem modelo local, os agentes montam o projeto (pasta + arquivo inicial + teste) e devolvem
  um pedido CURTO para a IA escrever só o miolo — a revisão roda depois, sozinha.
Variáveis: TONY_OLLAMA_URL (padrão http://127.0.0.1:11434), TONY_OLLAMA_MODEL (escolhe o modelo).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path
from typing import Any

from tony.agents import Agent, Critique, Proposal, debate
from tony.config import load_settings
from tony.errors import TonyError
from tony.textutil import fold

OLLAMA_URL = os.environ.get("TONY_OLLAMA_URL", "http://127.0.0.1:11434")
GENERATE_TIMEOUT = 600
CHECK_TIMEOUT = 30
MODEL_MEMORY_SHARE = 0.6  # um modelo pode ocupar no máximo 60% da RAM
# Linguagem -> (extensão, como chamar no texto para o modelo).
LANGS = {"python": ("py", "Python 3"), "javascript": ("js", "JavaScript (Node.js)"),
         "html": ("html", "HTML com CSS e JavaScript num arquivo só"), "bash": ("sh", "Bash")}
# Modelos preferidos para código (o primeiro que existir no Ollama).
PREFERRED_MODELS = ("coder", "code", "qwen", "deepseek", "llama", "mistral", "gemma")
STARTERS = {
    "python": 'def main() -> None:\n    """TODO: {task}"""\n    raise NotImplementedError\n\n\nif __name__ == "__main__":\n    main()\n',
    "javascript": "// TODO: {task}\nfunction main() {{\n  throw new Error('não implementado');\n}}\n\nmain();\n",
    "html": "<!DOCTYPE html>\n<html lang=\"pt-BR\">\n<head><meta charset=\"utf-8\"><title>{task}</title></head>\n"
            "<body>\n  <!-- TODO: {task} -->\n</body>\n</html>\n",
    "bash": "#!/usr/bin/env bash\nset -euo pipefail\n# TODO: {task}\n",
}


def detect_language(request: str) -> str:
    folded = fold(request)
    if re.search(r"\b(?:html|site|pagina|landing|css)\b", folded):
        return "html"
    if re.search(r"\b(?:javascript|node|nodejs|js|typescript)\b", folded):
        return "javascript"
    if re.search(r"\b(?:bash|shell|sh)\b", folded):
        return "bash"
    return "python"


def _project_dir(task: dict[str, Any]) -> Path:
    if task.get("pasta"):
        folder = Path(task["pasta"]).expanduser()
    else:
        named = re.search(r"\b(?:chamad[oa]|nome)\s+[\"']?([\w-]+)", task["pedido"], re.I)
        slug = named.group(1) if named else "-".join(re.findall(r"\w+", fold(task["pedido"]))[1:5]) or "projeto"
        folder = load_settings().output / "projetos" / slug
    folder.mkdir(parents=True, exist_ok=True)
    return folder


# ---------------------------------------------------------------- modelo local (Ollama)
def total_memory() -> int:
    """Memória RAM total em bytes (0 = não consegui descobrir)."""
    if sys.platform == "win32":
        import ctypes

        kilobytes = ctypes.c_ulonglong(0)
        ok = ctypes.windll.kernel32.GetPhysicallyInstalledSystemMemory(ctypes.byref(kilobytes))
        return kilobytes.value * 1024 if ok else 0
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (ValueError, OSError):
        return 0


def local_model() -> str | None:
    """Nome do modelo local a usar, ou None se não houver Ollama rodando com algum modelo."""
    try:
        with urllib.request.urlopen(f"{OLLAMA_URL}/api/tags", timeout=2) as response:
            models = json.loads(response.read()).get("models", [])
        # Modelo quase do tamanho da memória trava o PC: só entram os que cabem com folga.
        limit = total_memory() * MODEL_MEMORY_SHARE
        names = [m["name"] for m in models if not limit or m.get("size", 0) <= limit]
    except (OSError, ValueError, KeyError):
        return None
    wanted = os.environ.get("TONY_OLLAMA_MODEL")  # escolha explícita do usuário vale sempre
    if wanted and models:
        return wanted
    if not names:
        return None
    for hint in PREFERRED_MODELS:
        for name in names:
            if hint in name.lower():
                return name
    return names[0]


def _generate(model: str, prompt: str, temperature: float) -> str:
    body = json.dumps({"model": model, "prompt": prompt, "stream": False,
                       "options": {"temperature": temperature}}).encode()
    request = urllib.request.Request(f"{OLLAMA_URL}/api/generate", data=body,
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=GENERATE_TIMEOUT) as response:
            return json.loads(response.read()).get("response", "")
    except (OSError, ValueError) as exc:
        raise TonyError(f"O modelo local não respondeu: {exc}", "Confira se o Ollama está rodando.") from exc


def extract_code(text: str) -> str:
    blocks = re.findall(r"```[\w+-]*\n(.*?)```", text, re.S)
    return (max(blocks, key=len) if blocks else text).strip() + "\n"


# ---------------------------------------------------------------- conferir código
def check_code(lang: str, code: str) -> tuple[bool, str]:
    """Checagem de sintaxe sem rodar o programa: (passou?, motivo)."""
    if lang == "python":
        try:
            compile(code, "main.py", "exec")
            return True, "compila"
        except SyntaxError as exc:
            return False, f"erro de sintaxe na linha {exc.lineno}: {exc.msg}"
    if lang == "html":
        ok = "<html" in code.lower() or "<body" in code.lower()
        return ok, "HTML válido" if ok else "não parece HTML"
    tool = {"javascript": ["node", "--check"], "bash": ["bash", "-n"]}[lang]
    if not shutil.which(tool[0]):
        return True, f"sem {tool[0]} para conferir"
    with tempfile.NamedTemporaryFile("w", suffix="." + LANGS[lang][0], delete=False, encoding="utf-8") as fh:
        fh.write(code)
    try:
        proc = subprocess.run([*tool, fh.name], capture_output=True, text=True, timeout=CHECK_TIMEOUT, check=False)
    finally:
        Path(fh.name).unlink(missing_ok=True)
    return proc.returncode == 0, "sintaxe ok" if proc.returncode == 0 else proc.stderr.strip()[-300:]


def _quality_bonus(lang: str, code: str) -> float:
    bonus = 0.0
    if lang == "python":
        bonus += 1.0 if re.search(r"^\s*def\s", code, re.M) else 0.0
        bonus += 0.5 if "try:" in code or "raise " in code else 0.0
    if "TODO" in code or "NotImplementedError" in code:
        bonus -= 2.0
    return bonus


# ---------------------------------------------------------------- os dois agentes
_PROMPTS = {
    "Construtor": ("Escreva SÓ o código {lang} completo e funcional, direto ao ponto, para: {task}. "
                   "Sem explicações fora do código.", 0.2),
    "Arquiteto": ("Escreva SÓ o código {lang} completo para: {task}. Organize em funções pequenas, trate erros "
                  "e entradas inválidas, e comente em português. Sem explicações fora do código.", 0.5),
}


def _coder(name: str, lang: str, model: str | None):
    def propose(task: dict[str, Any]) -> Proposal:
        if model is None:
            code = STARTERS[lang].format(task=task["pedido"].replace("\n", " ")[:120])
            return Proposal(name, "sem modelo local: preparei o arquivo inicial", {"codigo": code, "lang": lang}, 3.0)
        template, temperature = _PROMPTS[name]
        code = extract_code(_generate(model, template.format(lang=LANGS[lang][1], task=task["pedido"]), temperature))
        ok, why = check_code(lang, code)
        return Proposal(name, f"escrevi {code.count(chr(10))} linhas ({why})",
                        {"codigo": code, "lang": lang, "sintaxe_ok": ok}, (6.0 if ok else 2.0) + _quality_bonus(lang, code))

    def critique(other: Proposal, task: dict[str, Any]) -> Critique:
        code = other.result.get("codigo", "")
        if not code:
            return Critique(-3.0, "você não escreveu nada")
        ok, why = check_code(lang, code)
        return Critique(0.5 if ok else -3.0, f"testei o seu: {why}")

    return Agent(name, propose, critique)


def run(team: str, task: dict[str, Any]) -> dict[str, Any]:
    lang = detect_language(task["pedido"])
    model = local_model()
    outcome = debate(team, _coder("Construtor", lang, model), _coder("Arquiteto", lang, model), task)
    if model and not outcome["resultado"].get("codigo"):
        # O modelo local caiu (pouca memória, por exemplo): plano B = preparar o projeto para a IA.
        model = None
        outcome = debate(team, _coder("Construtor", lang, None), _coder("Arquiteto", lang, None), task)
        outcome["conversa"].insert(0, "O modelo local falhou: preparamos o projeto para a IA escrever.")
    chosen = outcome["resultado"]
    folder = _project_dir(task)
    target = folder / f"main.{LANGS[lang][0]}"
    if not chosen.get("codigo"):
        return {**outcome, "resultado": {"erro": "Nenhum agente conseguiu escrever o código.", "pasta": str(folder)}}
    target.write_text(chosen["codigo"], encoding="utf-8")
    result: dict[str, Any] = {"pasta": str(folder), "arquivo": str(target), "linguagem": lang}
    if model:
        result.update(modelo_local=model, mensagem=f"código escrito pelo modelo local em {target}")
    else:
        result.update(precisa_da_ia=True, mensagem=f"projeto pronto em {folder}; falta o miolo do código",
                      proximo=f'Escreva o código em {target} e rode: tony "agentes: revisa \'{folder}\'"')
    return {**outcome, "resultado": result}
