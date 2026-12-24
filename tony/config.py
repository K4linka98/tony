"""Configuração central do Tony: caminhos, repositório e opções.

Tudo pode ser alterado por variáveis de ambiente, sem editar código.
"""

from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

# ---------------------------------------------------------------------------
# REPOSITÓRIO OFICIAL — troque SEU_USUARIO pelo seu usuário do GitHub antes
# de publicar. É o único lugar do código Python que precisa mudar
# (os instaladores install.sh / install.ps1 e o INSTALAR_NA_IA.md também
# citam a URL; procure por "SEU_USUARIO").
# ---------------------------------------------------------------------------
# Endereço do repositório no GitHub (troque SEU_USUARIO ao publicar). Dá para mudar com TONY_REPO_URL.
DEFAULT_REPO_URL = "https://github.com/K4linka98/tony.git"
DEFAULT_BRANCH = "main"

# Tempos fixos em segundos (24 * 60 * 60 = um dia). Escrever a conta deixa claro de onde vem o número.
UPDATE_INTERVAL_SECONDS = 24 * 60 * 60  # checa atualização no máximo 1x/dia
DAEMON_IDLE_SECONDS = 30 * 60  # servidor em segundo plano fecha após 30 min parado
COMMAND_TIMEOUT_SECONDS = 120  # tempo máximo de um comando de terminal
PAGE_TIMEOUT_MS = 30_000
# Variáveis da sessão gráfica que o cliente repassa: sem elas, um servidor iniciado pelo
# systemd não consegue abrir janelas de confirmação, notificações nem controlar o desktop.
# Variáveis que dizem "em qual tela/sessão gráfica estou". O servidor precisa delas para abrir janelas.
SESSION_ENV_KEYS = ("DISPLAY", "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "XDG_SESSION_TYPE", "XDG_CURRENT_DESKTOP",
                    "DBUS_SESSION_BUS_ADDRESS", "XAUTHORITY", "YDOTOOL_SOCKET")


# Lê uma variável de ambiente como sim/não: "0", "false", "não", "off" = não; qualquer outro valor = sim.
def _env_flag(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() not in ("0", "false", "no", "nao", "não", "off")


# ~/.tony: pasta interna (programa, logs, token). Pode ser trocada com a variável TONY_HOME.
def tony_home() -> Path:
    """Pasta interna do Tony (instalação, venv, logs, token)."""
    return Path(os.environ.get("TONY_HOME", Path.home() / ".tony")).expanduser()


# Acha a Área de trabalho em qualquer idioma ("Desktop", "Área de trabalho"...).
def _desktop_dir() -> Path:
    """Área de trabalho do usuário em qualquer SO/idioma."""
    home = Path.home()
    if sys.platform.startswith("linux"):
        try:
            out = subprocess.run(
                ["xdg-user-dir", "DESKTOP"], capture_output=True, text=True, timeout=3
            ).stdout.strip()
            if out and Path(out).is_dir() and Path(out) != home:
                return Path(out)
        except (OSError, subprocess.SubprocessError):
            pass
    for name in ("Desktop", "Área de trabalho", "Escritorio", "Bureau"):
        candidate = home / name
        if candidate.is_dir():
            return candidate
    onedrive = os.environ.get("OneDrive")
    if onedrive and (Path(onedrive) / "Desktop").is_dir():
        return Path(onedrive) / "Desktop"
    return home


def output_dir() -> Path:
    """Onde ficam prints e dados extraídos (visível para o usuário)."""
    custom = os.environ.get("TONY_OUTPUT_DIR")
    if custom:
        return Path(custom).expanduser()
    return _desktop_dir() / "Tony_Automation"


@dataclass(frozen=True)
# Todas as configurações num só objeto. Os @property abaixo calculam caminhos a partir de home,
# por exemplo settings.logs_dir = home/logs. Usar settings.logs_dir parece um campo, mas é uma função.
class Settings:
    home: Path
    output: Path
    repo_url: str
    branch: str
    headless: bool
    auto_update: bool
    screenshot_on_action: bool

    @property
    def logs_dir(self) -> Path:
        return self.home / "logs"

    @property
    def screenshots_dir(self) -> Path:
        return self.output / "screenshots"

    @property
    def data_dir(self) -> Path:
        return self.output / "data"

    @property
    def browser_profile(self) -> Path:
        return self.home / "browser-profile"

    @property
    def token_file(self) -> Path:
        return self.home / "token"

    @property
    def daemon_file(self) -> Path:
        return self.home / "daemon.json"

    @property
    def update_stamp(self) -> Path:
        return self.home / "last_update_check"


# Monta o Settings lendo as variáveis de ambiente (TONY_HOME, TONY_HEADLESS...). Todo módulo usa isto.
def load_settings() -> Settings:
    return Settings(
        home=tony_home(),
        output=output_dir(),
        repo_url=os.environ.get("TONY_REPO_URL", DEFAULT_REPO_URL),
        branch=os.environ.get("TONY_BRANCH", DEFAULT_BRANCH),
        headless=_env_flag("TONY_HEADLESS", False),
        auto_update=_env_flag("TONY_AUTO_UPDATE", True),
        screenshot_on_action=_env_flag("TONY_SCREENSHOTS", False),
    )


# Pasta do projeto: Path(__file__) é este arquivo; .parent sobe uma pasta.
def package_root() -> Path:
    """Raiz do repositório (pasta que contém o pacote `tony/`)."""
    return Path(__file__).resolve().parent.parent


# Uma "impressão digital" da versão do código. Se mudar, o cliente sabe que precisa reiniciar o servidor.
def code_id() -> str:
    """Identifica a versão do código em uso (commit do git, sem rodar git).

    O cliente compara com o do servidor em segundo plano: se mudou (houve
    atualização), o servidor antigo é reiniciado com o código novo.
    """
    from tony import __version__

    git_dir = package_root() / ".git"
    try:
        head = (git_dir / "HEAD").read_text(encoding="utf-8").strip()
        if head.startswith("ref: "):
            ref = head[5:]
            ref_file = git_dir / ref
            if ref_file.exists():
                return ref_file.read_text(encoding="utf-8").strip()[:12]
            packed = (git_dir / "packed-refs").read_text(encoding="utf-8")
            for line in packed.splitlines():
                if line.endswith(" " + ref):
                    return line.split()[0][:12]
        return head[:12]
    except OSError:
        pass
    # sem commit (cópia de desenvolvimento): usa a data do arquivo .py mais recente
    try:
        newest = max(p.stat().st_mtime for p in (package_root() / "tony").glob("*.py"))
        return f"{__version__}-{int(newest)}"
    except (OSError, ValueError):
        return __version__
