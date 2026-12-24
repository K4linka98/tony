"""O que o Tony ativou neste PC, e como desfazer tudo de uma vez.

  tony ativado          lista cada mudança no sistema feita pelo Tony e como reverter
  tony reverter-tudo    desfaz boost de rede, aceleração de downloads e modo "Sim sem senha"
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from tony import admin, admin_dns, netboost, netfix, service
from tony.config import load_settings

REVERT_BOOST = 'tony "reverte o boost da rede"'
# Dicionário "arquivo do sistema -> descrição": se o arquivo existe, aquela mudança está ativa.
SYSTEM_FILES = {
    "/etc/sysctl.d/98-tony-boost.conf": "Ajustes de TCP do boost de rede",
    "/etc/NetworkManager/conf.d/98-tony-wifi.conf": "Wi-Fi sem economia de energia em todas as redes",
    "/etc/systemd/resolved.conf.d/98-tony-dns.conf": "DNS rápido (usado junto com o DNS da rede)",
}
DOWNLOAD_FILES = {
    "/etc/pacman.conf.tony-bak": "pacman com downloads paralelos (backup do original guardado)",
    "/etc/dnf/dnf.conf.tony-bak": "dnf com downloads paralelos (backup do original guardado)",
    "/etc/pacman.d/mirrorlist.tony-bak": "Espelhos de download trocados (backup do original guardado)",
}


# O boost está ativo se existir o backup, o arquivo de ajustes ou sobras de versões antigas.
def _boost_active() -> bool:
    return netboost._backup_file().exists() or Path(netboost.SYSCTL_FILE).exists() or bool(netboost.legacy_sysctl())


# Monta a lista de mudanças de rede/DNS. "items += [...]" junta várias de uma vez (list comprehension).
def _network_fix_and_legacy() -> list[dict[str, str]]:
    """Conserto da rede + sobras dos scripts de rede antigos do Tony (antes ficavam invisíveis)."""
    items = []
    if netfix.applied():
        items.append({"what": "DNS que se adapta a qualquer rede (conserto da internet)",
                      "file": str(admin_dns.ADAPT_CONF), "revert": netfix.REVERT_HINT})
    items += [{"what": "Sobra de versão antiga do Tony: DNS em modo rígido (quebra redes de escola/trabalho)",
               "file": str(f), "revert": netfix.FIX_HINT} for f in admin_dns.legacy_dns_files()]
    if admin_dns.resolv_conf_info()["immutable"]:
        items.append({"what": "/etc/resolv.conf travado (chattr +i): o DNS de cada rede não é aplicado",
                      "file": str(admin_dns.RESOLV_CONF), "revert": netfix.FIX_HINT})
    items += [{"what": "Sobra de versão antiga do Tony: ajustes de TCP", "file": str(f), "revert": REVERT_BOOST}
              for f in netboost.legacy_sysctl()]
    return items


# "tony ativado": monta uma lista legível de TUDO que o Tony mudou no PC, cada item com o comando para desfazer.
def list_activated() -> dict[str, Any]:
    items: list[dict[str, str]] = []
    if service.is_installed() or service.background_default(load_settings()):
        items.append({"what": "Tony sempre ligado com o PC (serviço) e pedidos em segundo plano",
                      "revert": "tony desligar-fundo"})
    if admin.status()["installed"]:
        items.append({"what": "Modo 'Sim sem senha' (ajudante tony-admin + regra do polkit)",
                      "revert": "tony desativar-admin"})
    if _boost_active():
        items.append({"what": f"Boost de rede (valores originais em {netboost._backup_file()})",
                      "revert": REVERT_BOOST})
    for path, description in SYSTEM_FILES.items():
        if Path(path).exists():
            items.append({"what": description, "file": path, "revert": REVERT_BOOST})
    items += _network_fix_and_legacy()
    for path, description in DOWNLOAD_FILES.items():
        if Path(path).exists():
            items.append({"what": description, "file": path, "revert": 'tony "reverte a aceleração dos downloads"'})
    items.append({"what": "Programa Tony, skill e navegador próprio", "file": str(load_settings().home),
                  "revert": "tony desinstalar (e apagar a pasta indicada)"})
    return {"activated": items, "revert_everything": "tony reverter-tudo",
            "note": "Os servidores de download mais rápidos (espelhos) não precisam ser revertidos: só mudam de "
                    "onde os pacotes são baixados."}


# "tony reverter-tudo": desfaz cada mudança que estiver ativa e mostra o que ainda restou (remaining).
def revert_all() -> dict[str, Any]:
    done: list[str] = []
    if _boost_active():
        result = netboost.revert()
        done.append("Boost de rede desfeito")
        done += result.get("restored", [])
    if any(Path(path).exists() for path in DOWNLOAD_FILES):
        done += netboost.revert_downloads().get("restored", [])
    if netfix.applied():
        done += ["Conserto da rede desfeito"] + netfix.revert().get("restored", [])
    settings = load_settings()
    if service.is_installed() or service.background_default(settings):
        # Import dentro da função ("preguiçoso"): só carrega o client quando precisa e evita import circular.
        from tony import client

        service.disable(settings, client.stop)
        done.append("Segundo plano desligado (o Tony não inicia mais com o PC)")
    if admin.status()["installed"]:
        admin.disable()
        done.append("Modo 'Sim sem senha' desativado (volta a pedir senha)")
    return {"reverted": done or ["Nada para reverter."], "remaining": list_activated()["activated"]}
