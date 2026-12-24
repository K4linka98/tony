"""Equipe de controle do PC: Lado direito e Lado esquerdo.

COMO LER ESTE ARQUIVO (para aprender):
- LADO DIREITO (braço, olho e cérebro direitos): transforma o pedido em passos do Tony
  (o mesmo parser das frases normais) e EXECUTA cada passo.
- LADO ESQUERDO (braço, olho e cérebro esquerdos): confere o plano ANTES (tem passo que o
  Tony não entendeu? comando perigoso tipo "rm -rf"?) e pode VETAR. Depois de cada passo,
  o olho esquerdo confere o resultado: se falhou e repetir é seguro, manda tentar mais uma vez;
  se abriu um programa, olha se a janela dele apareceu.
- Os dois debatem: o plano só roda se o esquerdo não vetar.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from tony.actions import Action
from tony.agents import Agent, Critique, Proposal, debate
from tony.errors import TonyError

# Passos que o lado esquerdo nunca deixa rodar por conta própria.
VETO_KINDS = {"unknown", "allow_keyboard", "block_keyboard", "agents", "agents_toggle"}
DANGEROUS_COMMAND = re.compile(
    r"(?:\brm\s+-[a-z]*r[a-z]*f|\brm\s+-[a-z]*f[a-z]*r|\bmkfs|\bdd\s+if=|\bformat\s+[a-z]:|\bshutdown\b|\breboot\b|"
    r"\bdel\s+/[sq]|\brd\s+/s|:\(\)\s*\{|chmod\s+-R\s+777\s+/|>\s*/dev/sd|\bdiskpart\b)", re.I)
WINDOW_KINDS = {"open_app", "focus_window", "game_launch"}
WINDOW_SETTLE_SECONDS = 1.5
# Só estes passos podem ser repetidos quando falham: ler, abrir e procurar não têm efeito dobrado.
# Cliques, teclas, comandos, downloads e envios NÃO: podem ter funcionado pela metade.
RETRY_KINDS = {"navigate", "reload", "search", "focus_window", "open_app", "wait", "clock", "read_text", "page_info",
               "ocr", "extract", "read_file", "list_files", "find_files", "screenshot", "window_shot", "screen_scan",
               "net_status", "ping", "site_check", "dns_lookup", "volume_get"}

Runner = Callable[[Action], dict[str, Any]]


def _plan(task: dict[str, Any]) -> list[Action]:
    from tony.parser import parse

    return [a for a in parse(task.get("frase") or task["pedido"]) if not a.kind.startswith("agents")]


def _right_propose(task: dict[str, Any]) -> Proposal:
    actions = _plan(task)
    if not actions:
        return Proposal("Lado direito", "não achei nenhum passo para fazer", {}, 0.0)
    steps = [{"passo": a.source, "acao": a.kind} for a in actions]
    return Proposal("Lado direito", f"vou fazer {len(actions)} passo(s): " + ", ".join(a.kind for a in actions),
                    {"plano": steps}, 6.0)


def risks(actions: list[Action]) -> list[str]:
    found = []
    for action in actions:
        if action.kind in VETO_KINDS:
            found.append(f"'{action.source}': " + ("não entendi esse passo" if action.kind == "unknown"
                                                   else "precisa do usuário"))
        command = str(action.params.get("command", ""))
        if action.kind == "run_command" and DANGEROUS_COMMAND.search(command):
            found.append(f"comando perigoso: {command[:80]}")
    return found


def _left_propose(task: dict[str, Any]) -> Proposal:
    problems = risks(_plan(task))
    if problems:
        return Proposal("Lado esquerdo", "VETO: " + "; ".join(problems), {"veto": problems}, 8.0)
    return Proposal("Lado esquerdo", "conferi o plano: nada perigoso", {"veto": []}, 5.0)


def _right_on_left(other: Proposal, task: dict[str, Any]) -> Critique:
    return Critique(0.0, "aceito o veto" if other.result.get("veto") else "combinado, vou executar")


def _left_on_right(other: Proposal, task: dict[str, Any]) -> Critique:
    return Critique(0.0 if other.result.get("plano") else -2.0, "plano claro" if other.result.get("plano")
                    else "sem plano não tem o que fazer")


def _window_check(action: Action) -> str | None:
    """Olho esquerdo: depois de abrir/focar um programa, a janela dele está na frente?"""
    if action.kind not in WINDOW_KINDS:
        return None
    try:
        from tony.game_input import active_window_title

        time.sleep(WINDOW_SETTLE_SECONDS)
        title = (active_window_title() or "").lower()
    except Exception:  # noqa: BLE001 — conferência é só informativa
        return None
    wanted = str(action.params.get("name") or action.params.get("title") or "").lower()
    if not wanted or not title:
        return None
    return "vi a janela na frente" if wanted.split()[0] in title else f"a janela da frente é '{title[:60]}'"


def execute(actions: list[Action], runner: Runner) -> dict[str, Any]:
    """Braço direito executa; olho esquerdo confere cada passo e repete 1 vez os que são seguros."""
    log: list[dict[str, Any]] = []
    for action in actions:
        step = runner(action)
        tries = 1
        if not step.get("ok") and action.kind in RETRY_KINDS:
            time.sleep(1)
            step, tries = runner(replace(action)), 2
        seen = _window_check(action) if step.get("ok") else None
        log.append({"passo": action.source, "ok": bool(step.get("ok")), "tentativas": tries,
                    **({"olho_esquerdo": seen} if seen else {}),
                    **({"erro": step.get("error"), "dica": step.get("hint")} if not step.get("ok") else {}),
                    **({"resultado": step.get("result")} if step.get("ok") and step.get("result") else {})})
        if not step.get("ok"):
            break
    ok = bool(log) and all(s["ok"] for s in log) and len(log) == len(actions)
    return {"passos": log, "aprovado": ok,
            "mensagem": f"{sum(s['ok'] for s in log)}/{len(actions)} passo(s) feitos e conferidos"}


def run(task: dict[str, Any], runner: Runner | None) -> dict[str, Any]:
    if runner is None:
        raise TonyError("O controle do PC precisa do Tony rodando.", 'Use: tony "agentes: abre o youtube"')
    outcome = debate("controlar", Agent("Lado direito", _right_propose, _right_on_left),
                     Agent("Lado esquerdo", _left_propose, _left_on_right), task,
                     lambda a, b: {**a.result, **b.result})
    veto = outcome["resultado"].get("veto")
    if veto:
        return {**outcome, "resultado": {"aprovado": False, "erro": "O lado esquerdo vetou: " + "; ".join(veto),
                                         "dica": "Reformule o pedido ou peça ao usuário."}}
    return {**outcome, "resultado": execute(_plan(task), runner)}
