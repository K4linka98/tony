"""Ações de administrador com um "Sim" em vez de senha.

Fluxo: o Tony pergunta "Permitir? Sim/Não" (janela, ou console se houver terminal) e então roda
o ajudante fechado `tony-admin` (tony/admin_helper.py) via pkexec.

- Ativado (`tony ativar-admin`, pede a senha UMA vez): regra do polkit libera o ajudante sem senha.
- Não ativado: o mesmo ajudante roda pedindo a senha (como antes) e o Tony sugere ativar.
- Ajudante desatualizado após uma atualização do Tony: reinstala junto, pedindo a senha uma vez.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from tony.errors import TonyError

HELPER_SRC = Path(__file__).with_name("admin_helper.py")
DNS_SRC = Path(__file__).with_name("admin_dns.py")  # parte de DNS do ajudante, instalada ao lado dele
# O "ajudante" é um pequeno script que roda como administrador, instalado num lugar só do sistema.
# O polkit (sistema de permissões do Linux) deixa ele rodar com um "Sim" em vez de senha.
HELPER_PATH = "/usr/local/lib/tony/tony-admin"
DNS_PATH = "/usr/local/lib/tony/admin_dns.py"
POLICY_PATH = "/usr/share/polkit-1/actions/io.github.tony.admin.policy"
CONFIRM_TIMEOUT = 180
# Regra do polkit em XML: diz que o ajudante pode rodar como root depois de uma confirmação.
POLICY = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE policyconfig PUBLIC "-//freedesktop//DTD PolicyKit Policy Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/PolicyKit/1/policyconfig.dtd">
<policyconfig>
  <vendor>Tony</vendor>
  <action id="io.github.tony.admin">
    <description>Tony: ações de administrador seguras (rede, espelhos, instalar programas)</description>
    <message>O Tony quer aplicar uma configuração do sistema</message>
    <defaults>
      <allow_any>auth_admin</allow_any>
      <allow_inactive>auth_admin</allow_inactive>
      <allow_active>yes</allow_active>
    </defaults>
    <annotate key="org.freedesktop.policykit.exec.path">/usr/local/lib/tony/tony-admin</annotate>
  </action>
</policyconfig>
"""


# Impressão digital (hash SHA-256) de um arquivo: confere se o ajudante instalado é o mesmo do código.
def _digest(path: Path | str) -> str | None:
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


# O modo "Sim sem senha" está instalado e atualizado?
def status() -> dict[str, Any]:
    installed = Path(HELPER_PATH).exists() and Path(POLICY_PATH).exists()
    current = installed and _digest(HELPER_PATH) == _digest(HELPER_SRC) and _digest(DNS_PATH) == _digest(DNS_SRC)
    return {"enabled": bool(current), "installed": installed, "outdated": installed and not current}


def _install_script(policy_tmp: str) -> str:
    return (f"install -D -m 755 -o root -g root '{HELPER_SRC}' {HELPER_PATH} && "
            f"install -D -m 644 -o root -g root '{DNS_SRC}' {DNS_PATH} && "
            f"install -D -m 644 -o root -g root '{policy_tmp}' {POLICY_PATH}")


def _policy_tempfile() -> str:
    fd, path = tempfile.mkstemp(prefix="tony-policy-", suffix=".policy")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(POLICY)
    os.chmod(path, 0o644)
    return path


def _require_linux() -> None:
    if not sys.platform.startswith("linux") or not shutil.which("pkexec"):
        raise TonyError("Modo 'Sim sem senha' só existe no Linux com polkit.",
                        "No Windows o próprio sistema já pede só um 'Sim' (UAC).")


# "tony ativar-admin": instala ajudante + regra (pede a senha UMA vez).
def enable() -> dict[str, Any]:
    """Instala o ajudante + regra do polkit (pede a senha esta única vez)."""
    _require_linux()
    if "'" in str(HELPER_SRC):
        raise TonyError("Caminho do Tony com aspas simples não é suportado.", "Reinstale o Tony em ~/.tony.")
    policy = _policy_tempfile()
    try:
        out = subprocess.run(["pkexec", "sh", "-c", _install_script(policy)], capture_output=True, text=True,
                             timeout=180)
    finally:
        os.unlink(policy)
    if out.returncode != 0:
        raise TonyError(f"Não ativei: {(out.stderr or out.stdout).strip()[-300:]}", "Digite a senha na janela.")
    return {**status(), "message": "Pronto! Agora ações de administrador do Tony pedem só um 'Sim'."}


def disable() -> dict[str, Any]:
    _require_linux()
    if not Path(HELPER_PATH).exists():
        return {**status(), "message": "O modo 'Sim sem senha' não estava ativado."}
    if not confirm("Desativar o modo 'Sim sem senha' do Tony? (ações de administrador voltam a pedir senha)"):
        raise TonyError("O usuário respondeu 'Não'. Nada foi alterado.", "Só repita se o usuário pedir.")
    if Path(HELPER_PATH).exists():
        subprocess.run(["pkexec", HELPER_PATH, "uninstall"], capture_output=True, text=True, timeout=60)
    return {**status(), "message": "Desativado: ações de administrador voltam a pedir senha."}


# ---------------------------------------------------------------- confirmação "Sim/Não"
# Pergunta Sim/Não: no terminal se houver um, senão numa janela (kdialog/zenity).
def confirm(question: str) -> bool:
    """Pergunta Sim/Não ao usuário: console se houver terminal, senão uma janela."""
    if sys.stdin and sys.stdin.isatty() and sys.stderr.isatty():
        print(f"\n🔐 {question} [s/N] ", end="", file=sys.stderr, flush=True)
        return input().strip().lower() in ("s", "sim", "y", "yes")
    title = "Tony — permissão"
    commands = []
    if sys.platform.startswith("linux"):
        if shutil.which("kdialog"):
            commands.append(["kdialog", "--title", title, "--yesno", question, "--yes-label", "Sim", "--no-label", "Não"])
        if shutil.which("zenity"):
            commands.append(["zenity", "--question", "--title", title, "--text", question,
                             "--ok-label", "Sim", "--cancel-label", "Não"])
    elif sys.platform == "darwin":
        script = ('on run argv\n display dialog (item 1 of argv) with title "Tony" buttons {"Não", "Sim"} '
                  'default button "Sim"\nend run')
        commands.append(["osascript", "-e", script, question])
    elif sys.platform == "win32":
        ps = ("Add-Type -AssemblyName PresentationFramework; "
              "if ([System.Windows.MessageBox]::Show($env:TONY_Q, 'Tony', 'YesNo') -eq 'Yes') { exit 0 } else { exit 1 }")
        commands.append(["powershell", "-NoProfile", "-Command", ps])
    for cmd in commands:
        try:
            out = subprocess.run(cmd, capture_output=True, text=True, timeout=CONFIRM_TIMEOUT,
                                 env={**os.environ, "TONY_Q": question})
        except OSError:
            continue  # programa de janela quebrado: tenta o próximo
        except subprocess.TimeoutExpired as exc:
            raise TonyError(f"Ninguém respondeu à janela de confirmação em {CONFIRM_TIMEOUT // 60} minutos. "
                            "Nada foi alterado.", "Peça ao usuário para ficar de olho na janela 'Tony' e repita.") from exc
        if out.returncode in (0, 1):
            return out.returncode == 0
    raise TonyError("Não consegui mostrar a janela de confirmação.",
                    "Rode o comando num terminal (`tony --direto \"...\"`) para confirmar no console.")


# Pergunta de múltipla escolha (ex.: Cabo ou Wi-Fi?). None = a pessoa cancelou.
def choose(question: str, options: list[str], default: int = 0) -> str | None:
    """Pergunta de múltipla escolha: console se houver terminal, senão janela. None = cancelado."""
    if sys.stdin and sys.stdin.isatty() and sys.stderr.isatty():
        print(f"\n❓ {question}", file=sys.stderr)
        for i, opt in enumerate(options, 1):
            print(f"   {i}) {opt}{'  (padrão)' if i - 1 == default else ''}", file=sys.stderr)
        print("Escolha o número: ", end="", file=sys.stderr, flush=True)
        answer = input().strip()
        if not answer:
            return options[default]
        return options[int(answer) - 1] if answer.isdigit() and 1 <= int(answer) <= len(options) else None
    cmd = None
    if sys.platform.startswith("linux") and shutil.which("kdialog"):
        cmd = ["kdialog", "--title", "Tony", "--radiolist", question]
        for i, opt in enumerate(options):
            cmd += [opt, opt, "on" if i == default else "off"]
    elif sys.platform.startswith("linux") and shutil.which("zenity"):
        cmd = ["zenity", "--list", "--radiolist", "--title", "Tony", "--text", question,
               "--column", "", "--column", "Opção"]
        for i, opt in enumerate(options):
            cmd += ["TRUE" if i == default else "FALSE", opt]
    if cmd is None:
        raise TonyError("Não consegui mostrar a pergunta.", "Diga na frase, ex.: tony \"ativa o boost de rede no wifi\".")
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=CONFIRM_TIMEOUT)
    choice = out.stdout.strip()
    return choice if out.returncode == 0 and choice in options else None


# ---------------------------------------------------------------- executar ação
# Roda uma ação de administrador SÓ depois do "Sim" da pessoa.
def run(action: str, *args: str, question: str, confirmed: bool = False) -> dict[str, Any]:
    """Pede o 'Sim' (se ainda não confirmado) e roda uma ação do ajudante. Sem ativação, pede senha."""
    _require_linux()
    if not confirmed and not confirm(question):
        raise TonyError("O usuário respondeu 'Não'. Nada foi alterado.", "Só repita se o usuário pedir.")
    state = status()
    policy = None
    if state["enabled"]:
        cmd = ["pkexec", HELPER_PATH, action, *args]
    elif state["outdated"]:  # Tony foi atualizado: reinstala o ajudante e roda (senha uma vez)
        policy = _policy_tempfile()
        quoted = " ".join("'" + a.replace("'", "") + "'" for a in (action, *args))
        cmd = ["pkexec", "sh", "-c", f"{_install_script(policy)} && {HELPER_PATH} {quoted}"]
    else:
        cmd = ["pkexec", "/usr/bin/python3", "-I", str(HELPER_SRC), action, *args]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
    finally:
        if policy:
            os.unlink(policy)
    try:
        data = json.loads((out.stdout or out.stderr).strip().splitlines()[-1])
    except (ValueError, IndexError):
        data = {"ok": False, "error": (out.stderr or out.stdout or "sem resposta").strip()[-300:]}
    if out.returncode != 0 or not data.get("ok"):
        raise TonyError(f"Ação de administrador falhou: {data.get('error', 'cancelada')}",
                        "Se apareceu pedido de senha e foi cancelado, ative o modo Sim: `tony ativar-admin`.")
    data.pop("ok", None)
    if not state["enabled"] and not state["outdated"]:
        data["tip"] = "Para não pedir senha da próxima vez (só um 'Sim'): tony ativar-admin"
    return data
