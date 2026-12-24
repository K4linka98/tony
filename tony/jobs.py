"""Tarefas em segundo plano: a frase entra numa fila e o pedido volta na hora.

O servidor executa as tarefas uma de cada vez (o motor tem um único navegador),
guarda o resultado em ~/.tony/jobs.json e avisa o usuário com uma notificação
do sistema quando cada tarefa termina.
"""

from __future__ import annotations

import json
import queue
import secrets
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from tony.log import get_logger
from tony.parser import parse

LOG = get_logger("jobs")
MAX_KEPT_JOBS = 50
NOTIFY_TIMEOUT_SECONDS = 5
# Estados de uma tarefa que ainda não terminou.
ACTIVE = ("na_fila", "rodando")

# Ações cujo resultado a IA precisa ler: uma frase com alguma delas roda na hora, mesmo no modo fundo.
# Ações cujo resultado a IA PRECISA ver (leituras, diagnósticos): estas nunca vão para o segundo plano.
# frozenset = conjunto imutável.
RESULT_ACTIONS = frozenset({
    "unknown", "help", "page_info", "ocr", "extract", "read_file", "list_files", "screenshot", "game_shot", "window_shot",
    "read_page", "read_text", "read_links", "read_buttons", "read_forms", "read_images", "read_tables",
    "read_accessibility", "list_tabs", "find_files", "grep_files", "file_info", "disk_usage",
    "largest_files", "recent_files", "net_status", "ping", "site_check", "dns_lookup", "wifi_list",
    "net_devices", "open_ports", "net_diagnose", "net_troubleshoot", "list_activated", "clock",
    "volume_get", "knowledge_summary",
    # jogo: a IA joga em ciclo (print -> ação -> print); se a ação fosse para a fila, o print
    # seguinte poderia sair antes dela. Ações de jogo são curtas (no máximo 30 s).
    "game_act", "game_look", "game_list", "game_select",
    # tela / estudo / consultas do Minecraft: a IA precisa do resultado para decidir o próximo passo
    "screen_scan", "screen_click", "screen_wait", "app_study", "mc_find", "mc_where", "mc_command",
    # mundo do Minecraft: a IA lê o resumo da varredura / o caminho do backup / a conferência da obra
    "mc_scan", "mc_backup", "mc_build", "mc_build_undo",
    "vision_see", "vision_describe",
    # loop da IA: tira print -> olha -> guarda -> manda apagar. O apagar responde na hora.
    "delete_screenshot",
    # equipe de agentes: a IA precisa do resumo do debate para continuar
    "agents", "agents_status", "agents_toggle",
})

Runner = Callable[[str, "str | None"], dict[str, Any]]


# Diz se a frase deve esperar a resposta em vez de virar tarefa em segundo plano.
def needs_answer(phrase: str) -> bool:
    """True se a frase pede algo que a IA precisa ver (leitura, diagnóstico, frase não entendida)."""
    return any(action.kind in RESULT_ACTIONS for action in parse(phrase))


def _summary(result: dict[str, Any]) -> str:
    if result.get("ok"):
        return "Feito ✅"
    failed = next((s for s in result.get("steps", []) if not s.get("ok")), {})
    return f"Falhou ❌ {failed.get('error') or result.get('error') or ''}".strip()


# Notificação na área de trabalho quando uma tarefa termina. Nunca quebra (é só um aviso).
def notify(title: str, body: str) -> None:
    """Notificação do sistema; nunca levanta erro (é só um aviso)."""
    if sys.platform.startswith("linux") and shutil.which("notify-send"):
        cmd = ["notify-send", "--app-name=Tony", title, body[:300]]
    elif sys.platform == "darwin":
        script = "on run argv\n display notification (item 2 of argv) with title (item 1 of argv)\nend run"
        cmd = ["osascript", "-e", script, title, body[:300]]
    else:
        return
    try:
        subprocess.run(cmd, capture_output=True, timeout=NOTIFY_TIMEOUT_SECONDS, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        LOG.info("Notificação falhou: %s", exc)


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


# Guarda só as 50 tarefas mais recentes no histórico, sem nunca apagar uma que ainda está rodando.
def _trim(jobs: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Mantém as MAX_KEPT_JOBS mais recentes, mas nunca descarta tarefa na fila ou rodando."""
    ordered = sorted(jobs.items(), key=lambda kv: kv[1]["created"])
    finished = [job_id for job_id, job in ordered if job.get("status") not in ACTIVE]
    drop = set(finished[: max(0, len(ordered) - MAX_KEPT_JOBS)])
    return {job_id: job for job_id, job in ordered if job_id not in drop}


# Fila com UM trabalhador (thread): as tarefas rodam uma de cada vez, na ordem em que chegaram.
# O histórico fica em disco (jobs.json) para sobreviver a reinícios.
class JobQueue:
    """Fila de tarefas com um único trabalhador e histórico em disco."""

    def __init__(self, store: Path, runner: Runner, notifier: Callable[[str, str], None] = notify) -> None:
        self.store = store
        self.runner = runner
        self.notifier = notifier
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()  # duas gravações ao mesmo tempo usavam o mesmo .tmp
        self._queue: queue.Queue[str | None] = queue.Queue()
        self._jobs: dict[str, dict[str, Any]] = self._load()
        self._worker = threading.Thread(target=self._work, daemon=True)
        self._worker.start()

    # ------------------------------------------------------------ persistência
    def _load(self) -> dict[str, dict[str, Any]]:
        try:
            jobs = json.loads(self.store.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(jobs, dict):
            return {}
        # tarefas cortadas por um desligamento não ficam "rodando" para sempre
        return {job_id: ({**job, "status": "interrompida", "finished": _now()} if job.get("status") in ACTIVE else job)
                for job_id, job in jobs.items() if isinstance(job, dict) and "created" in job}

    def _save(self) -> None:
        with self._lock:
            self._jobs = _trim(self._jobs)
            data = json.dumps(self._jobs, ensure_ascii=False, default=str)
        with self._write_lock:
            try:
                self.store.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.store.with_suffix(".tmp")
                tmp.write_text(data, encoding="utf-8")
                tmp.replace(self.store)
            except OSError as exc:
                LOG.warning("Não consegui gravar %s: %s", self.store, exc)

    # ------------------------------------------------------------ API
    # Coloca uma frase na fila e devolve na hora o id da tarefa.
    def submit(self, phrase: str, cwd: str | None) -> dict[str, Any]:
        job_id = secrets.token_hex(3)
        job = {"id": job_id, "phrase": phrase, "cwd": cwd, "status": "na_fila", "created": _now()}
        with self._lock:
            self._jobs[job_id] = job
            position = sum(1 for j in self._jobs.values() if j["status"] in ACTIVE)
        self._save()
        self._queue.put(job_id)
        return {**job, "position": position}

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return dict(job) if job else None

    def list(self, limit: int = 10) -> list[dict[str, Any]]:
        with self._lock:
            jobs = sorted(self._jobs.values(), key=lambda j: j["created"], reverse=True)[:limit]
            return [{k: v for k, v in job.items() if k != "result"} for job in jobs]

    def pending(self) -> int:
        with self._lock:
            return sum(1 for j in self._jobs.values() if j["status"] in ACTIVE)

    def close(self) -> None:
        self._queue.put(None)

    # ------------------------------------------------------------ trabalhador
    def _set(self, job_id: str, **fields: Any) -> None:
        with self._lock:
            self._jobs[job_id] = {**self._jobs.get(job_id, {"id": job_id, "created": _now()}), **fields}
        self._save()

    # Laço do trabalhador: pega a próxima tarefa da fila, roda, guarda o resultado.
    def _work(self) -> None:
        while True:
            job_id = self._queue.get()
            if job_id is None:
                return
            job = self.get(job_id)
            if job:
                self._run(job)

    def _run(self, job: dict[str, Any]) -> None:
        self._set(job["id"], status="rodando", started=_now())
        started = time.monotonic()
        try:
            result = self.runner(job["phrase"], job.get("cwd"))
        except Exception as exc:  # a fila nunca pode morrer
            LOG.exception("Tarefa %s quebrou", job["id"])
            result = {"phrase": job["phrase"], "ok": False, "error": f"Erro interno: {exc}"}
        self._set(job["id"], status="concluida" if result.get("ok") else "falhou", finished=_now(),
                  seconds=round(time.monotonic() - started, 1), ok=bool(result.get("ok")), result=result)
        self.notifier(f"Tony: {job['phrase'][:60]}", _summary(result))
