"""Liberar o teclado virtual pela via oficial do Kaspersky (kesl-control), nunca por força bruta."""

import subprocess

import pytest

from tony import kaspersky
from tony.errors import TonyError
from tony.parser import parse

TASK_LIST = """Number of tasks: 2
Name: File_Threat_Protection
    ID     : 1
    Type   : OAS
    State  : Started
Name: Bad_USB
    ID     : 37
    Type   : BadUSB
    State  : Started
"""


class _Fake:
    """Finge o kesl-control: guarda os comandos chamados e responde conforme o estado da tarefa."""

    def __init__(self, state="Started", returncode=0):
        self.state = state
        self.returncode = returncode
        self.calls = []

    def __call__(self, *args, root=False):
        self.calls.append({"args": args, "root": root})
        if args[0] == "--get-task-list":
            out = TASK_LIST.replace("Type   : BadUSB\n    State  : Started",
                                    f"Type   : BadUSB\n    State  : {self.state}")
            return subprocess.CompletedProcess(args, 0, out, "")
        if args[0] == "--stop-task":
            self.state = "Stopped"
        elif args[0] == "--start-task":
            self.state = "Started"
        return subprocess.CompletedProcess(args, self.returncode, "", "" if self.returncode == 0 else "recusado")


@pytest.fixture
def fake(monkeypatch):
    fake = _Fake()
    monkeypatch.setattr(kaspersky, "installed", lambda: True)
    monkeypatch.setattr(kaspersky, "_control", fake)
    return fake


def test_reads_badusb_task(fake):
    assert kaspersky.badusb_task() == {"id": "37", "state": "Started"}


# kesl-control em PORTUGUÊS (campos "Nome/Tipo/Estado"): o parser tem de achar a tarefa pelo tipo
# "BadUSB" (que não é traduzido), senão o Tony não liberaria o teclado nesses PCs. (#todos-os-sistemas)
TASK_LIST_PT = """Número de tarefas: 2
Nome: File_Threat_Protection
    ID      : 1
    Tipo    : OAS
    Estado  : Em execução
Nome: Bad_USB
    ID      : 37
    Tipo    : BadUSB
    Estado  : Em execução
"""


def test_reads_badusb_task_portuguese_locale(monkeypatch):
    monkeypatch.setattr(kaspersky, "installed", lambda: True)
    monkeypatch.setattr(kaspersky, "_control",
                        lambda *a, **k: subprocess.CompletedProcess(a, 0, TASK_LIST_PT, ""))
    task = kaspersky.badusb_task()
    assert task == {"id": "37", "state": "Em execução"}
    assert kaspersky._is_running(task["state"]) is True


def test_allow_keyboard_uses_official_stop_with_auth(fake, monkeypatch):
    monkeypatch.setattr(kaspersky, "input_works", lambda: fake.state != "Started")  # volta a funcionar após parar
    result = kaspersky.allow_keyboard()
    stops = [c for c in fake.calls if c["args"][0] == "--stop-task"]
    assert stops == [{"args": ("--stop-task", "37"), "root": True}]  # via kesl-control, com autenticação
    assert kaspersky.badusb_task()["state"] == "Stopped"
    assert result["ok"] is True


def test_allow_keyboard_noop_when_input_already_works(fake, monkeypatch):
    monkeypatch.setattr(kaspersky, "input_works", lambda: True)
    result = kaspersky.allow_keyboard()
    assert "já funciona" in result["message"]
    assert [c for c in fake.calls if c["args"][0] == "--stop-task"] == []  # não mexe se já funciona


def test_block_keyboard_restarts_task(fake, monkeypatch):
    monkeypatch.setattr(kaspersky, "input_works", lambda: fake.state != "Started")
    kaspersky.allow_keyboard()
    kaspersky.block_keyboard()
    assert kaspersky.badusb_task()["state"] == "Started"


def test_refused_stop_raises_with_hint(monkeypatch):
    fake = _Fake(returncode=1)
    monkeypatch.setattr(kaspersky, "installed", lambda: True)
    monkeypatch.setattr(kaspersky, "_control", fake)
    monkeypatch.setattr(kaspersky, "input_works", lambda: False)
    with pytest.raises(TonyError, match="recusou"):
        kaspersky.allow_keyboard()


def test_never_kills_the_antivirus():
    """A implementação não pode matar/encerrar o processo do antivírus — só usar o kesl-control oficial."""
    from pathlib import Path

    source = Path(kaspersky.__file__).read_text()
    for forbidden in ("pkill", "killall", "SIGKILL", "SIGTERM", ".terminate(", ".kill(", "taskkill"):
        assert forbidden not in source, f"{forbidden} não deve aparecer em kaspersky.py"


@pytest.mark.parametrize("phrase,kind", [
    ("libera o teclado", "allow_keyboard"),
    ("destrava o teclado", "allow_keyboard"),
    ("o teclado do tony não funciona", "allow_keyboard"),
    ("passa pelo kaspersky", "allow_keyboard"),
    ("bloqueia o teclado", "block_keyboard"),
    ("religa o teclado", "block_keyboard"),
])
def test_phrases(phrase, kind):
    assert parse(phrase)[0].kind == kind
