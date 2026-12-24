"""Segundo plano: fila de tarefas, decisão fundo/agora e variáveis da sessão gráfica."""

import json
import os
import threading
import time

import pytest

from tony import cli, jobs, server

WAIT_SECONDS = 5


def _wait_done(queue: jobs.JobQueue, job_id: str) -> dict:
    deadline = time.monotonic() + WAIT_SECONDS
    while time.monotonic() < deadline:
        job = queue.get(job_id)
        if job and job["status"] not in jobs.ACTIVE:
            return job
        time.sleep(0.02)
    raise AssertionError("tarefa não terminou")


def test_job_runs_in_background_and_notifies(tmp_path):
    release = threading.Event()
    notes = []

    def runner(phrase, cwd):
        release.wait(WAIT_SECONDS)
        return {"phrase": phrase, "ok": True, "steps": []}

    queue = jobs.JobQueue(tmp_path / "jobs.json", runner, lambda title, body: notes.append((title, body)))
    job = queue.submit("abre o youtube", "/tmp")
    assert job["status"] == "na_fila" and job["position"] == 1  # voltou antes de executar
    release.set()
    done = _wait_done(queue, job["id"])
    assert done["status"] == "concluida" and done["ok"] is True
    assert notes and "abre o youtube" in notes[0][0] and "Feito" in notes[0][1]
    saved = json.loads((tmp_path / "jobs.json").read_text(encoding="utf-8"))
    assert saved[job["id"]]["status"] == "concluida"


def test_failed_and_crashing_jobs_are_recorded(tmp_path):
    def runner(phrase, cwd):
        if phrase == "quebra":
            raise RuntimeError("bum")
        return {"ok": False, "steps": [{"ok": False, "error": "Não achei"}]}

    queue = jobs.JobQueue(tmp_path / "jobs.json", runner, lambda *a: None)
    failed = _wait_done(queue, queue.submit("abre x", None)["id"])
    crashed = _wait_done(queue, queue.submit("quebra", None)["id"])
    assert failed["status"] == "falhou"
    assert crashed["status"] == "falhou" and "bum" in crashed["result"]["error"]
    assert "result" not in queue.list()[0]  # a lista é resumida


def test_interrupted_jobs_are_marked_on_restart(tmp_path):
    store = tmp_path / "jobs.json"
    store.write_text(json.dumps({"abc123": {"id": "abc123", "phrase": "x", "status": "rodando",
                                            "created": "2026-12-07T10:00:00"}}), encoding="utf-8")
    queue = jobs.JobQueue(store, lambda p, c: {"ok": True}, lambda *a: None)
    assert queue.get("abc123")["status"] == "interrompida"
    assert queue.pending() == 0


def test_history_is_capped(tmp_path, monkeypatch):
    monkeypatch.setattr(jobs, "MAX_KEPT_JOBS", 3)
    queue = jobs.JobQueue(tmp_path / "jobs.json", lambda p, c: {"ok": True}, lambda *a: None)
    ids = [queue.submit(f"abre {i}", None)["id"] for i in range(5)]
    _wait_done(queue, ids[-1])
    assert len(queue.list(50)) <= 3


@pytest.mark.parametrize("phrase,answer", [
    ("lê a tela", True), ("abre o youtube e mostra os links", True), ("que horas são", True),
    ("frase sem sentido nenhum", True), ("abre o youtube", False), ("toca lofi", False),
    ("aumenta o volume", False),
])
def test_needs_answer(phrase, answer):
    assert jobs.needs_answer(phrase) is answer


def test_cli_background_decision(tmp_path, monkeypatch):
    monkeypatch.setenv("TONY_HOME", str(tmp_path))
    assert cli._wants_background("abre o youtube", None) == ("abre o youtube", False)
    assert cli._wants_background("abre o youtube", "fundo") == ("abre o youtube", True)
    assert cli._wants_background("em segundo plano, abre o youtube", None) == ("abre o youtube", True)
    assert cli._wants_background("abre o youtube em segundo plano", None) == ("abre o youtube", True)
    assert cli._wants_background("lê a tela", "fundo") == ("lê a tela", False)  # leitura responde na hora
    (tmp_path / "modo_fundo").write_text("1")
    assert cli._wants_background("toca lofi", None) == ("toca lofi", True)
    assert cli._wants_background("toca lofi", "agora") == ("toca lofi", False)


def test_cli_flags_route_to_background(tmp_path, monkeypatch):
    monkeypatch.setenv("TONY_HOME", str(tmp_path))
    seen = {}

    def fake_submit(settings, phrase, cwd=None):
        seen["phrase"] = phrase
        return {"ok": True, "job": {"id": "a1b2c3", "position": 1}}

    monkeypatch.setattr(cli.client, "submit", fake_submit)
    monkeypatch.setattr("tony.updater.maybe_auto_update", lambda settings: None)
    assert cli.main(["--fundo", "abre", "o", "youtube"]) == 0
    assert seen["phrase"] == "abre o youtube"


def test_session_env_only_whitelisted(monkeypatch):
    monkeypatch.setenv("WAYLAND_DISPLAY", "original")
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.delenv("TONY_EVIL", raising=False)
    path = os.environ["PATH"]
    server.apply_session_env({"WAYLAND_DISPLAY": "wayland-9", "TONY_EVIL": "x", "DISPLAY": "a\nb", "PATH": "/x"})
    assert os.environ["WAYLAND_DISPLAY"] == "wayland-9"
    assert "TONY_EVIL" not in os.environ
    assert os.environ["DISPLAY"] == ":0"
    assert os.environ["PATH"] == path
    server.apply_session_env("não é dict")  # ignorado sem erro
