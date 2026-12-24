"""Testes da equipe de agentes (agents*.py): roteamento, debate, liga/desliga e cada equipe."""

import io
import os
import time
from pathlib import Path

import pytest

from tony import agents, agents_code, agents_control, agents_quality, agents_research, agents_route, agents_upkeep
from tony.actions import Action
from tony.agents import Agent, Critique, Proposal
from tony.parser import parse


@pytest.fixture(autouse=True)
def tony_home(tmp_path, monkeypatch):
    monkeypatch.setenv("TONY_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("TONY_OUTPUT_DIR", str(tmp_path / "out"))
    monkeypatch.setenv("TONY_AUTO_UPDATE", "0")
    return tmp_path


# ---------------------------------------------------------------- frases e roteamento
@pytest.mark.parametrize(("phrase", "kind"), [
    ("agentes: pesquisa python asyncio", "agents"),
    ("agentes, programa um script que soma dois números e depois testa", "agents"),
    ("pede pros agentes limparem o lixo", "agents"),
    ("agentes", "agents_status"),
    ("quais são os agentes", "agents_status"),
    ("liga os agentes", "agents_toggle"),
    ("desliga os agentes de limpeza", "agents_toggle"),
    ("agentes desligar logs", "agents_toggle"),
])
def test_phrases_reach_the_team(phrase, kind):
    actions = parse(phrase)
    assert len(actions) == 1 and actions[0].kind == kind


def test_agents_phrase_is_not_split_into_steps():
    actions = parse("agentes: programa um jogo da velha e depois testa e limpa o lixo")
    assert [a.kind for a in actions] == ["agents"]
    assert actions[0].params["request"].startswith("programa um jogo")


def test_normal_phrases_still_work():
    assert parse("abre o youtube")[0].kind != "agents"
    assert parse("pesquisa gatos")[0].kind == "search"


def test_toggle_team_name():
    action = parse("desliga os agentes de limpeza")[0]
    assert action.params == {"on": False, "team": "limpar"}


@pytest.mark.parametrize(("request_text", "teams"), [
    ("pesquisa sobre python asyncio", ["pesquisar"]),
    ("programa um script que soma", ["programar", "revisar"]),
    ("programa um script e depois testa e limpa o lixo", ["programar", "revisar", "limpar"]),
    ("vê os logs", ["logs"]),
    ("corrige os erros", ["corrigir"]),
    ("abre o youtube", ["controlar"]),
    ("instala o programa vlc", ["pesquisar"]),
    ("abre o programa kate", ["controlar"]),
    ("cria um programa de notas", ["programar", "revisar"]),
])
def test_route_picks_teams_in_order(request_text, teams):
    assert [s["equipe"] for s in agents_route.route(request_text)] == teams


def test_route_research_modes():
    install = agents_route.route("instala o vlc")[0]
    assert install["modo"] == "instalar" and install["alvo"] == "vlc"
    download = agents_route.route("baixa https://exemplo.com/a.zip")[0]
    assert download["modo"] == "baixar" and download["alvo"] == "https://exemplo.com/a.zip"
    search = agents_route.route("pesquisa sobre o python asyncio")[0]
    assert search["modo"] == "buscar" and search["alvo"] == "python asyncio"


def test_route_finds_folder():
    assert agents_route.route("revisa a pasta ~/projetos/app")[0]["pasta"] == "~/projetos/app"
    assert agents_route.route("revisa ~/projetos/app")[0]["pasta"] == "~/projetos/app"
    assert agents_route.route("revisa '/home/x/Área de trabalho/app'")[0]["pasta"] == "/home/x/Área de trabalho/app"
    assert "pasta" not in agents_route.route("baixa https://exemplo.com/a.zip")[0]


# ---------------------------------------------------------------- debate e liga/desliga
def test_debate_picks_best_after_cross_critique():
    weak = Agent("A", lambda t: Proposal("A", "fiz", {"v": "a"}, 6.0), lambda o, t: Critique(-5.0, "o seu é ruim"))
    strong = Agent("B", lambda t: Proposal("B", "fiz", {"v": "b"}, 5.0), lambda o, t: Critique(0.0, "ok"))
    outcome = agents.debate("teste", weak, strong, {})
    assert outcome["resultado"] == {"v": "a"}  # B levou -5 da crítica de A
    assert outcome["decisao"] == "A" and len(outcome["conversa"]) == 5


def test_debate_survives_a_broken_agent():
    def boom(task):
        raise RuntimeError("quebrei")

    broken = Agent("A", boom, lambda o, t: Critique(0.0, "ok"))
    fine = Agent("B", lambda t: Proposal("B", "fiz", {"v": 1}, 5.0), lambda o, t: Critique(0.0, "ok"))
    assert agents.debate("teste", broken, fine, {})["resultado"] == {"v": 1}


def test_toggle_persists_and_blocks_team():
    agents.toggle(False, "limpar")
    assert not agents.is_enabled("limpar") and agents.is_enabled("logs")
    result = agents.run_sync("limpa o lixo")
    assert result["equipes"][0]["pulada"]
    agents.toggle(False)
    with pytest.raises(agents.TonyError):
        agents.run_sync("vê os logs")
    agents.toggle(True)
    assert agents.is_enabled("limpar")


def test_status_lists_14_agents():
    teams = agents.status()["equipes"]
    assert len(teams) == 7 and sum(len(t["agentes"]) for t in teams) == 14


# ---------------------------------------------------------------- pesquisa
BING_HTML = ('<h2><a href="https://www.bing.com/ck/a?!&amp;u=a1aHR0cHM6Ly9kb2NzLnB5dGhvbi5vcmcv&amp;ntb=1">'
             'Python <b>docs</b></a></h2><h2><a href="https://exemplo.com/x">Exemplo</a></h2>')


def test_bing_results_are_unwrapped(monkeypatch):
    monkeypatch.setattr(agents_research, "http_get", lambda url, **k: BING_HTML.encode())
    results = agents_research.bing_search("python")
    assert results[0] == {"titulo": "Python docs", "url": "https://docs.python.org/"}


def test_search_debate_ranks_shared_domains_first(monkeypatch):
    monkeypatch.setattr(agents_research, "bing_search", lambda q: [
        {"titulo": "x", "url": "https://x.com/1"}, {"titulo": "py", "url": "https://docs.python.org/a"}])
    monkeypatch.setattr(agents_research, "reference_search", lambda q: [
        {"titulo": "py2", "url": "https://docs.python.org/b"}])
    monkeypatch.setattr(agents_research, "link_alive", lambda url: True)
    outcome = agents_research.run("pesquisar", {"modo": "buscar", "alvo": "python"})
    assert outcome["resultado"]["resultados"][0]["url"] == "https://docs.python.org/a"
    assert outcome["resultado"]["concordam_em"] == ["docs.python.org"]


def test_results_about_the_subject_come_first():
    generic = {"titulo": "Python.org", "url": "https://python.org/"}
    exact = {"titulo": "Asyncio no Python", "url": "https://exemplo.com/asyncio"}
    merged = agents_research._merge_search(Proposal("A", "", {"resultados": [generic, exact]}),
                                           Proposal("B", "", {"resultados": []}), "python asyncio")
    assert merged["resultados"] == [exact, generic]


def test_fake_exe_is_thrown_away(tmp_path):
    fake = tmp_path / "setup.exe"
    fake.write_bytes(b"<!DOCTYPE html><html>login</html>")
    critique = agents_research._verify_file(Proposal("Explorador", "", {"arquivo": str(fake)}), {})
    assert critique.delta < 0 and not fake.exists()


def test_install_needing_admin_is_not_run(monkeypatch):
    monkeypatch.setattr(agents_research, "_run", lambda *a, **k: pytest.fail("não pode rodar"))
    result = agents_research._execute_install({"gerenciador": "pacman", "pacote": "vlc", "admin": True,
                                               "comando": ["sudo", "pacman", "-S", "vlc"]})
    assert result["precisa_admin"] and result["comando"] == "sudo pacman -S vlc"


# ---------------------------------------------------------------- programação
def test_code_without_local_model_prepares_project(monkeypatch):
    monkeypatch.setattr(agents_code, "local_model", lambda: None)
    outcome = agents_code.run("programar", {"pedido": "programa um script chamado soma que soma números"})
    result = outcome["resultado"]
    assert result["precisa_da_ia"] and Path(result["arquivo"]).name == "main.py"
    assert Path(result["pasta"]).name == "soma"


def test_code_with_local_model_keeps_the_valid_candidate(monkeypatch):
    replies = {0.2: "```python\ndef soma(a, b)\n    return a + b\n```",  # Construtor: erro de sintaxe
               0.5: "```python\ndef soma(a, b):\n    return a + b\n```"}  # Arquiteto: ok
    monkeypatch.setattr(agents_code, "local_model", lambda: "modelo-teste")
    monkeypatch.setattr(agents_code, "_generate", lambda model, prompt, temperature: replies[temperature])
    outcome = agents_code.run("programar", {"pedido": "programa uma função soma"})
    assert outcome["decisao"] == "Arquiteto"
    assert "def soma(a, b):" in Path(outcome["resultado"]["arquivo"]).read_text()


def test_code_falls_back_when_local_model_dies(monkeypatch):
    def dead(model, prompt, temperature):
        raise agents.TonyError("O modelo local não respondeu")

    monkeypatch.setattr(agents_code, "local_model", lambda: "modelo-teste")
    monkeypatch.setattr(agents_code, "_generate", dead)
    result = agents.run_sync("programa um script chamado soma que soma números")
    assert result["ok"] and [r["equipe"] for r in result["equipes"]] == ["programar"]
    assert result["equipes"][0]["resultado"]["precisa_da_ia"]


def test_model_bigger_than_memory_is_ignored(monkeypatch):
    listing = b'{"models": [{"name": "coder-gigante", "size": 15000}, {"name": "llama-leve", "size": 4000}]}'
    monkeypatch.delenv("TONY_OLLAMA_MODEL", raising=False)
    monkeypatch.setattr(agents_code.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(listing))
    monkeypatch.setattr(agents_code, "total_memory", lambda: 16000)
    assert agents_code.local_model() == "llama-leve"
    monkeypatch.setattr(agents_code, "total_memory", lambda: 5000)
    assert agents_code.local_model() is None


def test_windows_installer_is_ascii():
    """PowerShell 5 lê .ps1 sem BOM como ANSI: um travessão viraria aspas e quebraria o script."""
    (Path(__file__).parents[1] / "install.ps1").read_bytes().decode("ascii")


def test_check_code_languages():
    assert agents_code.check_code("python", "x = 1\n")[0]
    assert not agents_code.check_code("python", "def x(:\n")[0]
    assert agents_code.check_code("html", "<html></html>")[0]


# ---------------------------------------------------------------- revisão e correção
def test_review_fails_on_secret_and_syntax(tmp_path):
    project = tmp_path / "proj"
    project.mkdir()
    (project / "main.py").write_text('SENHA = "supersecreta123"\ndef ok(:\n')
    result = agents_quality.run("revisar", {"pasta": str(project)})["resultado"]
    assert result["aprovado"] is False and result["falhas"]


def test_review_passes_clean_project(tmp_path):
    project = tmp_path / "proj"
    project.mkdir()
    (project / "main.py").write_text("def soma(a, b):\n    return a + b\n")
    assert agents_quality.run("revisar", {"pasta": str(project)})["resultado"]["aprovado"] is True


def test_review_refuses_whole_home():
    with pytest.raises(agents.TonyError):
        agents_quality._target({"pasta": str(Path.home())})


def test_diagnose_known_errors():
    found = agents_quality.diagnose("ModuleNotFoundError: No module named 'requests'")
    assert found[0] == {"tipo": "modulo_faltando", "detalhe": ["requests"]}
    syntax = agents_quality.diagnose('File "a.py", line 3\n    x(\nSyntaxError: invalid syntax')
    assert syntax[0]["tipo"] == "sintaxe"


def test_fix_team_hands_logic_errors_to_ai(tmp_path):
    project = tmp_path / "proj"
    project.mkdir()
    task = {"pasta": str(project), "falhas": ['File "main.py", line 2\nSyntaxError: invalid syntax']}
    result = agents_quality.run("corrigir", task)["resultado"]
    assert result["acoes"][0]["para_a_ia"].startswith("main.py:2")


def test_pipeline_review_then_fix_then_review(tmp_path):
    project = tmp_path / "proj"
    project.mkdir()
    (project / "main.py").write_text("def ok(:\n")
    result = agents.run_sync(f"revisa a pasta {project}")
    assert [r["equipe"] for r in result["equipes"]] == ["revisar", "corrigir", "revisar"]
    assert result["ok"] is False


def test_folder_reaches_every_team(tmp_path, monkeypatch):
    """A pasta do pedido chega às equipes que entram depois (senão corrigem o projeto errado)."""
    seen = []

    def fake_team(team, task, runner):
        seen.append((team, task.get("pasta")))
        return {"equipe": team, "resultado": {"aprovado": team != "revisar"}}

    monkeypatch.setattr(agents, "_run_team", fake_team)
    agents.run_sync(f"revisa a pasta {tmp_path}")
    assert seen == [("revisar", str(tmp_path)), ("corrigir", str(tmp_path)), ("revisar", str(tmp_path))]


def test_tester_does_not_open_tests_inside_tests(tmp_path, monkeypatch):
    (tmp_path / "test_x.py").write_text("def test_x():\n    assert True\n")
    monkeypatch.setenv(agents_quality.NESTED_ENV, "1")
    monkeypatch.setattr(agents_quality, "_sh", lambda *a, **k: pytest.fail("não pode abrir outro teste"))
    monkeypatch.setattr(agents_quality.shutil, "which", lambda name: None)
    assert agents_quality._tester({"pasta": str(tmp_path)}).result["aprovado"] is True


# ---------------------------------------------------------------- logs e limpeza
def test_logs_team_counts_tony_errors(tony_home, monkeypatch):
    logs = tony_home / "home" / "logs"
    logs.mkdir(parents=True)
    (logs / "errors.jsonl").write_text('{"action": "open_app", "error": "não achei o app 12"}\n' * 3)
    monkeypatch.setattr(agents_upkeep, "_system_log_lines", lambda: [])
    result = agents_upkeep.run("logs", {})["resultado"]
    assert result["problemas"][0]["vezes"] == 3


def test_cleanup_respects_inspector_veto(tony_home, tmp_path):
    shots = tony_home / "out" / "screenshots"
    shots.mkdir(parents=True)
    old, new = shots / "velho.png", shots / "novo.png"
    old.write_bytes(b"x" * 10)
    new.write_bytes(b"y" * 10)
    past = time.time() - 3600
    os.utime(old, (past, past))
    project = tmp_path / "proj"
    (project / "__pycache__").mkdir(parents=True)
    (project / "__pycache__" / "a.pyc").write_bytes(b"z")
    (project / ".git" / "__pycache__").mkdir(parents=True)
    result = agents_upkeep.run("limpar", {"pasta": str(project)})["resultado"]
    assert not old.exists() and new.exists()  # o recente foi vetado
    assert not (project / "__pycache__").exists()
    assert (project / ".git" / "__pycache__").exists()  # dentro de .git: vetado
    assert result["apagados"] >= 2


def test_inspector_vetoes_outside_paths(tmp_path):
    outside = tmp_path / "documento.txt"
    outside.write_text("importante")
    assert agents_upkeep.safe_to_delete(outside, [tmp_path / "permitida"], now=time.time() + 9999)[0] is False


# ---------------------------------------------------------------- controle do PC
def test_left_side_vetoes_dangerous_command():
    problems = agents_control.risks([Action("run_command", {"command": "rm -rf ~"}, "executa rm -rf ~")])
    assert problems and "perigoso" in problems[0]


def test_control_runs_steps_and_retries_once():
    calls = []

    def runner(action):
        calls.append(action.kind)
        return {"ok": len(calls) > 1, "result": {"feito": True}, "error": "falhou"}

    outcome = agents_control.run({"pedido": "espera 1 segundo", "frase": "espera 1 segundo"}, runner)
    assert outcome["resultado"]["aprovado"] is True
    assert outcome["resultado"]["passos"][0]["tentativas"] == 2


def test_control_never_repeats_risky_steps():
    calls = []

    def runner(action):
        calls.append(action.kind)
        return {"ok": False, "error": "falhou"}

    result = agents_control.execute([Action("run_command", {"command": "git push"}, "executa git push")], runner)
    assert calls == ["run_command"] and result["aprovado"] is False


def test_control_veto_blocks_execution():
    outcome = agents_control.run({"pedido": "x", "frase": "blablabla sem sentido nenhum"},
                                 lambda a: pytest.fail("não pode executar"))
    assert outcome["resultado"]["aprovado"] is False and "vetou" in outcome["resultado"]["erro"]
