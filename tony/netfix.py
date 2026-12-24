"""Internet que não funciona numa rede (escola, trabalho, hotel, Wi-Fi com página de login).

  troubleshoot(sites)  só leitura: rede, DNS do PC x DNS da rede, página de login, site bloqueado pela rede
  fix()                1 'Sim': DNS que se adapta a qualquer rede (ajudante tony-admin net-dns-fix) e confere
  revert()             desfaz o conserto (tony-admin net-dns-revert)

Causa mais comum: o PC ignora o DNS da rede e exige servidores públicos em modo rígido (DNS-over-TLS ou
DNSSEC obrigatórios, domínio "~.", /etc/resolv.conf travado). Redes que bloqueiam DNS externo ficam sem
NENHUM site. Quando é a REDE que bloqueia um site (filtro da escola/empresa), o Tony só explica: nunca
tenta burlar o bloqueio.
"""

from __future__ import annotations

import html
import http.client
import os
import random
import re
import shutil
import socket
import ssl
import struct
import subprocess
import sys
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib.parse import urlsplit

from tony import admin, admin_dns
from tony.errors import TonyError

# Sites testados quando a pessoa não citou nenhum.
DEFAULT_SITES = ("google.com", "claude.ai", "chatgpt.com")
MAX_SITES = 5
PUBLIC_DNS = "1.1.1.1"
FIX_HINT = 'tony "conserta a internet"'
REVERT_HINT = 'tony "desfaz o conserto da rede"'
LOGIN_HINT = 'tony "faz login no wifi"'
# Endereços HTTP comuns: numa rede com página de login (portal), eles são desviados para o login.
# Endereços HTTP simples: se a rede "desvia" para outro site, é uma página de login (portal).
PORTAL_PROBES = ("http://connectivitycheck.gstatic.com/generate_204", "http://neverssl.com/")
LOGIN_WAIT_SECONDS = 300  # tempo para o usuário digitar o login da rede
RELEASE_POLL_SECONDS = 3
# Páginas de bloqueio de filtros de conteúdo (o DNS da rede devolve estes IPs no lugar do site).
# IPs conhecidos de páginas de bloqueio (ex.: filtro FortiGuard). O Tony só EXPLICA o bloqueio, nunca o contorna.
BLOCK_PAGE_IPS = {"208.91.112.55": "FortiGuard (Fortinet)", "2620:101:9000:53::55": "FortiGuard (Fortinet)"}
DNS_TIMEOUT = 2.5
CONNECT_TIMEOUT = 5.0
RESOLVE_TIMEOUT = 6.0
SETTLE_SECONDS = 2.0  # tempo para o DNS voltar depois de reiniciar o systemd-resolved
# Só aceita nomes de site válidos (letras, números, hífens e pontos).
SAFE_HOST = re.compile(r"^(?=.{1,253}$)[a-z0-9-]+(?:\.[a-z0-9-]+)+$")
PROBLEM_TEXT = {
    "legado": "Configuração de DNS de uma versão antiga do Tony (modo rígido) ainda ativa.",
    "dot_obrigatorio": "DNS-over-TLS obrigatório: redes que bloqueiam a porta 853 (escolas, empresas) ficam sem DNS.",
    "dnssec_obrigatorio": "DNSSEC obrigatório: redes cujo DNS não manda assinaturas ficam sem DNS.",
    "dns_da_rede_ignorado": "Domínio '~.': o PC ignora o DNS que a rede oferece e só aceita servidores públicos.",
    "resolv_travado": "/etc/resolv.conf travado (chattr +i) com servidores fixos: o DNS de cada rede nunca vale.",
    "resolv_fixo": "/etc/resolv.conf fixo, fora do systemd-resolved: alguns programas ignoram o DNS da rede.",
}


# ---------------------------------------------------------------- configuração do PC
# Procura configurações do PC que quebram o DNS em redes restritas (ex.: modo rígido antigo).
def config_problems() -> list[dict[str, Any]]:
    """O que no PC quebra o DNS em redes restritas (Linux com systemd-resolved). Vazio = nada."""
    if not sys.platform.startswith("linux"):
        return []
    found: list[dict[str, Any]] = []
    legacy = admin_dns.legacy_dns_files()
    if legacy:
        found.append({"code": "legado", "files": [str(f) for f in legacy]})
    eff = admin_dns.resolved_settings(admin_dns.resolved_files())
    if eff["DNSOverTLS"] in admin_dns.STRICT:
        found.append({"code": "dot_obrigatorio"})
    if eff["DNSSEC"] in admin_dns.STRICT:
        found.append({"code": "dnssec_obrigatorio"})
    if "~." in eff["Domains"]:
        found.append({"code": "dns_da_rede_ignorado"})
    resolv = admin_dns.resolv_conf_info()
    if admin_dns.resolv_needs_fix(resolv):
        found.append({"code": "resolv_travado" if resolv["immutable"] else "resolv_fixo"})
    return [{**p, "what": PROBLEM_TEXT[p["code"]]} for p in found]


def applied() -> bool:
    return admin_dns.ADAPT_CONF.exists() or admin_dns.NET_STATE.exists()


# ---------------------------------------------------------------- testes de rede (sem alterar nada)
def _nmcli(*args: str, timeout: int = 10) -> str:
    try:
        out = subprocess.run(["nmcli", *args], capture_output=True, text=True, timeout=timeout, errors="replace",
                             env={**os.environ, "LC_ALL": "C"})
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return out.stdout


def _fields(line: str) -> list[str]:
    return [part.replace("\\:", ":") for part in re.split(r"(?<!\\):", line)]


# Dados da conexão ativa pelo nmcli: rede, roteador, segurança e o DNS que a rede oferece.
def _link() -> dict[str, Any]:
    """Conexão ativa: rede, ponto de acesso (BSSID), MAC do PC, segurança e o DNS que a rede ofereceu."""
    if not sys.platform.startswith("linux") or not shutil.which("nmcli"):
        return {}
    for line in _nmcli("-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device").splitlines():
        dev, kind, state, name = (_fields(line) + ["", "", "", ""])[:4]
        if kind in ("wifi", "ethernet") and state.startswith("connected"):
            break
    else:
        return {"connected": False}
    info: dict[str, Any] = {"connected": True, "device": dev, "type": kind, "network": name, "network_dns": []}
    for line in _nmcli("-t", "-f", "GENERAL.HWADDR,IP4.DNS,IP6.DNS", "device", "show", dev).splitlines():
        key, _, value = line.partition(":")
        value = value.replace("\\:", ":").strip()
        if key == "GENERAL.HWADDR":
            info["pc_mac"] = value
        elif key.startswith(("IP4.DNS", "IP6.DNS")) and value:
            info["network_dns"].append(value)
    if kind == "wifi":
        for line in _nmcli("-t", "-f", "IN-USE,BSSID,SECURITY", "device", "wifi", "list", "ifname", dev,
                           "--rescan", "no").splitlines():
            fields = _fields(line)
            if len(fields) >= 3 and fields[0] == "*":
                info.update(access_point=fields[1], security=fields[2] or "aberta (sem senha)")
                break
    return info


def _connectivity() -> str:
    """'full' | 'portal' (pede login numa página) | 'limited' | 'none' | 'unknown' (NetworkManager)."""
    return _nmcli("networking", "connectivity", "check", timeout=20).strip() or "unknown"


def _skip_name(data: bytes, offset: int) -> int:
    while offset < len(data):
        size = data[offset]
        if size == 0:
            return offset + 1
        if size & 0xC0 == 0xC0:  # ponteiro de compressão (2 bytes)
            return offset + 2
        offset += size + 1
    raise ValueError("resposta DNS truncada")


def _a_records(data: bytes, query_id: int) -> list[str] | None:
    if len(data) < 12 or struct.unpack(">H", data[:2])[0] != query_id:
        return None
    flags, questions, answers = struct.unpack(">HHH", data[2:8])
    if not flags & 0x8000:  # não é uma resposta
        return None
    if flags & 0x000F:  # servidor respondeu, mas sem IP (nome não existe, recusado, filtro...)
        return []
    offset = 12
    for _ in range(questions):
        offset = _skip_name(data, offset) + 4
    ips = []
    for _ in range(answers):
        offset = _skip_name(data, offset)
        rtype, _cls, _ttl, length = struct.unpack(">HHIH", data[offset:offset + 10])
        offset += 10
        if rtype == 1 and length == 4:
            ips.append(socket.inet_ntoa(data[offset:offset + 4]))
        offset += length
    return ips


# Monta um pacote DNS "à mão" com struct e pergunta direto a um servidor (UDP porta 53).
# Assim dá para comparar: o DNS da rede responde? e o público?
def dns_query(server: str, host: str, port: int = 53, timeout: float = DNS_TIMEOUT) -> list[str] | None:
    """Pergunta o IP de `host` DIRETO a um servidor DNS (UDP). None = sem resposta (bloqueado/fora do ar)."""
    query_id = random.randint(0, 0xFFFF)
    qname = b"".join(bytes([len(label)]) + label.encode("idna") for label in host.strip(".").split("."))
    packet = struct.pack(">HHHHHH", query_id, 0x0100, 1, 0, 0, 0) + qname + b"\x00" + struct.pack(">HH", 1, 1)
    family = socket.AF_INET6 if ":" in server else socket.AF_INET
    try:
        with socket.socket(family, socket.SOCK_DGRAM) as sock:
            sock.settimeout(timeout)
            sock.sendto(packet, (server, port))
            return _a_records(sock.recv(4096), query_id)
    except (OSError, ValueError, struct.error, UnicodeError):
        return None


def _resolve(host: str) -> list[str] | None:
    """Resolve pelo sistema (mesmo caminho do navegador e do Claude). None = falhou ou travou."""
    box: dict[str, list[str]] = {}

    def work() -> None:
        try:
            box["ips"] = sorted({info[4][0] for info in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)})
        except OSError:
            pass

    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    worker.join(RESOLVE_TIMEOUT)
    return box.get("ips")


def _tcp_open(ip: str, port: int) -> bool:
    try:
        socket.create_connection((ip, port), timeout=CONNECT_TIMEOUT).close()
        return True
    except OSError:
        return False


# Testa a conexão HTTPS de verdade (porta 443 + aperto de mão TLS) com o nome do site.
def _https(host: str, ip: str) -> dict[str, Any]:
    """Conecta na porta 443 e faz o 'aperto de mão' HTTPS com o nome do site."""
    try:
        raw = socket.create_connection((ip, 443), timeout=CONNECT_TIMEOUT)
    except OSError:
        return {"ok": False, "cause": "network_block", "why": "A rede não deixa conectar no site (ou ele está fora do ar)."}
    try:
        with ssl.create_default_context().wrap_socket(raw, server_hostname=host):
            return {"ok": True, "why": "Abre normalmente nesta rede."}
    except ssl.SSLCertVerificationError as exc:
        message = exc.verify_message or str(exc)
        if re.search(r"expired|not yet valid", message, re.I):
            return {"ok": False, "cause": "clock", "why": f"Certificado recusado ({message}): relógio do PC errado."}
        return {"ok": False, "cause": "intercepted", "why": f"A rede intercepta o HTTPS deste site ({message})."}
    except OSError:
        return {"ok": False, "cause": "network_block", "why": "A conexão segura foi cortada: a rede bloqueia este site."}
    finally:
        raw.close()


# Para cada site, descobre em qual etapa falha: DNS do PC, DNS da rede, DNS público, conexão ou HTTPS.
def _check_site(host: str, network_dns: list[str], pc_rigid: bool) -> dict[str, Any]:
    """Por que um site abre ou não: DNS do PC, DNS da rede, DNS público, conexão ou HTTPS."""
    ips = _resolve(host)
    blocker = next((BLOCK_PAGE_IPS[ip] for ip in ips or [] if ip in BLOCK_PAGE_IPS), None)
    if blocker:
        return {"site": host, "ok": False, "dns": True, "cause": "network_block",
                "why": f"Bloqueado pelo filtro de conteúdo da rede ({blocker}): é regra da rede."}
    if ips:
        return {"site": host, "dns": True, **_https(host, next((a for a in ips if ":" not in a), ips[0]))}
    result: dict[str, Any] = {"site": host, "ok": False, "dns": False}
    via_network = next((r for r in (dns_query(s, host) for s in network_dns[:2]) if r is not None), None)
    if via_network:
        return {**result, "cause": "pc_dns", "why": "O DNS da rede responde, mas o PC não usa ele."}
    via_public = dns_query(PUBLIC_DNS, host)
    if via_public and via_network is None and (network_dns or pc_rigid):
        return {**result, "cause": "pc_dns", "why": "O DNS público responde no modo comum, mas o PC exige outro modo."}
    if via_public:
        return {**result, "cause": "network_block", "why": "O DNS da rede não entrega este site: filtro da rede."}
    return {**result, "cause": "no_dns", "why": "Nenhum DNS respondeu para este site."}


# ---------------------------------------------------------------- Wi-Fi com página de login (portal)
def _same_site(a: str | None, b: str | None) -> bool:
    a, b = (a or "").lower().removeprefix("www."), (b or "").lower().removeprefix("www.")
    return not b or a == b or a.endswith("." + b) or b.endswith("." + a)


def _redirect_target(url: str) -> str | None:
    """Pede um endereço HTTP comum; se a rede desvia para OUTRO site, devolve esse endereço (o login)."""
    parts = urlsplit(url)
    try:
        conn = http.client.HTTPConnection(parts.hostname, parts.port or 80, timeout=CONNECT_TIMEOUT)
        conn.request("GET", parts.path or "/", headers={"Host": parts.hostname, "User-Agent": "Mozilla/5.0"})
        resp = conn.getresponse()
        location = resp.getheader("Location") if 300 <= resp.status < 400 else None
        if not location:
            meta = re.search(rb"http-equiv=[\"']?refresh[^>]*url=([^\"'>\s]+)", resp.read(20000), re.I)
            location = meta.group(1).decode(errors="replace") if meta else None
        conn.close()
    except (OSError, http.client.HTTPException):
        return None
    return location if location and not _same_site(parts.hostname, urlsplit(location).hostname) else None


# Descobre se o Wi-Fi pede login e qual é o endereço da página.
def find_portal(site: str | None = None) -> str | None:
    """Endereço da página de login do Wi-Fi, ou None se a rede não pede login.

    Com `site`, o próprio portal costuma mandar o navegador para ele depois do login."""
    for url in ([f"http://{site}/"] if site else []) + list(PORTAL_PROBES):
        target = _redirect_target(url)
        if target:
            return target
    return None


def login_page_info(url: str) -> dict[str, Any]:
    """Título e instruções da página de login (ex.: 'use o usuário e a senha da conta SED')."""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Chrome/130"})
        with urllib.request.urlopen(req, timeout=CONNECT_TIMEOUT * 2) as resp:  # noqa: S310 — https do portal
            body = resp.read(300_000).decode("utf-8", "replace")
    except (OSError, ValueError):
        return {"address": url.split("?")[0]}
    title = re.search(r"<title[^>]*>(.*?)</title>", body, re.I | re.S)
    text = html.unescape(re.sub(r"\s+", " ", re.sub(r"<(script|style)\b.*?</\1>|<[^>]+>", " ", body, flags=re.S)))
    return {"address": url.split("?")[0], "title": title.group(1).strip() if title else None,
            "asks_password": bool(re.search(r"type=[\"']?password", body, re.I)), "text": text.strip()[:300]}


def _https_ready(host: str) -> bool:
    ips = _resolve(host)
    return bool(ips) and bool(_https(host, next((a for a in ips if ":" not in a), ips[0])).get("ok"))


# Depois do login, espera a internet ser liberada de verdade.
def wait_released(site: str | None, timeout: float = LOGIN_WAIT_SECONDS) -> bool:
    """Espera o login liberar a internet (o HTTPS do site passa a abrir de verdade)."""
    host, deadline = site or "www.google.com", time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _https_ready(host):
            return True
        time.sleep(RELEASE_POLL_SECONDS)
    return False


def _hosts(sites: list[str] | None) -> list[str]:
    hosts: list[str] = []
    for item in [*(sites or []), *DEFAULT_SITES]:
        host = re.sub(r"^[a-z]+://", "", item.strip().lower()).split("/")[0].split(":")[0]
        if SAFE_HOST.match(host) and host not in hosts:
            hosts.append(host)
    return hosts[:MAX_SITES]


# Transforma o diagnóstico numa explicação simples e no comando que resolve (se houver).
def _verdict(report: dict[str, Any]) -> tuple[str, str | None]:
    """(explicação para o usuário, comando que resolve ou None)."""
    link, problems, sites = report.get("network", {}), report.get("pc_dns_problems", []), report.get("sites", [])
    failed = [s for s in sites if not s.get("ok")]
    causes = {s.get("cause") for s in failed}
    rigid = "O DNS do PC está em modo rígido (ignora o DNS da rede e exige servidores públicos)" if problems else ""
    if link.get("connected") is False:
        return "Nenhuma rede conectada (Wi-Fi ou cabo).", 'tony "lista as redes wifi"'
    if link.get("connectivity") == "portal":
        return ("Esta rede pede login numa página (portal da escola/hotel): até entrar, os sites seguros (HTTPS) "
                f"ficam bloqueados. Rode {LOGIN_HINT}: abre a página de login, o usuário entra com os dados que ela "
                "pede e o Tony avisa quando liberar.", LOGIN_HINT)
    if "pc_dns" in causes or (problems and "no_dns" in causes):
        return (f"{rigid or 'O PC não está usando o DNS desta rede'}. A rede bloqueia esse modo, então nenhum site "
                f"abre. Conserto (1 'Sim'): {FIX_HINT}", FIX_HINT)
    if "clock" in causes:
        return "O relógio do PC está errado: os sites seguros recusam a conexão. Ative data/hora automática.", None
    if failed and len(failed) == len(sites):
        return ("A rede conectou mas não entrega internet (nenhum site responde). Reconecte, tente outra rede ou "
                "avise o responsável/TI da rede.", None)
    if failed:
        return (f"A rede bloqueia: {', '.join(s['site'] for s in failed)}. É regra da rede (filtro da escola/"
                "empresa), não defeito do PC: use os dados do celular (roteador do celular) ou peça liberação à TI. "
                "O Tony não burla bloqueios.", None)
    if problems:
        return (f"Internet OK nesta rede, mas {rigid[0].lower() + rigid[1:]}: em redes de escola/trabalho nenhum "
                f"site vai abrir. Previna com: {FIX_HINT}", FIX_HINT)
    return "Internet OK nesta rede.", None


# "a internet não funciona": só lê e explica, não muda nada.
def troubleshoot(sites: list[str] | None = None) -> dict[str, Any]:
    """Diagnóstico só de leitura: por que a internet (ou um site) não funciona nesta rede."""
    link, problems = _link(), config_problems()
    network_dns = [s for s in link.get("network_dns", []) if ":" not in s] or link.get("network_dns", [])
    hosts = _hosts(sites)
    with ThreadPoolExecutor(max_workers=len(hosts) + 4) as pool:
        portal = pool.submit(_connectivity) if link.get("connected") else None
        login = pool.submit(find_portal)  # o NetworkManager às vezes diz "full" mesmo com página de login
        public53 = pool.submit(lambda: dns_query(PUBLIC_DNS, "google.com") is not None)
        dot853 = pool.submit(_tcp_open, PUBLIC_DNS, 853)
        checks = list(pool.map(lambda host: _check_site(host, network_dns, bool(problems)), hosts))
    if portal:
        link["connectivity"] = portal.result()
    if login.result():
        link.update(connectivity="portal", login_page=login.result().split("?")[0])
    report: dict[str, Any] = {
        "network": link, "pc_dns_problems": problems, "sites": checks,
        "tests": {"public_dns_port_53": public53.result(), "dns_over_tls_port_853": dot853.result()},
    }
    report["verdict"], fix_with = _verdict(report)
    if fix_with:
        report["fix_with"] = fix_with
    return report


# ---------------------------------------------------------------- conserto (administrador, 1 'Sim')
# "conserta a internet": muda o DNS (com um "Sim" de administrador) e testa de novo.
def fix() -> dict[str, Any]:
    """O PC passa a usar o DNS de cada rede (com os servidores públicos junto). Confere em seguida."""
    if not sys.platform.startswith("linux"):
        raise TonyError("O conserto automático do DNS é só para Linux.",
                        "No Windows/macOS: deixe o DNS da conexão em automático e desligue DNS seguro/privado fixo.")
    problems = config_problems()
    if not problems:
        report = troubleshoot()
        out = {"fixed": False, "message": "O DNS do PC já se adapta à rede: não há o que consertar no PC.",
               "verdict": report["verdict"]}
        return {**out, "fix_with": report["fix_with"]} if "fix_with" in report else out
    question = ("Consertar a internet do PC?\n\n" + "\n".join(f"• {p['what']}" for p in problems)
                + "\n\nO Tony vai fazer o PC usar o DNS de cada rede (com os servidores públicos junto) e destravar "
                  f"o /etc/resolv.conf.\nDá para desfazer: {REVERT_HINT}")
    result = admin.run("net-dns-fix", question=question)
    time.sleep(SETTLE_SECONDS)
    after = troubleshoot()
    out = {"fixed": True, "changed": result.get("changed", []), "failed": result.get("failed", []),
           "verdict_now": after["verdict"], "sites_now": after["sites"],
           "remaining_problems": [p["what"] for p in after["pc_dns_problems"]], "revert_with": REVERT_HINT}
    return {**out, "tip": result["tip"]} if "tip" in result else out


def revert() -> dict[str, Any]:
    if not sys.platform.startswith("linux") or not applied():
        return {"reverted": False, "message": "Não há conserto de rede do Tony para desfazer."}
    result = admin.run("net-dns-revert", question="Desfazer o conserto da rede?\n\nAtenção: em redes de escola/"
                                                  "trabalho a internet pode voltar a não funcionar.")
    return {"reverted": True, **result}
