"""DNS que se adapta a qualquer rede — parte de administrador do Tony (Linux, só biblioteca padrão).

Instalado junto do ajudante em /usr/local/lib/tony/admin_dns.py (dono root). As funções de LEITURA
também servem ao diagnóstico do Tony (tony/netfix.py); as que ALTERAM o sistema só rodam como root,
pelas ações fechadas net-dns-fix / net-dns-revert do tony-admin.

Problema que resolve: o PC ignora o DNS da rede e exige servidores públicos em modo rígido
(DNS-over-TLS/DNSSEC obrigatórios, domínio "~.", /etc/resolv.conf travado com chattr +i). Redes que
bloqueiam DNS externo (escolas, empresas, hotéis) ficam sem NENHUM site.
"""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

# Este arquivo roda como ADMINISTRADOR (pelo ajudante tony-admin), por isso só usa a biblioteca padrão do Python.
# Toda mudança guarda o original com o sufixo .tony-bak para poder desfazer.
BAK = ".tony-bak"
RESOLVED_MAIN = Path("/etc/systemd/resolved.conf")
RESOLVED_DIR = Path("/etc/systemd/resolved.conf.d")
# Ordem do systemd: mesmo nome de arquivo -> a última pasta vence; entre nomes, o último (A-Z) vence.
RESOLVED_DROPIN_DIRS = (Path("/usr/lib/systemd/resolved.conf.d"), Path("/usr/local/lib/systemd/resolved.conf.d"),
                        Path("/run/systemd/resolved.conf.d"), RESOLVED_DIR)
RESOLVED_CONF = RESOLVED_DIR / "98-tony-dns.conf"  # DNS rápido do boost de rede
ADAPT_CONF = RESOLVED_DIR / "zz-tony-rede-adaptavel.conf"  # "zz": lido por último, vence os outros arquivos
LEGACY_GLOB = "99-tony-*.conf"  # scripts de rede antigos do Tony (nov/2026)
# /etc/resolv.conf diz ao sistema qual DNS usar. O systemd-resolved normalmente gerencia isso pelo "stub".
RESOLV_CONF = Path("/etc/resolv.conf")
STUB = Path("/run/systemd/resolve/stub-resolv.conf")
NET_STATE = Path("/var/lib/tony/rede-adaptavel.json")
LEGACY_SERVERS = {"1.1.1.1", "8.8.8.8", "9.9.9.9"}  # resolv.conf fixo que os scripts antigos travavam
STRICT = ("yes", "true", "1", "on")
# Servidores DNS públicos usados JUNTO com o da rede (nunca no lugar dele: redes de escola precisam do próprio DNS).
DNS = ("1.1.1.1#cloudflare-dns.com 8.8.8.8#dns.google 9.9.9.9#dns.quad9.net "
       "2606:4700:4700::1111#cloudflare-dns.com 2001:4860:4860::8888#dns.google")
FALLBACK = "1.0.0.1#cloudflare-dns.com 8.8.4.4#dns.google 149.112.112.112#dns.quad9.net"
# Sem DNS-over-TLS forçado e sem "~.": o DNS da própria rede responde junto (funciona em escola/trabalho).
BOOST_DNS_TEXT = ("# Tony: DNS rápido (Cloudflare/Google/Quad9), usado JUNTO com o DNS da própria rede\n"
                  f"[Resolve]\nDNS={DNS}\nFallbackDNS={FALLBACK}\nCache=yes\n")


# Roda um comando e NUNCA levanta exceção: devolve códigos (127 = programa ausente, 124 = demorou demais).
def run(cmd, timeout=120):
    """Roda um comando do sistema sem nunca levantar exceção (ausente = 127, demorou demais = 124)."""
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, errors="replace")
    except OSError as exc:
        return subprocess.CompletedProcess(cmd, 127, "", str(exc))
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 124, "", f"{cmd[0]} demorou demais")


def write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _text(path):
    try:
        return path.read_text(errors="ignore")
    except OSError:
        return ""


def resolved_active():
    return run(["systemctl", "is-active", "--quiet", "systemd-resolved"]).returncode == 0


def dns_already_custom():
    """O usuário (não o Tony) já escolheu servidores DNS?"""
    files = [RESOLVED_MAIN] + (sorted(RESOLVED_DIR.glob("*.conf")) if RESOLVED_DIR.is_dir() else [])
    return any("tony" not in f.name and re.search(r"^\s*DNS\s*=\s*\S", _text(f), re.M) for f in files)


# ---------------------------------------------------------------- leitura (diagnóstico e conserto)
# Os arquivos de configuração do DNS, na ordem em que o sistema lê (o último a definir algo vence).
def resolved_files():
    """resolved.conf + drop-ins na ordem em que o systemd-resolved lê (o último vence)."""
    dropins = {}
    for folder in RESOLVED_DROPIN_DIRS:
        if folder.is_dir():
            dropins.update({f.name: f for f in folder.glob("*.conf")})
    return [RESOLVED_MAIN] + [dropins[name] for name in sorted(dropins)]


# Calcula a configuração que realmente vale, juntando todos os arquivos na ordem certa.
def resolved_settings(files):
    """Valores efetivos: DNSOverTLS/DNSSEC/DNSStubListener (o último vence) e Domains ('Domains=' vazio zera)."""
    eff = {"DNSOverTLS": "", "DNSSEC": "", "DNSStubListener": "", "Domains": []}
    for file in files:
        section = ""
        for line in (raw.strip() for raw in _text(file).splitlines()):
            if line.startswith("["):
                section = line
            elif section == "[Resolve]" and "=" in line and not line.startswith(("#", ";")):
                key, value = (part.strip() for part in line.split("=", 1))
                if key == "Domains":
                    eff["Domains"] = eff["Domains"] + value.split() if value else []
                elif key in eff:
                    eff[key] = value.lower()
    return eff


def legacy_dns_files():
    """Sobras dos scripts de rede antigos do Tony (ex.: 99-tony-dns.conf com DNS-over-TLS obrigatório)."""
    return sorted(RESOLVED_DIR.glob(LEGACY_GLOB)) if RESOLVED_DIR.is_dir() else []


# Diagnóstico do /etc/resolv.conf: segue o systemd? está travado (chattr +i)? quais servidores?
def resolv_conf_info():
    """/etc/resolv.conf passa pelo systemd-resolved? Está travado (chattr +i)? Quais servidores lista?"""
    link = RESOLV_CONF.is_symlink()
    info = {"exists": RESOLV_CONF.exists() or link, "link": link, "content": _text(RESOLV_CONF), "immutable": False}
    info["servers"] = re.findall(r"^\s*nameserver\s+(\S+)", info["content"], re.M)
    info["ok"] = (bool(info["servers"]) and all(s.startswith("127.0.0.5") for s in info["servers"])) or (
        link and os.path.realpath(RESOLV_CONF).startswith(os.path.realpath(STUB.parent)))
    if info["exists"] and not link and shutil.which("lsattr"):
        flags = run(["lsattr", "-d", str(RESOLV_CONF)]).stdout.split()
        info["immutable"] = bool(flags) and "i" in flags[0]
    return info


def resolved_has_network_dns():
    """Alguma rede entregou DNS ao systemd-resolved? (NetworkManager/networkd entregam; connman/dhcpcd não)"""
    return bool(re.search(r"^Link \d+ \([^)]*\):[ \t]*\S", run(["resolvectl", "dns"]).stdout, re.M))


def resolv_needs_fix(info):
    """Travado com servidores fixos, ou fora do systemd-resolved quando é ele que recebe o DNS de cada rede."""
    return info["exists"] and not info["ok"] and (
        info["immutable"] or (resolved_active() and resolved_has_network_dns()))


# Gera um arquivo que desliga o "modo rígido" (DNS-over-TLS obrigatório) venha de onde vier.
def override_text(eff):
    """Arquivo que neutraliza o modo rígido vindo de QUALQUER outro arquivo (None = nada a neutralizar)."""
    lines = [f"{key}=no" for key in ("DNSOverTLS", "DNSSEC") if eff[key] in STRICT]
    if "~." in eff["Domains"]:
        others = " ".join(dict.fromkeys(d for d in eff["Domains"] if d != "~."))
        lines += ["Domains="] + ([f"Domains={others}"] if others else [])
    if not lines:
        return None
    return ("# Tony: DNS que se adapta a qualquer rede (escola, trabalho, Wi-Fi com página de login):\n"
            "# usa o DNS da própria rede junto com os servidores públicos.\n"
            "# Desfaz com: tony \"desfaz o conserto da rede\"\n[Resolve]\n" + "\n".join(lines) + "\n")


# ---------------------------------------------------------------- alterações (só como root)
def _load_state():
    try:
        return json.loads(_text(NET_STATE) or "{}")
    except ValueError:
        return {}


# Troca "atômica": cria o arquivo novo ao lado e renomeia por cima. O resolv.conf nunca fica faltando.
def _atomic(make):
    """Troca o /etc/resolv.conf de uma vez só: ele nunca fica faltando no meio do caminho."""
    tmp = RESOLV_CONF.with_name(RESOLV_CONF.name + ".tony-new")
    tmp.unlink(missing_ok=True)
    try:
        make(tmp)
        os.replace(tmp, RESOLV_CONF)
    finally:
        if tmp.is_symlink() or tmp.exists():
            tmp.unlink()


def restart_dns():
    if resolved_active():
        run(["systemctl", "restart", "systemd-resolved"])
        run(["resolvectl", "flush-caches"])
    if shutil.which("nmcli"):
        run(["nmcli", "general", "reload", "dns-rc", "dns-full"])  # reenvia o DNS de cada rede


def adapt_resolv_conf(state, changes):
    """Destrava o /etc/resolv.conf e faz ele seguir a rede (guarda o ORIGINAL para o net-dns-revert)."""
    info = resolv_conf_info()
    if not resolv_needs_fix(info):
        return
    if "resolv" not in state:  # o resolv.conf fixo dos scripts antigos não volta no revert: era o defeito
        backup = Path(str(RESOLV_CONF) + BAK)
        if not info["link"]:
            write(backup, info["content"])
        state["resolv"] = {"immutable": info["immutable"], "backup": str(backup),
                           "link_target": os.readlink(RESOLV_CONF) if info["link"] else None,
                           "restore": not info["link"] and set(info["servers"]) != LEGACY_SERVERS}
        write(NET_STATE, json.dumps(state, ensure_ascii=False))  # gravado ANTES de mexer no arquivo
    if info["immutable"]:
        run(["chattr", "-i", str(RESOLV_CONF)])
    stub_off = resolved_settings(resolved_files())["DNSStubListener"] in ("no", "false", "0", "off")
    target = STUB.with_name("resolv.conf") if stub_off else STUB
    if target.exists() and resolved_active() and resolved_has_network_dns():
        _atomic(lambda tmp: tmp.symlink_to(target))
        changes.append("/etc/resolv.conf agora segue a rede (systemd-resolved)"
                       + (", destravado (estava com chattr +i)" if info["immutable"] else ""))
    else:
        changes.append("/etc/resolv.conf destravado: o gerenciador de rede volta a pôr o DNS de cada rede")


# "conserta a internet": tira o modo rígido, volta a usar o DNS da rede e destrava o resolv.conf.
def net_dns_fix():
    """Tira o modo rígido, volta a usar o DNS da rede (junto com os públicos) e destrava o resolv.conf."""
    changes, failed, state = [], [], _load_state()
    for legacy in legacy_dns_files():
        shutil.move(str(legacy), str(legacy) + BAK)
        state.setdefault("legacy", []).append(str(legacy))
        changes.append(f"Desligada a config antiga do Tony {legacy.name} (DNS rígido; cópia: {legacy.name}{BAK})")
    if RESOLVED_CONF.exists():  # boost de versões anteriores forçava DNS-over-TLS: regrava no formato atual
        write(RESOLVED_CONF, BOOST_DNS_TEXT)
    text = override_text(resolved_settings([f for f in resolved_files() if f.name != ADAPT_CONF.name]))
    if text:
        write(ADAPT_CONF, text)
        changes.append("DNS se adapta à rede: usa o DNS da própria rede quando os servidores públicos estão bloqueados")
    else:
        ADAPT_CONF.unlink(missing_ok=True)
    if state or text:
        write(NET_STATE, json.dumps(state, ensure_ascii=False))
    try:
        adapt_resolv_conf(state, changes)
    except OSError as exc:
        failed.append(f"/etc/resolv.conf: {exc}")
    restart_dns()
    return {"changed": changes or ["Nada para consertar: o DNS já se adapta à rede."], "failed": failed}


# Desfaz o conserto (mas não volta o modo rígido antigo, que era justamente o defeito).
def net_dns_revert():
    """Desfaz o net-dns-fix. A configuração antiga do Tony (modo rígido) NÃO volta: ela era o defeito."""
    restored, failed, state = [], [], _load_state()
    if ADAPT_CONF.exists():
        ADAPT_CONF.unlink()
        restored.append("DNS adaptável desligado (as outras configurações de DNS voltam a valer)")
    resolv = state.get("resolv") or {}
    try:
        if resolv.get("restore") and Path(resolv.get("backup", "")).is_file():
            _atomic(lambda tmp: shutil.copy2(resolv["backup"], tmp))
            if resolv.get("immutable"):
                run(["chattr", "+i", str(RESOLV_CONF)])
            restored.append("/etc/resolv.conf de volta ao original" + (" (travado)" if resolv.get("immutable") else ""))
        elif resolv.get("link_target"):
            _atomic(lambda tmp: tmp.symlink_to(resolv["link_target"]))
            restored.append(f"/etc/resolv.conf aponta de novo para {resolv['link_target']}")
    except OSError as exc:
        failed.append(f"/etc/resolv.conf: {exc} (o estado foi mantido para tentar de novo)")
    if not failed:
        NET_STATE.unlink(missing_ok=True)
    restart_dns()
    kept = [f"{p} (versão antiga do Tony, DNS em modo rígido; cópia em {p}{BAK})" for p in state.get("legacy", [])]
    if resolv and not resolv.get("restore") and not resolv.get("link_target"):
        kept.append(f"/etc/resolv.conf fixo da versão antiga do Tony (cópia em {resolv.get('backup')})")
    return {"restored": restored or ["Nada para desfazer."], "not_restored": kept, "failed": failed}
