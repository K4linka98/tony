"""Tony sempre ligado: inicia o servidor junto com a sessão do usuário.

Linux  -> serviço do systemd do usuário (~/.config/systemd/user/tony.service)
macOS  -> LaunchAgent (~/Library/LaunchAgents/com.tony.servidor.plist)
Windows -> atalho .vbs na pasta Inicializar (abre sem janela)

O "modo fundo" (arquivo ~/.tony/modo_fundo) faz o comando `tony "..."` responder
na hora e executar a frase em segundo plano.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from tony.config import Settings
from tony.errors import TonyError

# Nome do serviço em cada sistema: systemd (Linux), launchd (macOS), pasta Inicializar (Windows).
UNIT_NAME = "tony.service"
MAC_LABEL = "com.tony.servidor"
SYSTEMCTL_TIMEOUT_SECONDS = 20


def _server_args() -> list[str]:
    return [sys.executable, "-I", "-m", "tony", "servidor", "--daemon", "--persistente"]


def _unit_path() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "systemd" / "user" / UNIT_NAME


def _mac_plist() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{MAC_LABEL}.plist"


def _windows_startup() -> Path:
    appdata = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    return appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "tony-servidor.vbs"


def _systemctl(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True,
                          timeout=SYSTEMCTL_TIMEOUT_SECONDS)


# Texto do arquivo de serviço do systemd: diz ao Linux como iniciar o Tony junto com a sessão.
def _unit_text() -> str:
    exec_start = " ".join(f'"{a}"' if " " in a else a for a in _server_args())
    return f"""[Unit]
Description=Tony — automação do PC em segundo plano
After=graphical-session.target
PartOf=graphical-session.target

[Service]
Type=simple
ExecStart={exec_start}
Restart=on-failure
RestartSec=5
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=graphical-session.target
"""


# O mesmo para o macOS (arquivo .plist do launchd).
def _mac_plist_text() -> str:
    args = "".join(f"<string>{a}</string>" for a in _server_args())
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>Label</key><string>{MAC_LABEL}</string>
<key>ProgramArguments</key><array>{args}</array>
<key>RunAtLoad</key><true/><key>KeepAlive</key><dict><key>SuccessfulExit</key><false/></dict>
</dict></plist>
"""


# No Windows, um script .vbs na pasta Inicializar abre o servidor sem mostrar janela.
def _windows_vbs_text() -> str:
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    exe = pythonw if pythonw.exists() else Path(sys.executable)
    args = " ".join(_server_args()[1:])
    return f'CreateObject("WScript.Shell").Run """{exe}"" {args}", 0, False\n'


# ---------------------------------------------------------------- modo fundo
# O modo segundo plano está ligado? (existe o arquivo-marcador modo_fundo).
def background_default(settings: Settings) -> bool:
    return (settings.home / "modo_fundo").exists()


def _set_background_default(settings: Settings, enabled: bool) -> None:
    flag = settings.home / "modo_fundo"
    if enabled:
        settings.home.mkdir(parents=True, exist_ok=True)
        flag.write_text("1", encoding="utf-8")
    elif flag.exists():
        flag.unlink()


# ---------------------------------------------------------------- liga / desliga
# O serviço fixo está instalado neste PC?
def is_installed() -> bool:
    if sys.platform.startswith("linux"):
        return _unit_path().exists()
    if sys.platform == "darwin":
        return _mac_plist().exists()
    return sys.platform == "win32" and _windows_startup().exists()


def _install_linux() -> str:
    if not shutil.which("systemctl"):
        raise TonyError("Este Linux não tem systemd.", "Use `tony servidor` num terminal que fique aberto.")
    path = _unit_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_unit_text(), encoding="utf-8")
    _systemctl("daemon-reload")
    # leva a sessão gráfica atual para o serviço (janelas "Sim/Não", notificações, teclado)
    keys = [k for k in ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "XDG_SESSION_TYPE", "XDG_CURRENT_DESKTOP")
            if os.environ.get(k)]
    if keys:
        _systemctl("import-environment", *keys)
    out = _systemctl("enable", "--now", UNIT_NAME)
    if out.returncode != 0:
        raise TonyError(f"O systemd recusou o serviço: {out.stderr.strip()[:300]}",
                        "Veja `journalctl --user -u tony -n 50`.")
    return str(path)


# "tony ligar-fundo": instala o serviço e liga o segundo plano como padrão.
def enable(settings: Settings, client_stop) -> dict[str, Any]:
    """Liga o servidor junto com o PC e torna 'segundo plano' o padrão."""
    client_stop(settings)  # o servidor avulso (que fecha sozinho) dá lugar ao fixo
    if sys.platform.startswith("linux"):
        where = _install_linux()
    elif sys.platform == "darwin":
        path = _mac_plist()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_mac_plist_text(), encoding="utf-8")
        subprocess.run(["launchctl", "load", "-w", str(path)], capture_output=True, timeout=SYSTEMCTL_TIMEOUT_SECONDS)
        where = str(path)
    elif sys.platform == "win32":
        path = _windows_startup()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_windows_vbs_text(), encoding="utf-8")
        subprocess.Popen(["wscript", str(path)])  # noqa: S603,S607 — inicia já, sem esperar o próximo login
        where = str(path)
    else:
        raise TonyError(f"Sistema não suportado: {sys.platform}", "Use `tony servidor`.")
    _set_background_default(settings, True)
    return {"enabled": True, "autostart": where, "background_default": True,
            "message": "Tony ligado em segundo plano: inicia com o PC e cada pedido volta na hora. "
                       "Leituras (lê a tela, mostra os links...) continuam respondendo na hora. "
                       "Acompanhe com `tony tarefas`."}


# "tony desligar-fundo": desfaz tudo que o enable fez.
def disable(settings: Settings, client_stop) -> dict[str, Any]:
    _set_background_default(settings, False)
    if sys.platform.startswith("linux") and _unit_path().exists():
        _systemctl("disable", "--now", UNIT_NAME)
        _unit_path().unlink()
        _systemctl("daemon-reload")
    elif sys.platform == "darwin" and _mac_plist().exists():
        subprocess.run(["launchctl", "unload", "-w", str(_mac_plist())], capture_output=True,
                       timeout=SYSTEMCTL_TIMEOUT_SECONDS)
        _mac_plist().unlink()
    elif sys.platform == "win32" and _windows_startup().exists():
        _windows_startup().unlink()
    client_stop(settings)
    return {"enabled": False, "background_default": False,
            "message": "Segundo plano desligado: o Tony volta a responder só ao terminar cada pedido."}


# Reinicia o serviço (usado quando o código foi atualizado).
def restart() -> bool:
    """Reinicia o serviço fixo (após atualização do código). False se não há serviço."""
    if sys.platform.startswith("linux") and _unit_path().exists():
        return _systemctl("restart", UNIT_NAME).returncode == 0
    if sys.platform == "darwin" and _mac_plist().exists():
        uid = str(os.getuid())  # type: ignore[attr-defined]
        return subprocess.run(["launchctl", "kickstart", "-k", f"gui/{uid}/{MAC_LABEL}"],
                              capture_output=True, timeout=SYSTEMCTL_TIMEOUT_SECONDS).returncode == 0
    return False


def info(settings: Settings) -> dict[str, Any]:
    data: dict[str, Any] = {"autostart_installed": is_installed(), "background_default": background_default(settings)}
    if sys.platform.startswith("linux") and shutil.which("systemctl"):
        data["service_active"] = _systemctl("is-active", UNIT_NAME).stdout.strip()
    return data
