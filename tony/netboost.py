"""Boost de rede: diagnóstico, otimização e reversão (Linux com NetworkManager).

O que o boost faz (tudo reversível com "reverte o boost da rede"):
1. Desliga a economia de energia do Wi-Fi (o maior ganho real: menos quedas e menos atraso).
2. Ajusta o TCP para redes ruins: BBR + fila fq (aguenta perda de pacotes), MTU probing
   (evita conexões travadas) e buffers maiores.
3. Recomenda a melhor faixa/rede (2,4 GHz alcança mais longe; 5 GHz é mais rápida de perto).

O que NÃO faz: aumentar a potência do rádio acima do limite legal/da antena — isso não é
possível por software de forma legal e segura.

Backup do estado original em ~/.tony/netboost-backup.json; a reversão restaura dele.
Mudanças de sistema pedem a senha uma única vez (janela do pkexec).
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from tony import admin, netfix
from tony.config import load_settings
from tony.errors import TonyError

SYSCTL_FILE = "/etc/sysctl.d/98-tony-boost.conf"
# Ajustes do kernel para a rede: "fq" + "bbr" deixam o TCP mais rápido e com menos atraso.
BOOST_SYSCTL = {
    "net.core.default_qdisc": "fq",
    "net.ipv4.tcp_congestion_control": "bbr",
    "net.ipv4.tcp_mtu_probing": "1",
    "net.ipv4.tcp_slow_start_after_idle": "0",
    "net.core.rmem_max": "16777216",
    "net.core.wmem_max": "16777216",
}
POWERSAVE_DISABLE = "2"  # NetworkManager: 2 = desligado, 3 = ligado, 0 = padrão
GOOD_5GHZ_SIGNAL = 50  # % mínimo para preferir 5 GHz
WEAK_SIGNAL_DBM = -70
# Só aceita nomes de placa de rede "normais": nunca passamos texto estranho para comandos de administrador.
SAFE_DEVICE = re.compile(r"^[A-Za-z0-9_.:-]{1,32}$")


def _run(cmd: list[str], timeout: int = 20) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, errors="replace")


# Onde ficam os valores ORIGINAIS antes do boost, para o revert devolver tudo como era.
def _backup_file() -> Path:
    return load_settings().home / "netboost-backup.json"


def legacy_sysctl() -> list[Path]:
    """Ajustes de TCP deixados pelos scripts de rede antigos do Tony (99-tony-*.conf)."""
    return sorted(Path(SYSCTL_FILE).parent.glob("99-tony-*.conf"))


def _require_linux_nm() -> None:
    if not sys.platform.startswith("linux"):
        raise TonyError("O boost automático ainda só funciona no Linux.",
                        'No Windows/macOS use tony "diagnostica a rede" e siga as recomendações.')
    if not shutil.which("nmcli"):
        raise TonyError("NetworkManager (nmcli) não encontrado.", "O boost precisa do NetworkManager.")


def _active_connections() -> list[dict[str, str]]:
    out = _run(["nmcli", "-t", "-f", "UUID,TYPE,DEVICE,NAME", "con", "show", "--active"]).stdout
    conns = []
    for line in out.splitlines():
        parts = re.split(r"(?<!\\):", line, maxsplit=3)
        if len(parts) == 4 and parts[1] in ("802-11-wireless", "802-3-ethernet") and SAFE_DEVICE.match(parts[2]):
            conns.append({"uuid": parts[0], "type": "wifi" if "wireless" in parts[1] else "ethernet",
                          "device": parts[2], "name": parts[3].replace("\\:", ":")})
    return conns


def _sysctl(key: str) -> str | None:
    result = _run(["sysctl", "-n", key])
    return result.stdout.strip() if result.returncode == 0 else None


# Lê sinal, faixa (2.4/5 GHz) e velocidade da conexão Wi-Fi.
def _wifi_link(device: str) -> dict[str, Any]:
    info: dict[str, Any] = {}
    if not shutil.which("iw"):
        return info
    out = _run(["iw", "dev", device, "link"]).stdout
    for key, pattern in (("ssid", r"SSID: (.+)"), ("freq_mhz", r"freq: ([\d.]+)"), ("signal_dbm", r"signal: (-?\d+)"),
                         ("rx_mbps", r"rx bitrate: ([\d.]+)"), ("tx_mbps", r"tx bitrate: ([\d.]+)")):
        m = re.search(pattern, out)
        if m:
            info[key] = m.group(1).strip() if key == "ssid" else float(m.group(1))
    ps = _run(["iw", "dev", device, "get", "power_save"]).stdout
    info["power_save"] = "on" in ps.lower()
    return info


def _ethernet_link(device: str) -> dict[str, Any]:
    if not shutil.which("ethtool"):
        return {}
    out = _run(["ethtool", device]).stdout
    speed = re.search(r"Speed: (\d+)", out)
    duplex = re.search(r"Duplex: (\w+)", out)
    return {"speed_mbps": int(speed.group(1)) if speed else None, "duplex": duplex.group(1) if duplex else None}


# Acha a versão 5 GHz da mesma rede (ex.: "Casa" e "Casa_5G"), que costuma ser mais rápida.
def _same_router_networks(ssid: str) -> list[dict[str, Any]]:
    """Redes do mesmo roteador (ex.: 'Casa' e 'Casa_5G') com sinal e faixa."""
    base = re.sub(r"[-_ ]?(?:5g|5ghz|2g|2\.4g|2ghz|6g)$", "", ssid, flags=re.I).lower()
    out = _run(["nmcli", "-t", "-f", "SSID,FREQ,SIGNAL", "dev", "wifi", "list"]).stdout
    nets: dict[str, dict[str, Any]] = {}
    for line in out.splitlines():
        parts = re.split(r"(?<!\\):", line)
        if len(parts) >= 3 and parts[0] and parts[0].lower().startswith(base):
            freq = int(re.sub(r"\D", "", parts[1]) or 0)
            signal = int(parts[2] or 0)
            if parts[0] not in nets or nets[parts[0]]["signal"] < signal:
                nets[parts[0]] = {"ssid": parts[0], "band": "5 GHz" if freq >= 4900 else "2,4 GHz", "signal": signal}
    return sorted(nets.values(), key=lambda n: -n["signal"])


def _wifi_tips(entry: dict[str, Any], tips: list[str]) -> None:
    if entry.get("power_save"):
        tips.append("Economia de energia do Wi-Fi ligada: o boost desliga (menos quedas e atraso).")
    if entry.get("signal_dbm", 0) <= WEAK_SIGNAL_DBM:
        tips.append(f"Sinal fraco ({entry['signal_dbm']:.0f} dBm): aproxime o PC do roteador, tire obstáculos "
                    "(paredes, metal, micro-ondas) ou use repetidor/mesh/cabo.")
    nets = _same_router_networks(entry.get("ssid", entry["name"]))
    if len(nets) > 1:
        entry["same_router_networks"] = nets
        best = next((n for n in nets if n["band"] == "5 GHz" and n["signal"] >= GOOD_5GHZ_SIGNAL), nets[0])
        if best["ssid"] != entry.get("ssid"):
            tips.append(f"A rede '{best['ssid']}' ({best['band']}, sinal {best['signal']}%) deve ser melhor: "
                        f"tony 'conecta no wifi \"{best['ssid']}\"'.")


# "diagnostica a rede": só lê e dá dicas, não muda nada.
def diagnose() -> dict[str, Any]:
    _require_linux_nm()
    conns = _active_connections()
    if not conns:
        raise TonyError("Nenhuma conexão Wi-Fi/cabo ativa.", 'Conecte numa rede: tony "lista as redes wifi".')
    report: dict[str, Any] = {"connections": [], "tcp": {k: _sysctl(k) for k in BOOST_SYSCTL}, "tips": []}
    for conn in conns:
        entry: dict[str, Any] = dict(conn)
        if conn["type"] == "wifi":
            entry.update(_wifi_link(conn["device"]))
            entry["powersave_setting"] = _run(["nmcli", "-g", "802-11-wireless.powersave", "con", "show",
                                               conn["uuid"]]).stdout.strip()
            _wifi_tips(entry, report["tips"])
        else:
            entry.update(_ethernet_link(conn["device"]))
            if entry.get("speed_mbps") and entry["speed_mbps"] < 1000:
                report["tips"].append(f"Cabo negociou só {entry['speed_mbps']} Mbps: troque o cabo (Cat5e/Cat6) "
                                      "ou a porta do roteador.")
        report["connections"].append(entry)
    if report["tcp"].get("net.ipv4.tcp_congestion_control") != "bbr":
        report["tips"].append("TCP sem BBR: o boost ativa (melhor em redes que perdem pacotes).")
    dns_problems = netfix.config_problems()
    if dns_problems:
        report["dns_problems"] = [p["what"] for p in dns_problems]
        report["tips"].append(f"DNS em modo rígido: em redes de escola/trabalho nenhum site abre. Conserte: {netfix.FIX_HINT}")
    report["boost_active"] = Path(SYSCTL_FILE).exists()
    return report


MEDIUM_OPTIONS = {"Wi-Fi": "wifi", "Cabo (ethernet)": "cabo", "Os dois": "ambos"}
MEDIUM_NAMES = {"wifi": "Wi-Fi", "cabo": "cabo (ethernet)", "ambos": "Wi-Fi e cabo"}


def _speed() -> float | None:
    from tony.network import speed_test

    try:
        return speed_test()["download_mbps"]
    except Exception:  # noqa: BLE001 — medição é só informativa
        return None


def _ask_medium(report: dict[str, Any]) -> str:
    active = {c["type"] for c in report["connections"]}
    default = 1 if active == {"ethernet"} else 2 if active == {"wifi", "ethernet"} else 0
    choice = admin.choose("Sua internet chega por Cabo ou por Wi-Fi?", list(MEDIUM_OPTIONS), default)
    if choice is None:
        raise TonyError("Pergunta cancelada. Nada foi alterado.", 'Ou diga direto: tony "ativa o boost de rede no wifi".')
    return MEDIUM_OPTIONS[choice]


# Pergunta Cabo ou Wi-Fi e pede UM único "Sim" antes de mudar qualquer coisa.
def ask_and_confirm(medium: str | None = None) -> str:
    """Pergunta Cabo/Wi-Fi (se não veio na frase) e pede o ÚNICO 'Sim' do boost. Devolve o meio."""
    report = diagnose()
    medium = medium or _ask_medium(report)
    if not admin.confirm(f"Confirma ativar o melhor boost de internet para {MEDIUM_NAMES[medium]}?\n\n"
                         "O Tony mede a velocidade no fast.com antes e depois e mostra a comparação.\n"
                         "Este 'Sim' vale como autorização de administrador para o boost.\n"
                         'Dá para desfazer quando quiser: tony "reverter boost de rede"'):
        raise TonyError("O usuário respondeu 'Não'. Nada foi alterado.", "Só repita se o usuário pedir.")
    return medium


# Aplica o boost (ajustes do kernel, Wi-Fi sem economia de energia) e mede antes/depois.
def boost(medium: str | None = None, measure: bool = True, confirmed: bool = False) -> dict[str, Any]:
    """Boost SÓ da rede: pergunta Cabo/Wi-Fi, confirma, aplica e mede antes/depois."""
    if not confirmed:
        medium = ask_and_confirm(medium)
    report = diagnose()
    name = MEDIUM_NAMES[medium]
    before = _speed() if measure else None
    backup_path = _backup_file()
    first = not backup_path.exists()
    result = admin.run("net-boost", medium, question="", confirmed=True)
    if first:  # guarda só o estado ORIGINAL (rodar 2x não perde o original)
        backup = {"medium": medium, "sysctl": report["tcp"], "previous": result.get("previous", {}),
                  "powersave": {c["uuid"]: c.get("powersave_setting") or "0" for c in report["connections"]
                                if c["type"] == "wifi"}}
        backup_path.parent.mkdir(parents=True, exist_ok=True)
        backup_path.write_text(json.dumps(backup, indent=2), encoding="utf-8")
    changed = list(result.get("changed", []))
    if medium in ("wifi", "ambos"):
        for conn in report["connections"]:
            if conn["type"] == "wifi":
                _run(["nmcli", "con", "modify", conn["uuid"], "802-11-wireless.powersave", POWERSAVE_DISABLE])
                changed.append(f"Economia de energia do Wi-Fi desligada em '{conn['name']}' (fica salvo)")
    after_speed = _speed() if measure else None
    after = diagnose()
    out: dict[str, Any] = {"boosted": True, "medium": name, "changed": changed,
                           "already_ok": result.get("already_ok", []), "tips": after["tips"],
                           "revert_with": 'tony "reverte o boost da rede"', "backup": str(backup_path),
                           "note": "O limite é a velocidade do seu plano e do roteador; o boost faz o PC aproveitar o "
                                   "máximo dela (sinal do rádio não muda — para sinal péssimo: mais perto do roteador, "
                                   "cabo ou repetidor/mesh)."}
    if before and after_speed:
        out["speed_mbps"] = {"antes": before, "depois": after_speed,
                             "diferenca": f"{(after_speed - before) / before * 100:+.0f}%"}
    if result.get("tip"):
        out["tip"] = result["tip"]
    return out


# Volta todos os valores originais guardados no backup.
def revert() -> dict[str, Any]:
    _require_linux_nm()
    backup_path = _backup_file()
    if not backup_path.exists() and not Path(SYSCTL_FILE).exists() and not legacy_sysctl():
        return {"reverted": False, "message": "Não há boost aplicado para reverter."}
    backup = (json.loads(backup_path.read_text(encoding="utf-8")) if backup_path.exists()
              else {"sysctl": {}, "powersave": {}})
    args = [f"{k}={v}" for k, v in backup["sysctl"].items() if v and k in BOOST_SYSCTL]
    if any(v in ("0", "3", "default", "enable") for v in backup["powersave"].values()):
        args.append("powersave_on=1")
    args += [f"{k}={v}" for k, v in backup.get("previous", {}).items()]
    result = admin.run("net-revert", *args, question="Permitir que o Tony desfaça o boost de rede "
                                                     "(volta tudo ao que era antes)?")
    restored = list(result.get("restored", []))
    for uuid, value in backup["powersave"].items():
        _run(["nmcli", "con", "modify", uuid, "802-11-wireless.powersave", value or "0"])
        restored.append(f"Economia de energia do Wi-Fi de volta ao original ({value or '0'})")
    backup_path.unlink(missing_ok=True)
    return {"reverted": True, "restored": restored}


# Instalações mais rápidas: pacotes em paralelo e servidores de download mais próximos.
def faster_downloads() -> dict[str, Any]:
    """Downloads/instalações mais rápidos: pacotes em paralelo + espelhos mais rápidos (separado da rede)."""
    if not sys.platform.startswith("linux"):
        raise TonyError("Ainda só no Linux.", "No Windows/macOS os instaladores já escolhem o servidor sozinhos.")
    result = admin.run("downloads-boost", question="Permitir que o Tony acelere downloads e instalações de "
                                                   "programas? (pacotes em paralelo + servidores mais rápidos, 1-3 min)")
    return {"done": True, **result, "revert_with": 'tony "reverte a aceleração dos downloads"'}


def revert_downloads() -> dict[str, Any]:
    if not sys.platform.startswith("linux"):
        raise TonyError("Ainda só no Linux.", "Nada a reverter neste sistema.")
    return admin.run("downloads-revert", question="Desfazer a aceleração de downloads e voltar à configuração original?")
