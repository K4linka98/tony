"""Servidor HTTP local do Tony (também é o "daemon" que mantém o navegador aberto).

Segurança:
- Escuta só em 127.0.0.1 por padrão (nunca na rede).
- Toda requisição exige `Authorization: Bearer <token>`; o token fica em
  ~/.tony/token com permissão só do dono.

Endpoints:
  GET  /status            -> {"ok": true, "version": ..., "browser_open": ...}
  POST /run   {"phrase": "abre o youtube", "cwd": "/pasta/atual"}
  POST /jobs  {"phrase": ..., "cwd": ...}  -> tarefa em segundo plano (responde na hora com o id)
  GET  /jobs  |  GET /jobs/<id>            -> lista / resultado das tarefas
  POST /shutdown
"""

from __future__ import annotations

import asyncio
import hmac
import json
import os
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from tony import __version__
from tony.config import DAEMON_IDLE_SECONDS, SESSION_ENV_KEYS, Settings, code_id
from tony.engine import Engine
from tony.jobs import JobQueue
from tony.log import get_logger

LOG = get_logger("server")
# Pedidos maiores que 1 MB são recusados (proteção contra abuso).
MAX_BODY_BYTES = 1_000_000
RUN_TIMEOUT_SECONDS = 900


# Recebe do cliente as variáveis da sessão gráfica, aceitando só as da lista e só textos curtos (segurança).
def apply_session_env(env: Any) -> None:
    """Atualiza só as variáveis gráficas permitidas (texto curto, sem quebra de linha)."""
    if not isinstance(env, dict):
        return
    for key in SESSION_ENV_KEYS:
        value = env.get(key)
        if isinstance(value, str) and value and len(value) < 512 and "\n" not in value and "\0" not in value:
            os.environ[key] = value


# Token secreto: gerado uma vez com o módulo secrets e salvo com permissão só do dono (0o600).
def load_or_create_token(settings: Settings) -> str:
    path = settings.token_file
    if path.exists():
        token = path.read_text(encoding="utf-8").strip()
        if token:
            return token
    settings.home.mkdir(parents=True, exist_ok=True)
    token = secrets.token_urlsafe(32)
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(token)
    return token


# Servidor HTTP local (só em 127.0.0.1, ou seja, só este PC acessa). Mantém o navegador aberto entre frases.
# Usa um loop asyncio numa thread separada para rodar o motor.
class TonyServer:
    def __init__(self, settings: Settings, host: str = "127.0.0.1", port: int = 0,
                 idle_seconds: float | None = DAEMON_IDLE_SECONDS) -> None:
        self.settings = settings
        self.token = load_or_create_token(settings)
        self.idle_seconds = idle_seconds
        self.last_activity = time.monotonic()
        self.busy = 0
        self._busy_lock = threading.Lock()
        self.code = code_id()
        self.loop = asyncio.new_event_loop()
        self.engine: Engine | None = None
        self._loop_thread = threading.Thread(target=self._run_loop, daemon=True)
        self.httpd = ThreadingHTTPServer((host, port), self._handler_class())
        self.httpd.daemon_threads = True
        self.jobs = JobQueue(settings.home / "jobs.json", self.run_phrase)

    # ------------------------------------------------------------ loop asyncio
    def _run_loop(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.engine = Engine(self.settings)
        self.loop.run_forever()

    def run_phrase(self, phrase: str, cwd: str | None) -> dict[str, Any]:
        assert self.engine is not None
        future = asyncio.run_coroutine_threadsafe(self.engine.run(phrase, cwd), self.loop)
        return future.result(timeout=RUN_TIMEOUT_SECONDS)

    def mark_busy(self, delta: int) -> None:
        with self._busy_lock:
            self.busy += delta
            self.last_activity = time.monotonic()

    # ------------------------------------------------------------ HTTP
    # Cria a classe que responde cada rota HTTP (/status, /run, /jobs...). Toda rota confere o token antes.
    def _handler_class(self):
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args: Any) -> None:  # silencia stdout
                LOG.info("http %s", fmt % args)

            def _send(self, status: int, data: dict[str, Any]) -> None:
                body = json.dumps(data, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _authorized(self) -> bool:
                header = self.headers.get("Authorization", "")
                supplied = header[7:] if header.startswith("Bearer ") else ""
                if supplied and hmac.compare_digest(supplied, server.token):
                    return True
                self._send(401, {"error": "Token inválido ou ausente."})
                return False

            def do_GET(self) -> None:  # noqa: N802
                if not self._authorized():
                    return
                route = self.path.rstrip("/")
                if route == "/status":
                    browser_open = bool(server.engine and server.engine.browser.is_open)
                    self._send(200, {"ok": True, "version": __version__, "code": server.code,
                                     "pid": os.getpid(), "browser_open": browser_open,
                                     "persistent": server.idle_seconds is None,
                                     "pending_jobs": server.jobs.pending()})
                elif route == "/jobs":
                    self._send(200, {"ok": True, "jobs": server.jobs.list(20)})
                elif route.startswith("/jobs/"):
                    job = server.jobs.get(route[len("/jobs/"):])
                    self._send(200 if job else 404, {"ok": True, "job": job} if job else
                               {"ok": False, "error": "Tarefa não encontrada.", "hint": "Veja `tony tarefas`."})
                else:
                    self._send(404, {"error": "Rota não existe."})

            def do_POST(self) -> None:  # noqa: N802
                if not self._authorized():
                    return
                length = int(self.headers.get("Content-Length") or 0)
                if length > MAX_BODY_BYTES:
                    self._send(413, {"error": "Requisição grande demais."})
                    return
                try:
                    payload = json.loads(self.rfile.read(length) or b"{}")
                except json.JSONDecodeError:
                    self._send(400, {"error": "JSON inválido."})
                    return
                route = self.path.rstrip("/")
                if route == "/shutdown":
                    self._send(200, {"ok": True, "stopping": True})
                    threading.Thread(target=server.stop, daemon=True).start()
                    return
                if route not in ("/run", "/tony", "/jobs"):
                    self._send(404, {"error": "Rota não existe."})
                    return
                phrase = str(payload.get("phrase") or payload.get("command") or "").strip()
                if not phrase:
                    self._send(400, {"error": "Campo 'phrase' vazio."})
                    return
                apply_session_env(payload.get("env"))
                if route == "/jobs":
                    server.mark_busy(0)
                    self._send(202, {"ok": True, "background": True, "job": server.jobs.submit(phrase, payload.get("cwd"))})
                    return
                server.mark_busy(+1)
                try:
                    result = server.run_phrase(phrase, payload.get("cwd"))
                    self._send(200, result)
                except Exception as exc:  # noqa: BLE001
                    LOG.exception("Erro interno ao executar '%s'", phrase)
                    self._send(500, {"ok": False, "error": f"Erro interno: {exc}",
                                     "hint": "Veja `tony erros` ou ~/.tony/logs/tony.log."})
                finally:
                    server.mark_busy(-1)

        return Handler

    # ------------------------------------------------------------ ciclo de vida
    @property
    def port(self) -> int:
        return self.httpd.server_address[1]

    def _write_state(self) -> None:
        state = {"pid": os.getpid(), "host": self.httpd.server_address[0], "port": self.port, "version": __version__}
        self.settings.daemon_file.write_text(json.dumps(state), encoding="utf-8")

    # Desliga o servidor sozinho depois de um tempo sem uso (a não ser no modo segundo plano).
    def _idle_watch(self) -> None:
        while self.idle_seconds:
            time.sleep(15)
            if self.busy == 0 and self.jobs.pending() == 0 and time.monotonic() - self.last_activity > self.idle_seconds:
                LOG.info("Sem uso há %ss — encerrando servidor", self.idle_seconds)
                self.stop()
                return

    def serve_forever(self) -> None:
        self._loop_thread.start()
        while self.engine is None:
            time.sleep(0.01)
        self._write_state()
        if self.idle_seconds:
            threading.Thread(target=self._idle_watch, daemon=True).start()
        LOG.info("Servidor Tony em http://%s:%s", *self.httpd.server_address[:2])
        try:
            self.httpd.serve_forever(poll_interval=0.5)
        finally:
            self._cleanup()

    def stop(self) -> None:
        self.httpd.shutdown()

    def _cleanup(self) -> None:
        self.jobs.close()
        if self.engine is not None:
            try:
                asyncio.run_coroutine_threadsafe(self.engine.shutdown(), self.loop).result(timeout=20)
            except Exception as exc:  # noqa: BLE001
                LOG.warning("Erro ao fechar navegador: %s", exc)
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.httpd.server_close()
        try:
            state = json.loads(self.settings.daemon_file.read_text(encoding="utf-8"))
            if state.get("pid") == os.getpid():
                self.settings.daemon_file.unlink()
        except (OSError, ValueError):
            pass
