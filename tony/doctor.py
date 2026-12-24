"""`tony doctor` — diagnostica o que falta; `tony doctor --fix` corrige o que der.

O que precisa de sudo/administrador NÃO é executado automaticamente:
o doctor mostra o comando exato para a IA (ou o usuário) rodar.
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

from tony import __version__, client
from tony.config import DEFAULT_REPO_URL, load_settings
from tony.desktop import is_wayland
from tony.errors import TonyError
from tony.skills import install_skills, installed_skills

IS_WINDOWS = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"
IS_LINUX = sys.platform.startswith("linux")

# pacote pip -> módulo importado; (obrigatório?)
# (módulo, pacote pip, obrigatório?) — o que o Tony precisa do Python.
PY_PACKAGES = [("playwright", "playwright", True), ("mcp", "mcp", False), ("pillow", "PIL", False),
               ("pytesseract", "pytesseract", False)]
if not IS_LINUX:
    PY_PACKAGES += [("pyautogui", "pyautogui", False), ("pyperclip", "pyperclip", False)]


def _has_module(name: str) -> bool:
    return importlib.util.find_spec(name) is not None


def _chromium_installed() -> bool:
    custom = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if IS_WINDOWS:
        base = Path(custom or Path(os.environ.get("LOCALAPPDATA", "")) / "ms-playwright")
    elif IS_MAC:
        base = Path(custom or Path.home() / "Library" / "Caches" / "ms-playwright")
    else:
        base = Path(custom or Path.home() / ".cache" / "ms-playwright")
    return base.is_dir() and any(p.name.startswith("chromium") for p in base.iterdir())


def _package_manager() -> str | None:
    for pm in ("pacman", "apt", "dnf", "zypper", "brew", "winget"):
        if shutil.which(pm):
            return pm
    return None


# Monta o comando certo para cada distribuição (pacman, apt, dnf, brew).
def _install_cmd(packages: dict[str, str]) -> str | None:
    """Monta o comando de instalação de pacotes do sistema para o gerenciador encontrado."""
    pm = _package_manager()
    names = {"pacman": "sudo pacman -S --needed", "apt": "sudo apt install -y", "dnf": "sudo dnf install -y",
             "zypper": "sudo zypper install -y", "brew": "brew install", "winget": "winget install"}
    if pm is None or pm not in packages:
        return None
    return f"{names[pm]} {packages[pm]}"


# Um item do diagnóstico: nome, ok?, detalhe e como corrigir.
def _check(name: str, ok: bool, detail: str = "", fix: str | None = None, required: bool = False) -> dict[str, Any]:
    item: dict[str, Any] = {"item": name, "ok": ok, "required": required}
    if detail:
        item["detail"] = detail
    if not ok and fix:
        item["fix"] = fix
    return item


KASPERSKY_DIR = "/opt/kaspersky/kesl"


# Confere se o teclado/mouse virtual funciona (o Kaspersky pode bloquear).
def _virtual_input_checks() -> list[dict[str, Any]]:
    """Teclado/mouse virtual (jogos, cliques na tela). O Kaspersky (BadUSB) bloqueia teclados novos sem aviso."""
    from tony import uinput

    checks = [_check("teclado/mouse virtual próprio (/dev/uinput)", uinput.available(), "jogos e cliques na tela",
                     "entre no grupo input: `sudo usermod -aG input $USER` e reinicie a sessão")]
    if os.path.isdir(KASPERSKY_DIR):
        # Testa DE VERDADE se o teclado virtual chega ao sistema (o Kaspersky pode descartá-lo sem avisar).
        # Só acusa problema quando o teste realmente falha — e aí aponta o caminho que NÃO exige mexer no antivírus:
        # para teclas, instalar o wtype (protocolo do compositor Wayland, não é teclado USB, o Kaspersky não bloqueia);
        # liberar a proteção BadUSB só é preciso para o MOUSE (que no Wayland depende do /dev/uinput).
        from tony import kaspersky

        works = kaspersky.input_works()  # True = /dev/uinput funciona, False = bloqueado, None = não sei
        checks.append(_check(
            "Kaspersky não bloqueia o teclado virtual", works is not False,
            ("o Kaspersky (Prevenção de ataques BadUSB) está descartando o teclado virtual do /dev/uinput"
             if works is False else "o teclado virtual do /dev/uinput funciona" if works
             else "presente, mas não consegui testar o teclado virtual"),
            "as TECLAS já passam pelo teclado nativo não-HID (veja a checagem do desktop Wayland); "
            "só o MOUSE no Wayland depende do /dev/uinput — para ele, rode `tony liberar-teclado` "
            "(pede a senha, reversível com `tony bloquear-teclado`)"))
    try:
        from tony.screen import ocr_langs

        if shutil.which("tesseract"):
            checks.append(_check("OCR em português", "por" in ocr_langs(), ocr_langs(),
                                 _install_cmd({"pacman": "tesseract-data-por", "apt": "tesseract-ocr-por",
                                               "dnf": "tesseract-langpack-por"})))
    except Exception:  # noqa: BLE001 — diagnóstico nunca quebra
        pass
    return checks


def _desktop_checks() -> list[dict[str, Any]]:
    checks = []
    if IS_LINUX and is_wayland():
        from tony import wl_keyboard

        desktop = os.environ.get("XDG_CURRENT_DESKTOP", "?")
        # 1) Teclado NATIVO do Tony (não-HID): se o compositor suporta, as teclas já passam por antivírus
        # (Kaspersky BadUSB) sem precisar de wtype nem do /dev/uinput. KDE usa fake_input; wlroots, zwp.
        mode = wl_keyboard.probe_mode()
        proto = {"fake": "org_kde_kwin_fake_input", "vk": "zwp_virtual_keyboard"}.get(mode or "", "")
        checks.append(_check("teclado nativo não-HID (passa por antivírus)", mode is not None,
                             f"protocolo {proto}" if mode else f"o compositor ({desktop}) não oferece — ex.: GNOME",
                             "no GNOME/Mutter não há caminho nativo: use o wtype, ou `tony liberar-teclado`"))
        # 2) Ferramentas externas de reserva: wtype (teclas) e ydotool (mouse, via /dev/uinput).
        checks.append(_check("teclado/mouse no desktop (Wayland)",
                             mode is not None or bool(shutil.which("ydotool") or shutil.which("wtype")),
                             f"sessão Wayland ({desktop})",
                             "reserva do mouse: "
                             + (_install_cmd({"pacman": "ydotool", "apt": "ydotool", "dnf": "ydotool", "zypper": "ydotool"})
                                or "instale ydotool") + " && systemctl --user enable --now ydotool"))
        if "KDE" in desktop.upper():
            checks.append(_check("focar janelas (KDE Wayland)", bool(shutil.which("kdotool")), "",
                                 "instale o kdotool (AUR: `yay -S kdotool` ou `cargo install kdotool`)"))
    elif IS_LINUX:
        checks.append(_check("teclado/mouse no desktop (X11)", bool(shutil.which("xdotool")), "sessão X11",
                             _install_cmd({"pacman": "xdotool wmctrl", "apt": "xdotool wmctrl",
                                           "dnf": "xdotool wmctrl", "zypper": "xdotool wmctrl"})))
    if IS_LINUX:
        checks += _virtual_input_checks()
        tools = ("spectacle", "gnome-screenshot", "grim", "scrot", "import")
        checks.append(_check("print da tela inteira", any(shutil.which(t) for t in tools), "",
                             _install_cmd({"pacman": "spectacle", "apt": "gnome-screenshot", "dnf": "gnome-screenshot"})))
    checks.append(_check("OCR (tesseract)", bool(shutil.which("tesseract")), "opcional",
                         _install_cmd({"pacman": "tesseract tesseract-data-por tesseract-data-eng",
                                       "apt": "tesseract-ocr tesseract-ocr-por", "dnf": "tesseract tesseract-langpack-por",
                                       "brew": "tesseract tesseract-lang", "winget": "UB-Mannheim.TesseractOCR"})))
    return checks


# Confere se o DNS está num modo que funciona em qualquer rede.
def _network_checks() -> list[dict[str, Any]]:
    """DNS que funciona em qualquer rede (Linux): o modo rígido deixa escolas/empresas sem nenhum site."""
    if not IS_LINUX:
        return []
    from tony import netfix

    problems = netfix.config_problems()
    return [_check("DNS funciona em qualquer rede (escola/trabalho)", not problems,
                   " | ".join(p["what"] for p in problems), netfix.FIX_HINT)]


# "tony doctor": roda todos os checks e diz o que falta.
def diagnose() -> dict[str, Any]:
    settings = load_settings()
    checks = [_check("Python >= 3.10", sys.version_info >= (3, 10), sys.version.split()[0], required=True),
              _check("git", bool(shutil.which("git")), "opcional: sem git o Tony se atualiza baixando o .zip",
                     _install_cmd({"pacman": "git", "apt": "git", "dnf": "git", "brew": "git", "winget": "Git.Git"}))]
    for pip_name, module, required in PY_PACKAGES:
        checks.append(_check(f"python: {pip_name}", _has_module(module), "" if required else "opcional",
                             "tony doctor --fix", required))
    checks.append(_check("navegador Chromium (Playwright)", _chromium_installed(), "", "tony doctor --fix", True))
    checks += _desktop_checks()
    checks += _network_checks()
    checks.append(_check("comando `tony` no PATH", bool(shutil.which("tony")), "",
                         "reabra o terminal ou adicione ~/.tony/bin ao PATH"))
    skills = installed_skills()
    checks.append(_check("skill instalada nas IAs", bool(skills), ", ".join(skills), "tony instalar-skill"))
    if DEFAULT_REPO_URL.find("SEU_USUARIO") != -1 and "TONY_REPO_URL" not in os.environ:
        checks.append(_check("URL do repositório configurada", False, DEFAULT_REPO_URL,
                             "(desenvolvedor) troque SEU_USUARIO em tony/config.py antes de publicar"))
    daemon = client.status(settings)
    return {
        "version": __version__, "platform": sys.platform, "python": sys.executable,
        "home": str(settings.home), "output": str(settings.output),
        "server": daemon or "parado (sobe sozinho no próximo comando)",
        "ok": all(c["ok"] for c in checks if c["required"]),
        "checks": checks,
    }


_PKG_CMD = re.compile(r"^\(?sudo (?:pacman -S --needed|apt install -y|dnf install -y|zypper install -y) ([a-z0-9@._+ -]+)")


def _install_system_packages(manual: list[dict[str, str]], done: list[str]) -> list[dict[str, str]]:
    """Linux: instala pacotes do sistema com um 'Sim' (ajudante tony-admin). Devolve o que sobrou."""
    if not sys.platform.startswith("linux"):
        return manual
    names: list[str] = []
    rest = []
    for entry in manual:
        match = _PKG_CMD.match(entry["run"])
        if match:
            names += match.group(1).split()
        else:
            rest.append(entry)
    if not names:
        return manual
    from tony import admin

    try:
        admin.run("pkg-install", *dict.fromkeys(names),
                  question="Permitir que o Tony instale estes programas dos repositórios oficiais?\n" + " ".join(names))
        done.append("instalado: " + " ".join(names))
        return rest
    except TonyError as exc:
        done.append(f"não instalei {' '.join(names)}: {exc.message}")
        return manual


# "tony doctor --fix": instala o que der automaticamente e lista o que precisa ser feito à mão.
def fix() -> dict[str, Any]:
    done: list[str] = []
    missing = [pip for pip, module, _ in PY_PACKAGES if not _has_module(module)]
    if missing:
        subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", *missing], check=False, timeout=1200)
        done.append("pip install " + " ".join(missing))
    if _has_module("playwright") and not _chromium_installed():
        subprocess.run([sys.executable, "-m", "playwright", "install", "chromium"], check=False, timeout=1800)
        done.append("playwright install chromium")
    try:
        install_skills()
        done.append("skills reinstaladas")
    except OSError as exc:
        done.append(f"falha ao instalar skills: {exc}")
    report = diagnose()
    system_prefixes = ("sudo", "brew", "winget", "instale", "yay")
    manual = [{"item": c["item"], "run": c["fix"]} for c in report["checks"]
              if not c["ok"] and c.get("fix") and c["fix"].lstrip("(").startswith(system_prefixes)]
    manual = _install_system_packages(manual, done)
    report["fixed"] = done
    if manual:
        report["needs_admin"] = manual
        report["note"] = "Estes itens precisam de administrador: peça permissão ao usuário e rode os comandos."
    return report
