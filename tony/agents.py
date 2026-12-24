"""Equipe de agentes do Tony: 7 equipes com 2 agentes cada, que debatem antes de entregar.

COMO LER ESTE ARQUIVO (para aprender):
- Um AGENTE aqui não é uma IA: é um trabalhador em Python, com UMA estratégia própria.
  Por isso a equipe não gasta tokens: só a resposta final (curta) volta para a IA.
- Cada equipe tem 2 agentes com estratégias DIFERENTES (ex.: um busca no Bing, o outro na
  Wikipédia/GitHub). Os dois fazem a proposta deles, depois cada um CRITICA a do outro
  (debate) e o "juiz" escolhe a melhor — ou junta as duas quando concordam.
- Os agentes ficam "dormindo" (não rodam nada, não gastam nada) até alguém pedir:
  tony "agentes: pesquisa python asyncio". O Tony escolhe a equipe certa (agents_route.py).
- O usuário pode desligar a equipe toda ou uma equipe só (fica salvo em ~/.tony/agentes.json).

Arquivos da equipe:
  agents.py           <- este: o debate, liga/desliga e o maestro que chama as equipes
  agents_route.py     <- lê o pedido e escolhe as equipes
  agents_research.py  <- pesquisar, baixar e instalar
  agents_code.py      <- programar
  agents_quality.py   <- revisar/testar e ver erros/corrigir
  agents_upkeep.py    <- logs e limpeza do lixo
  agents_control.py   <- controlar o PC (lado direito age, lado esquerdo confere)
"""

from __future__ import annotations

import json
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tony.config import load_settings
from tony.errors import TonyError
from tony.log import get_logger

LOG = get_logger("agents")

# As 7 equipes: chave -> (nome bonito, agente 1, agente 2, o que fazem).
TEAMS: dict[str, tuple[str, str, str, str]] = {
    "programar": ("Programação", "Construtor", "Arquiteto", "escrevem código e criam projetos"),
    "pesquisar": ("Pesquisa e downloads", "Explorador", "Bibliotecário", "buscam, baixam e instalam"),
    "revisar": ("Revisão e testes", "Testador", "Revisor", "rodam os testes e revisam o código"),
    "corrigir": ("Erros e correções", "Diagnosticador", "Verificador", "acham a causa do erro e corrigem"),
    "logs": ("Logs", "Leitor do Tony", "Leitor do sistema", "procuram problemas nos registros"),
    "limpar": ("Limpeza", "Faxineiro", "Fiscal", "tiram o lixo que sobrou, sem apagar nada importante"),
    "controlar": ("Controle do PC", "Lado direito", "Lado esquerdo",
                  "direito: braço, olho e cérebro que agem; esquerdo: braço, olho e cérebro que conferem"),
}
# Máximo de falas da conversa devolvidas à IA (o resto fica só no log): economiza tokens.
MAX_TALK_LINES = 8


# ---------------------------------------------------------------- liga/desliga (~/.tony/agentes.json)
def _state_file() -> Path:
    return load_settings().home / "agentes.json"


def load_state() -> dict[str, Any]:
    """{'ligados': bool, 'desligadas': [equipes desligadas]} — padrão: tudo ligado (dormindo)."""
    try:
        data = json.loads(_state_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    return {"ligados": bool(data.get("ligados", True)), "desligadas": list(data.get("desligadas", []))}


def _save_state(state: dict[str, Any]) -> None:
    path = _state_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def toggle(on: bool, team: str | None = None) -> dict[str, Any]:
    """Liga/desliga a equipe toda (team=None) ou uma equipe só."""
    state = load_state()
    if team is None:
        state = {**state, "ligados": on, "desligadas": [] if on else state["desligadas"]}
    else:
        if team not in TEAMS:
            raise TonyError(f"Não existe a equipe '{team}'.", "Equipes: " + ", ".join(TEAMS))
        off = [t for t in state["desligadas"] if t != team] + ([] if on else [team])
        state = {**state, "ligados": state["ligados"] or on, "desligadas": off}
    _save_state(state)
    return status()


def status() -> dict[str, Any]:
    state = load_state()
    teams = []
    for key, (name, a, b, what) in TEAMS.items():
        enabled = state["ligados"] and key not in state["desligadas"]
        teams.append({"equipe": key, "nome": name, "agentes": [a, b], "faz": what,
                      "estado": "dormindo (acorda quando pedirem)" if enabled else "desligada"})
    return {"ligados": state["ligados"], "equipes": teams,
            "como_usar": 'tony "agentes: <pedido>"  |  tony "desliga os agentes de limpeza"'}


def is_enabled(team: str) -> bool:
    state = load_state()
    return state["ligados"] and team not in state["desligadas"]


# ---------------------------------------------------------------- o debate
@dataclass(frozen=True)
class Proposal:
    """O que um agente propõe: um resumo, o resultado, uma nota (0 a 10) e as provas."""
    agent: str
    summary: str
    result: dict[str, Any] = field(default_factory=dict)
    score: float = 0.0
    evidence: tuple[str, ...] = ()


@dataclass(frozen=True)
class Critique:
    """A opinião de um agente sobre a proposta do OUTRO: ajuste na nota + o porquê."""
    delta: float
    text: str


@dataclass(frozen=True)
class Agent:
    """Um agente = um nome + como ele propõe + como ele critica a proposta do colega."""
    name: str
    propose: Callable[[dict[str, Any]], Proposal]
    critique: Callable[[Proposal, dict[str, Any]], Critique]


# Junta as duas propostas quando os agentes concordam (cada equipe pode dar a sua forma de juntar).
Merger = Callable[[Proposal, Proposal], "dict[str, Any] | None"]


def debate(team: str, first: Agent, second: Agent, task: dict[str, Any],
           merge: Merger | None = None) -> dict[str, Any]:
    """Os 2 agentes propõem (ao mesmo tempo), criticam um ao outro e o juiz decide."""
    with ThreadPoolExecutor(max_workers=2) as pool:
        fa, fb = pool.submit(_safe_propose, first, task), pool.submit(_safe_propose, second, task)
        pa, pb = fa.result(), fb.result()
    ca = _safe_critique(first, pb, task)   # o 1º opina sobre a proposta do 2º
    cb = _safe_critique(second, pa, task)  # o 2º opina sobre a proposta do 1º
    score_a, score_b = pa.score + cb.delta, pb.score + ca.delta
    talk = [
        f"{first.name}: {pa.summary}",
        f"{second.name}: {pb.summary}",
        f"{first.name} sobre {second.name}: {ca.text}",
        f"{second.name} sobre {first.name}: {cb.text}",
    ]
    merged = merge(pa, pb) if merge else None
    if merged is not None:
        decision, result = "as duas propostas juntas (concordaram)", merged
    elif score_a >= score_b:
        decision, result = first.name, pa.result
    else:
        decision, result = second.name, pb.result
    talk.append(f"Juiz: escolhi {decision} (notas {score_a:.1f} x {score_b:.1f}).")
    LOG.info("[%s] %s", team, " | ".join(talk))
    return {"equipe": team, "decisao": decision,
            "notas": {first.name: round(score_a, 1), second.name: round(score_b, 1)},
            "resultado": result, "conversa": talk[:MAX_TALK_LINES]}


def _safe_propose(agent: Agent, task: dict[str, Any]) -> Proposal:
    try:
        return agent.propose(task)
    except TonyError as exc:
        return Proposal(agent.name, f"não consegui: {exc.message}", {"erro": exc.message, "dica": exc.hint}, 0.0)
    except Exception as exc:  # noqa: BLE001 — um agente com defeito não derruba a equipe
        LOG.exception("Agente %s falhou", agent.name)
        return Proposal(agent.name, f"falhei ({type(exc).__name__})", {"erro": str(exc)[:300]}, 0.0)


def _safe_critique(agent: Agent, other: Proposal, task: dict[str, Any]) -> Critique:
    try:
        return agent.critique(other, task)
    except Exception as exc:  # noqa: BLE001 — sem crítica, a nota fica como está
        LOG.warning("Crítica de %s falhou: %s", agent.name, exc)
        return Critique(0.0, "não consegui avaliar")


# ---------------------------------------------------------------- o maestro
# Que módulo cuida de cada equipe (o "controlar" é especial: precisa do engine para agir).
_TEAM_MODULES = {"programar": "agents_code", "pesquisar": "agents_research", "revisar": "agents_quality",
                 "corrigir": "agents_quality", "logs": "agents_upkeep", "limpar": "agents_upkeep"}


def run_sync(request: str, cwd: str | None = None, control_runner: Any = None) -> dict[str, Any]:
    """Escolhe as equipes para o pedido e roda uma depois da outra (o resultado de uma vai para a próxima)."""
    from tony import agents_route

    if not load_state()["ligados"]:
        raise TonyError("A equipe de agentes está desligada.", 'Ligue com: tony "liga os agentes"')
    queue = list(agents_route.route(request))
    results: list[dict[str, Any]] = []
    context: dict[str, Any] = {"cwd": cwd}
    # A pasta citada no pedido vale para TODAS as equipes, inclusive as que entram depois na fila
    # (sem isso, "corrigir" cairia na pasta atual e mexeria no projeto errado).
    folder = next((step["pasta"] for step in queue if step.get("pasta")), None)
    if folder:
        context["pasta"] = folder
    fixes_left = 1  # no máximo 1 rodada de "corrigir e revisar de novo" (evita laço infinito)
    while queue:
        step = queue.pop(0)
        team = step["equipe"]
        if not is_enabled(team):
            results.append({"equipe": team, "pulada": "equipe desligada pelo usuário"})
            continue
        outcome = _run_team(team, {**step, **context, "pedido": request}, control_runner)
        results.append(outcome)
        context = {**context, **_handoff(team, outcome)}
        approved = (outcome.get("resultado") or {}).get("aprovado", True)
        if team == "programar" and (outcome.get("resultado") or {}).get("precisa_da_ia") and queue \
                and queue[0]["equipe"] == "revisar":
            queue.pop(0)  # o miolo do código é da IA: a revisão roda quando ela pedir
        if team == "revisar" and approved is False and fixes_left and is_enabled("corrigir"):
            fixes_left -= 1
            queue = [{"equipe": "corrigir"}, {"equipe": "revisar"}, *queue]
    return {"pedido": request, "ok": all(_team_ok(r) for r in results), "equipes": results,
            "resumo": " | ".join(_one_line(r) for r in results)}


def _run_team(team: str, task: dict[str, Any], control_runner: Any) -> dict[str, Any]:
    if team == "controlar":
        from tony import agents_control

        return agents_control.run(task, control_runner)
    module = __import__(f"tony.{_TEAM_MODULES[team]}", fromlist=["run"])
    return module.run(team, task)


# O que uma equipe passa para a próxima (ex.: a pasta do projeto criado vai para a revisão).
def _handoff(team: str, outcome: dict[str, Any]) -> dict[str, Any]:
    result = outcome.get("resultado") or {}
    out: dict[str, Any] = {}
    if result.get("pasta"):
        out["pasta"] = result["pasta"]
    if team == "revisar":
        out["falhas"] = result.get("falhas", [])
    return out


def _team_ok(result: dict[str, Any]) -> bool:
    if "pulada" in result:
        return True
    res = result.get("resultado") or {}
    return not res.get("erro") and res.get("aprovado", True) is not False


def _one_line(result: dict[str, Any]) -> str:
    if "pulada" in result:
        return f"{result['equipe']}: pulada"
    res = result.get("resultado") or {}
    note = res.get("mensagem") or res.get("erro") or result.get("decisao", "")
    return f"{result['equipe']}: {str(note)[:120]}"
