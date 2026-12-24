"""Liberar o teclado/mouse virtual quando o Kaspersky (KESL) o bloqueia.

Caminho usado: a ferramenta OFICIAL do próprio Kaspersky, `kesl-control`, para parar (ou
religar) a tarefa de Prevenção de ataques BadUSB. É uma ação de administrador: o usuário
confirma e digita a senha na janela do sistema (pkexec/sudo). O Tony NUNCA mata o processo
do antivírus, não falsifica identidade de hardware e não mexe nos arquivos dele — só usa a
chave de liga/desliga que o fabricante expõe. Reversível com `tony bloquear-teclado`.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from typing import Any

from tony.errors import TonyError
from tony.log import get_logger

LOG = get_logger("kaspersky")
# Ferramenta oficial de linha de comando do Kaspersky para Linux.
KESL = "kesl-control"
BADUSB_TASK = "Bad_USB"
PROBE_TIMEOUT = 8
CONTROL_TIMEOUT = 30


def installed() -> bool:
    return bool(shutil.which(KESL))


# Roda o kesl-control. root=True pede a senha do USUÁRIO numa janela do sistema (pkexec) ou no terminal (sudo).
# O Tony nunca guarda nem digita essa senha.
def _control(*args: str, root: bool = False) -> subprocess.CompletedProcess[str]:
    base: list[str] = []
    if root:
        if shutil.which("pkexec"):
            base = ["pkexec"]  # janela gráfica pedindo a senha do usuário
        elif shutil.which("sudo"):
            base = ["sudo"]
    return subprocess.run([*base, KESL, *args], capture_output=True, text=True, timeout=CONTROL_TIMEOUT)


# Palavras de "em execução" em vários idiomas do Kaspersky (o kesl-control traduz o estado).
# Guardamos trechos minúsculos: comparamos por "contém", então "exec" cobre "execução"/"executando".
_RUNNING_HINTS = ("start", "running", "exec", "iniciad", "ativ", "en cours", "en ejec")


def _is_running(state: str) -> bool:
    low = state.strip().lower()
    return any(hint in low for hint in _RUNNING_HINTS)


# Lê a lista de tarefas do Kaspersky e acha a BadUSB. IMPORTANTE p/ outros PCs: o kesl-control traduz os
# RÓTULOS dos campos (Nome/Name, Tipo/Type, Estado/State), mas NÃO traduz o valor do tipo "BadUSB" — então
# é por ele que localizamos a tarefa, e assim funciona em Kaspersky em qualquer idioma.
def badusb_task() -> dict[str, Any] | None:
    """{'id', 'state'} da tarefa BadUSB, ou None se o Kaspersky não estiver aqui."""
    if not installed():
        return None
    try:
        out = _control("--get-task-list").stdout
    except (OSError, subprocess.SubprocessError):
        return None
    # Cada tarefa começa numa linha SEM recuo (o nome); os campos vêm indentados. Quebramos antes de cada uma.
    for block in re.split(r"(?m)^(?=\S)", out):
        if re.search(r"(?mi)^\s*(?:Tipo|Type|Typ|Тип)\s*:\s*BadUSB\b", block):
            task_id = re.search(r"(?mi)^\s*ID\s*:\s*(\d+)", block)
            state = re.search(r"(?mi)^\s*(?:Estado|State|Status|État|Статус)\s*:\s*(.+?)\s*$", block)
            return {"id": task_id.group(1) if task_id else BADUSB_TASK,
                    "state": state.group(1).strip() if state else "?"}
    return None


# Teste REAL: aperta Caps Lock com o teclado virtual e vê se o LED mudou.
# try/finally garante que o Caps Lock volta ao estado original mesmo se algo falhar no meio.
def input_works() -> bool | None:
    """Testa de verdade se uma tecla virtual chega ao sistema (LED do Caps Lock). None = não dá para saber."""
    import glob
    import time

    from tony import uinput

    leds = glob.glob("/sys/class/leds/*capslock*/brightness")
    if not leds or not uinput.available():
        return None
    path = leds[0]
    try:
        with open(path) as fh:
            before = fh.read().strip()
        uinput.keys([58], True)  # Caps Lock
        uinput.keys([58], False)
        time.sleep(0.3)
        with open(path) as fh:
            changed = fh.read().strip() != before
    except OSError:
        return None
    finally:
        try:
            uinput.keys([58], True)  # devolve o Caps Lock ao estado original
            uinput.keys([58], False)
        except OSError:
            pass
    return changed


# Junta tudo num diagnóstico: Kaspersky instalado? BadUSB ligado? Teclado virtual funciona?
def status() -> dict[str, Any]:
    task = badusb_task()
    data: dict[str, Any] = {"kaspersky_instalado": installed(), "badusb": task}
    works = input_works()
    if works is not None:
        data["teclado_virtual_funciona"] = works
    if task and _is_running(task.get("state", "")) and works is False:
        data["diagnostico"] = ("O Kaspersky (BadUSB) está bloqueando o teclado virtual do Tony. "
                               "Libere com `tony liberar-teclado`.")
    return data


# Liga ou desliga a tarefa BadUSB pelo comando oficial. Se o Kaspersky recusar, explica o que fazer.
def _set_badusb(stop: bool) -> dict[str, Any]:
    if not installed():
        raise TonyError("O Kaspersky (kesl-control) não está neste PC.", "Nada a fazer: o teclado não é bloqueado por ele.")
    task = badusb_task()
    task_id = task["id"] if task else BADUSB_TASK
    action = "--stop-task" if stop else "--start-task"
    result = _control(action, task_id, root=True)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()[:300]
        raise TonyError(f"O Kaspersky recusou {action} {task_id}: {detail}",
                        "Confirme a senha na janela, ou faça pelo app do Kaspersky "
                        "(Configurações → Prevenção de ataques BadUSB).")
    LOG.info("BadUSB %s via kesl-control", "parado" if stop else "religado")
    return {"badusb": badusb_task()}


# "tony liberar-teclado": só age se o teclado virtual estiver mesmo bloqueado, e testa de novo no fim.
# **outcome "espalha" as chaves de um dicionário dentro de outro.
def allow_keyboard() -> dict[str, Any]:
    """Para a tarefa BadUSB pelo kesl-control (pede a senha do usuário). Reversível."""
    if input_works() is True:
        return {"ok": True, "message": "O teclado virtual já funciona — nada a mudar.", "badusb": badusb_task()}
    outcome = _set_badusb(stop=True)
    works = input_works()
    return {"ok": works is not False, **outcome, "teclado_virtual_funciona": works,
            "message": ("Pronto: o teclado/mouse virtual do Tony já funciona. O Kaspersky volta a bloquear no próximo "
                        "boot (ou rode `tony bloquear-teclado` para religar agora)." if works is not False else
                        "A tarefa BadUSB foi parada, mas o teste ainda falhou. Reinicie a sessão e teste de novo, "
                        "ou verifique no app do Kaspersky."),
            "seguranca": "Isso desliga só a proteção contra teclados-USB falsos; o resto do antivírus continua ligado. "
                         "Religue quando não estiver usando o Tony em jogos: `tony bloquear-teclado`."}


# "tony bloquear-teclado": religa a proteção (o contrário de allow_keyboard).
def block_keyboard() -> dict[str, Any]:
    """Religa a proteção BadUSB do Kaspersky."""
    return {"ok": True, **_set_badusb(stop=False), "message": "Proteção BadUSB do Kaspersky religada."}
