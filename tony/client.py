"""Cliente do servidor local: garante que ele esteja rodando e envia frases.

Assim, `tony "busca X"` e depois `tony "clica no primeiro resultado"`
usam o MESMO navegador, mesmo sendo dois processos separados.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from typing import Any

from tony.config import SESSION_ENV_KEYS, Settings, code_id
from tony.log import get_logger

LOG = get_logger("client")
# Tempos: até 20 s para o servidor subir; até 16 min para uma frase longa terminar.
START_TIMEOUT_SECONDS = 20
REQUEST_TIMEOUT_SECONDS = 960
SPAWN_LOCK_STALE_SECONDS = 30


# "Daemon" = programa que fica rodando em segundo plano. Este erro diz que o servidor do Tony não respondeu.
class DaemonUnavailable(RuntimeError):
    pass


# O servidor grava host e porta num arquivo JSON ao subir; o cliente lê esse arquivo para saber onde conectar.
def _state(settings: Settings) -> dict[str, Any] | None:
    try:
        return json.loads(settings.daemon_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _token(settings: Settings) -> str:
    try:
        return settings.token_file.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


# Faz uma requisição HTTP ao servidor local, com o token secreto no cabeçalho Authorization.
# Só a própria pessoa (que lê ~/.tony/token) consegue mandar comandos.
def _request(settings: Settings, method: str, path: str, payload: dict | None = None,
             timeout: float = 3.0) -> dict[str, Any]:
    state = _state(settings)
    if not state:
        raise DaemonUnavailable("servidor não está rodando")
    url = f"http://{state['host']}:{state['port']}{path}"
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": f"Bearer {_token(settings)}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        try:
            return json.loads(body)
        except ValueError:
            raise DaemonUnavailable(f"HTTP {exc.code}: {body[:200]}") from exc
    except (urllib.error.URLError, ConnectionError, TimeoutError, OSError) as exc:
        raise DaemonUnavailable(str(exc)) from exc


def status(settings: Settings) -> dict[str, Any] | None:
    try:
        return _request(settings, "GET", "/status")
    except DaemonUnavailable:
        return None


# Inicia o servidor em segundo plano. O "lock" (arquivo-trava) evita que dois clientes subam dois servidores.
def _spawn_daemon(settings: Settings) -> None:
    settings.logs_dir.mkdir(parents=True, exist_ok=True)
    lock = settings.home / "spawn.lock"
    try:
        if lock.exists() and time.time() - lock.stat().st_mtime < SPAWN_LOCK_STALE_SECONDS:
            return  # outro processo já está subindo o servidor
        lock.write_text(str(os.getpid()), encoding="utf-8")
    except OSError:
        pass
    log = open(settings.logs_dir / "daemon.log", "ab")  # noqa: SIM115 — herdado pelo filho
    kwargs: dict[str, Any] = {"stdin": subprocess.DEVNULL, "stdout": log, "stderr": log}
    if sys.platform == "win32":
        kwargs["creationflags"] = (subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
                                   | subprocess.CREATE_NO_WINDOW)
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen([sys.executable, "-I", "-m", "tony", "serve", "--daemon"], **kwargs)
    log.close()


# Copia variáveis da sessão gráfica (DISPLAY, WAYLAND_DISPLAY...) para o servidor saber em qual tela agir.
def _session_env() -> dict[str, str]:
    return {k: os.environ[k] for k in SESSION_ENV_KEYS if os.environ.get(k)}


def _start_server(settings: Settings, current: dict[str, Any] | None) -> None:
    """Sobe o servidor: pelo serviço fixo, se existir; senão um servidor avulso."""
    from tony import service

    if service.is_installed() and service.restart():
        return
    if current:
        stop(settings)
        time.sleep(1.5)
    _spawn_daemon(settings)


# Garante um servidor rodando com o código ATUAL: se o código mudou (atualização), reinicia.
# Depois espera, checando a cada 0,25 s, até ele responder.
def ensure_daemon(settings: Settings) -> dict[str, Any]:
    current = status(settings)
    if current and current.get("code") == code_id():
        return current
    if current:  # código foi atualizado: reinicia o servidor com a versão nova
        LOG.info("Código mudou (%s -> %s): reiniciando servidor", current.get("code"), code_id())
    _start_server(settings, current)
    deadline = time.monotonic() + START_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        time.sleep(0.25)
        current = status(settings)
        if current and current.get("code") == code_id():
            try:
                (settings.home / "spawn.lock").unlink()
            except OSError:
                pass
            return current
    raise DaemonUnavailable(f"o servidor não respondeu em {START_TIMEOUT_SECONDS}s (veja ~/.tony/logs/daemon.log)")


# Manda uma frase e espera o resultado completo.
def run(settings: Settings, phrase: str, cwd: str | None = None) -> dict[str, Any]:
    ensure_daemon(settings)
    return _request(settings, "POST", "/run", {"phrase": phrase, "cwd": cwd or os.getcwd(), "env": _session_env()},
                    timeout=REQUEST_TIMEOUT_SECONDS)


def submit(settings: Settings, phrase: str, cwd: str | None = None) -> dict[str, Any]:
    """Põe a frase na fila do servidor e volta na hora com o id da tarefa."""
    ensure_daemon(settings)
    return _request(settings, "POST", "/jobs", {"phrase": phrase, "cwd": cwd or os.getcwd(), "env": _session_env()},
                    timeout=10)


def jobs(settings: Settings, job_id: str | None = None) -> dict[str, Any]:
    return _request(settings, "GET", f"/jobs/{job_id}" if job_id else "/jobs", timeout=5)


# Pede para o servidor desligar; devolve False se ele já não estava rodando.
def stop(settings: Settings) -> bool:
    try:
        _request(settings, "POST", "/shutdown", {})
        return True
    except DaemonUnavailable:
        return False
