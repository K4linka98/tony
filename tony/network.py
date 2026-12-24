"""Rede: internet ok?, IPs, ping, site no ar, DNS, velocidade, Wi-Fi (listar/conectar), dispositivos e portas.

Tudo funciona em Linux, macOS e Windows usando só a biblioteca padrão + comandos do sistema.
Só `wifi_connect` altera algo (conecta numa rede); o resto é leitura.
"""

from __future__ import annotations

import ipaddress
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from typing import Any

from tony import __version__
from tony.errors import TonyError

HTTP_TIMEOUT = 10
# O teste de velocidade baixa 25 MB de um servidor da Cloudflare e mede quanto tempo levou.
SPEED_TEST_BYTES = 25_000_000
SPEED_TEST_URL = "https://speed.cloudflare.com/__down?bytes={n}"
PUBLIC_IP_URLS = ("https://api.ipify.org", "https://ifconfig.me/ip", "https://icanhazip.com")
USER_AGENT = f"tony/{__version__}"


# Roda um programa de rede (ping, nmcli, ip...) com tempo máximo, sem nunca travar o Tony.
def _run(cmd: list[str], timeout: int = 20) -> str:
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, errors="replace")
    except FileNotFoundError as exc:
        raise TonyError(f"Comando não encontrado: {cmd[0]}", "Rode `tony doctor` para ver o que instalar.") from exc
    except subprocess.TimeoutExpired as exc:
        raise TonyError(f"O comando {cmd[0]} demorou demais.", "Tente de novo.") from exc
    return (out.stdout or "") + (out.stderr or "")


def _http_get(url: str, timeout: float = HTTP_TIMEOUT, method: str = "GET") -> tuple[int, bytes, float]:
    request = urllib.request.Request(url, method=method, headers={"User-Agent": USER_AGENT})
    start = time.monotonic()
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:  # noqa: S310 — URL http(s) validada antes
            body = resp.read() if method == "GET" else b""
            return resp.status, body, time.monotonic() - start
    except urllib.error.HTTPError as exc:
        return exc.code, b"", time.monotonic() - start


# Truque: "conectar" um socket UDP não manda nada pela rede, mas faz o sistema escolher a placa de rede;
# aí lemos qual IP local ele escolheu.
def local_ip() -> str | None:
    """IP do PC na rede local (sem mandar nada pela rede: só escolhe a rota)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        try:
            sock.connect(("1.1.1.1", 80))
            return sock.getsockname()[0]
        except OSError:
            return None


# IP público (como a internet vê você): pergunta a sites que só respondem o IP, um de cada vez.
def public_ip() -> str | None:
    for url in PUBLIC_IP_URLS:
        try:
            status, body, _ = _http_get(url, timeout=5)
            text = body.decode().strip()
            if status == 200 and ipaddress.ip_address(text):
                return text
        except (OSError, ValueError):
            continue
    return None


# "a internet está funcionando?": testa DNS e uma conexão real, e mostra os IPs.
def status() -> dict[str, Any]:
    """Internet funcionando? DNS? IPs."""
    result: dict[str, Any] = {"hostname": socket.gethostname(), "local_ip": local_ip()}
    try:
        socket.getaddrinfo("google.com", 443)
        result["dns"] = True
    except OSError:
        result["dns"] = False
    try:
        status_code, _, seconds = _http_get("https://www.google.com/generate_204", timeout=6)
        result["internet"] = status_code in (200, 204)
        result["latency_ms"] = round(seconds * 1000)
    except OSError as exc:
        result["internet"] = False
        result["problem"] = str(exc)
    if result["internet"]:
        result["public_ip"] = public_ip()
    else:
        result["hint"] = ('Sem internet/DNS: rode tony "a internet não funciona nessa rede" (descobre se é o DNS do '
                          "PC, a página de login do Wi-Fi ou bloqueio da rede).")
    return result


def _host(target: str) -> str:
    target = target.strip().strip("\"'")
    target = re.sub(r"^[a-z]+://", "", target, flags=re.I).split("/")[0].split(":")[0]
    if not re.fullmatch(r"[A-Za-z0-9.\-:]+", target):
        raise TonyError(f"Endereço inválido: {target!r}", "Use algo como google.com ou 192.168.0.1.")
    return target


# Mede o tempo de ida e volta até um site (latência).
def ping(target: str, count: int = 4) -> dict[str, Any]:
    host = _host(target)
    flag = "-n" if sys.platform == "win32" else "-c"
    out = _run(["ping", flag, str(count), host], timeout=count * 3 + 10)
    times = [float(t.replace(",", ".")) for t in re.findall(r"(?:time|tempo)[=<]\s*([\d.,]+)\s*ms", out, re.I)]
    result: dict[str, Any] = {"host": host, "replies": len(times), "sent": count}
    if times:
        result.update(min_ms=min(times), avg_ms=round(sum(times) / len(times), 1), max_ms=max(times))
    else:
        result["output"] = out.strip()[-500:]
    result["reachable"] = bool(times)
    return result


# "o site X está no ar?": faz uma requisição e mostra o código HTTP (200 = ok).
def site_check(target: str) -> dict[str, Any]:
    url = target.strip().strip("\"'")
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    _host(url)
    try:
        code, _, seconds = _http_get(url, method="GET")
        return {"url": url, "online": code < 500, "status": code, "response_ms": round(seconds * 1000)}
    except (OSError, ValueError) as exc:
        return {"url": url, "online": False, "error": str(exc)}


def dns_lookup(target: str) -> dict[str, Any]:
    host = _host(target)
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError as exc:
        raise TonyError(f"Não resolvi {host}: {exc}", "Confira o nome do site.") from exc
    return {"host": host, "addresses": sorted({info[4][0] for info in infos})}


# Velocidade = bytes baixados / segundos, convertido para megabits por segundo.
def speed_test() -> dict[str, Any]:
    """Velocidade de download aproximada (baixa ~25 MB da Cloudflare)."""
    request = urllib.request.Request(SPEED_TEST_URL.format(n=SPEED_TEST_BYTES), headers={"User-Agent": USER_AGENT})
    start = time.monotonic()
    total = 0
    with urllib.request.urlopen(request, timeout=60) as resp:  # noqa: S310
        while chunk := resp.read(256 * 1024):
            total += len(chunk)
    seconds = time.monotonic() - start
    samples = []
    for _ in range(3):  # tempo de conexão TCP = ida e volta real, sem o "aperto de mão" TLS
        try:
            begin = time.monotonic()
            socket.create_connection(("speed.cloudflare.com", 443), timeout=5).close()
            samples.append(time.monotonic() - begin)
        except OSError:
            continue
    ping_ms = round(min(samples) * 1000) if samples else None
    return {"download_mbps": round(total * 8 / seconds / 1_000_000, 1), "downloaded_mb": round(total / 1e6, 1),
            "seconds": round(seconds, 1), "latency_ms": ping_ms, "server": "Cloudflare"}


# ---------------------------------------------------------------- Wi-Fi
# Lista as redes Wi-Fi visíveis (nmcli no Linux, netsh no Windows).
def wifi_list() -> dict[str, Any]:
    if sys.platform.startswith("linux"):
        if not shutil.which("nmcli"):
            raise TonyError("nmcli (NetworkManager) não encontrado.", "Instale o NetworkManager para gerenciar Wi-Fi.")
        out = _run(["nmcli", "-t", "-f", "IN-USE,SSID,SIGNAL,SECURITY", "dev", "wifi", "list", "--rescan", "auto"])
        nets = []
        for line in out.splitlines():
            parts = re.split(r"(?<!\\):", line)
            if len(parts) >= 4 and parts[1]:
                nets.append({"ssid": parts[1].replace("\\:", ":"), "signal": int(parts[2] or 0),
                             "security": parts[3] or "aberta", "connected": parts[0] == "*"})
        return {"networks": sorted(nets, key=lambda n: -n["signal"])}
    if sys.platform == "win32":
        out = _run(["netsh", "wlan", "show", "networks", "mode=bssid"])
        ssids = re.findall(r"^SSID \d+ : (.*)$", out, re.M)
        signals = re.findall(r"(?:Signal|Sinal)\s*:\s*(\d+)%", out)
        return {"networks": [{"ssid": s, "signal": int(signals[i]) if i < len(signals) else None}
                             for i, s in enumerate(ssids)]}
    out = _run(["system_profiler", "SPAirPortDataType"], timeout=30)
    return {"raw": out[-4000:]}


def wifi_connect(ssid: str, password: str | None) -> dict[str, Any]:
    if sys.platform.startswith("linux"):
        cmd = ["nmcli", "dev", "wifi", "connect", ssid] + (["password", password] if password else [])
    elif sys.platform == "darwin":
        cmd = ["networksetup", "-setairportnetwork", "en0", ssid] + ([password] if password else [])
    else:
        cmd = ["netsh", "wlan", "connect", f"name={ssid}"]
    out = _run(cmd, timeout=45)
    ok = not re.search(r"error|erro|falh|fail|could not|não foi", out, re.I)
    result: dict[str, Any] = {"ssid": ssid, "connected": ok, "output": out.strip()[-400:]}
    if not ok and sys.platform == "win32":
        result["hint"] = "No Windows, conecte uma vez pela barra de tarefas para salvar a senha; depois o Tony reconecta."
    return result


# ---------------------------------------------------------------- dispositivos e portas
# Aparelhos que o PC já viu na rede local (tabela de vizinhos), sem varrer a rede.
def devices() -> dict[str, Any]:
    """Aparelhos que o PC já viu na rede local (tabela ARP/vizinhos)."""
    if sys.platform.startswith("linux") and shutil.which("ip"):
        out = _run(["ip", "neigh"])
        found = [{"ip": m.group(1), "mac": m.group(2), "state": m.group(3)}
                 for m in re.finditer(r"^(\S+) .*?lladdr (\S+)(?: \w+)*? (\w+)\s*$", out, re.M)]
    else:
        out = _run(["arp", "-a"])
        found = [{"ip": m.group(1), "mac": m.group(2).replace("-", ":")}
                 for m in re.finditer(r"\(?(\d+\.\d+\.\d+\.\d+)\)?\s+(?:at\s+)?([0-9a-fA-F]{1,2}(?:[:-][0-9a-fA-F]{1,2}){5})", out)]
    return {"local_ip": local_ip(), "count": len(found), "devices": found,
            "note": "Lista aparelhos que conversaram com este PC recentemente; não é uma varredura completa."}


# Portas abertas neste PC e qual programa usa cada uma (ss / netstat).
def open_ports() -> dict[str, Any]:
    """Portas abertas (escutando) neste PC e qual programa usa cada uma."""
    if sys.platform.startswith("linux") and shutil.which("ss"):
        out = _run(["ss", "-tulnpH"])
        ports = []
        for line in out.splitlines():
            cols = line.split()
            if len(cols) >= 5:
                proc = re.search(r'"([^"]+)"', line)
                ports.append({"proto": cols[0], "address": cols[4], "program": proc.group(1) if proc else None})
        return {"listening": ports}
    if sys.platform == "win32":
        out = _run(["netstat", "-ano", "-p", "TCP"])
        return {"listening": [line.split() for line in out.splitlines() if "LISTEN" in line.upper()]}
    out = _run(["lsof", "-nP", "-iTCP", "-sTCP:LISTEN"])
    return {"listening": out.splitlines()[1:]}
