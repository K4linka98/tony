#!/usr/bin/python3 -I
"""tony-admin — ajudante de administrador do Tony (Linux).

Instalado em /usr/local/lib/tony/tony-admin (dono root, só root escreve) por `tony ativar-admin`.
Uma regra do polkit deixa o usuário da sessão ativa rodá-lo SEM senha; o Tony mostra antes uma
janela "Sim/Não". Por segurança ele só aceita esta lista FECHADA de ações, com argumentos
validados — nunca executa comandos livres:

  status                      versão do ajudante
  net-boost wifi|cabo|ambos   boost SÓ da rede (TCP, Wi-Fi sem economia de energia, placa a cabo, DNS)
  net-revert [chave=valor…]   desfaz o boost de rede e restaura os valores originais informados
  net-dns-fix                 DNS que se adapta a qualquer rede (tira o modo rígido, destrava o resolv.conf)
  net-dns-revert              desfaz o net-dns-fix
  downloads-boost             downloads em paralelo + espelhos mais rápidos (instalar programas)
  downloads-revert            desfaz a aceleração de downloads (restaura os backups)
  pkg-install nome…           instala pacotes dos repositórios oficiais
  uninstall                   remove este ajudante e a regra do polkit

Só biblioteca padrão + o admin_dns.py instalado ao lado (dono root): não importa nada da pasta do usuário.
"""

import importlib.util
import json
import os
import re
import shutil
import sys
from pathlib import Path

# Este arquivo é instalado em /usr/local/lib/tony e roda como ROOT (administrador) pelo pkexec.
# Por isso: só biblioteca padrão, e TODO valor recebido é validado pelas regex SAFE_* abaixo.
HELPER_VERSION = "3"
HELPER_PATH = "/usr/local/lib/tony/tony-admin"
POLICY_PATH = "/usr/share/polkit-1/actions/io.github.tony.admin.policy"
SYSCTL_FILE = Path("/etc/sysctl.d/98-tony-boost.conf")
NM_WIFI_CONF = Path("/etc/NetworkManager/conf.d/98-tony-wifi.conf")
PACMAN_CONF = Path("/etc/pacman.conf")
DNF_CONF = Path("/etc/dnf/dnf.conf")
BAK = ".tony-bak"
PARALLEL = 10
BOOST_SYSCTL = {
    "net.core.default_qdisc": "fq",
    "net.ipv4.tcp_congestion_control": "bbr",
    "net.ipv4.tcp_mtu_probing": "1",
    "net.ipv4.tcp_slow_start_after_idle": "0",
    "net.core.rmem_max": "16777216",
    "net.core.wmem_max": "16777216",
}
# Listas brancas: só letras, números e poucos símbolos. Nada de espaço, ";" ou "$" que permitiria
# injetar comandos como administrador.
SAFE_VALUE = re.compile(r"^[A-Za-z0-9_.-]{1,32}$")
SAFE_DEV = re.compile(r"^[A-Za-z0-9_.-]{1,15}$")
SAFE_PKG = re.compile(r"^[a-z0-9][a-z0-9@._+-]{0,99}$")


# Carrega o admin_dns.py (as regras de DNS) que é instalado junto com este ajudante.
def _load_dns():
    """admin_dns.py vem junto: no pacote (testes, diagnóstico) ou ao lado deste arquivo (ajudante isolado, -I)."""
    if __package__:
        from tony import admin_dns
        return admin_dns
    spec = importlib.util.spec_from_file_location("admin_dns", Path(__file__).resolve().with_name("admin_dns.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


dns = _load_dns()
run, write, resolved_active = dns.run, dns.write, dns.resolved_active


def sysctl_get(key):
    out = run(["sysctl", "-n", key])
    return out.stdout.strip() if out.returncode == 0 else None


def wireless_devices():
    return sorted(p.parent.name for p in Path("/sys/class/net").glob("*/wireless"))


def reload_nm():
    if shutil.which("nmcli"):
        if run(["nmcli", "general", "reload", "conf"]).returncode != 0:
            run(["systemctl", "reload", "NetworkManager"])


# ---------------------------------------------------------------- ações
def ethernet_devices():
    return sorted(p.name for p in Path("/sys/class/net").iterdir()
                  if (p / "device").exists() and not (p / "wireless").exists()
                  and (p / "type").read_text().strip() == "1" and SAFE_DEV.match(p.name))


def eee_enabled(dev):
    out = run(["ethtool", "--show-eee", dev]).stdout
    return bool(re.search(r"EEE status:\s*enabled", out))


def rings(dev):
    """(rx_max, tx_max, rx_atual, tx_atual) ou None."""
    out = run(["ethtool", "-g", dev]).stdout
    nums = [re.findall(r"^(RX|TX):\s+(\d+)", part, re.M) for part in out.split("Current hardware settings")]
    if len(nums) != 2:
        return None
    mx, cur = dict(nums[0]), dict(nums[1])
    try:
        return int(mx["RX"]), int(mx["TX"]), int(cur["RX"]), int(cur["TX"])
    except (KeyError, ValueError):
        return None


# Escreve os ajustes de TCP e guarda os valores antigos em "changes" (para o revert).
def boost_tcp(changes):
    settings = {}
    for key, value in BOOST_SYSCTL.items():
        now = sysctl_get(key)
        if key.endswith("mem_max") and now and now.isdigit() and int(now) >= int(value):
            continue  # buffers: nunca diminui
        settings[key] = value
    if "bbr" not in (sysctl_get("net.ipv4.tcp_available_congestion_control") or ""):
        run(["modprobe", "tcp_bbr"])
    write(SYSCTL_FILE, "# Tony: boost de rede (desfaz com: tony \"reverte o boost da rede\")\n"
          + "".join(f"{k} = {v}\n" for k, v in settings.items()))
    run(["sysctl", "-q", "-p", str(SYSCTL_FILE)])
    changes += [f"TCP: {k} = {v}" for k, v in settings.items()]


def boost_wifi(changes):
    for dev in wireless_devices():
        run(["iw", "dev", dev, "set", "power_save", "off"])
        changes.append(f"{dev}: economia de energia do Wi-Fi desligada agora")
    if shutil.which("nmcli"):
        write(NM_WIFI_CONF, "# Tony: Wi-Fi sem economia de energia em todas as redes\n[connection]\nwifi.powersave = 2\n")
        reload_nm()
        changes.append("Wi-Fi sem economia de energia em TODAS as redes (atuais e futuras)")


# Cabo: desliga a economia de energia da placa (EEE) e aumenta os buffers (rings) se der.
def boost_cable(changes, skipped, previous):
    devices = ethernet_devices()
    if not devices:
        skipped.append("Nenhuma placa de rede a cabo encontrada")
    if devices and not shutil.which("ethtool"):
        skipped.append("ethtool não instalado: ajustes da placa a cabo pulados")
        return
    for dev in devices:
        if eee_enabled(dev):
            run(["ethtool", "--set-eee", dev, "eee", "off"])
            previous[f"eee_{dev}"] = "on"
            changes.append(f"{dev}: economia de energia da placa (EEE) desligada — menos atrasos")
        else:
            skipped.append(f"{dev}: EEE já desligado ou não suportado")
        ring = rings(dev)
        if ring and (ring[2] < ring[0] or ring[3] < ring[1]):
            run(["ethtool", "-G", dev, "rx", str(ring[0]), "tx", str(ring[1])])
            previous[f"ring_{dev}"] = f"{ring[2]}:{ring[3]}"
            changes.append(f"{dev}: buffers da placa no máximo (RX {ring[0]}, TX {ring[1]})")
        elif ring:
            skipped.append(f"{dev}: buffers da placa já no máximo")


# Aplica o boost do meio escolhido (wifi, cabo ou ambos) e devolve o que mudou.
def net_boost(medium):
    if medium not in ("wifi", "cabo", "ambos"):
        raise SystemExit(json.dumps({"ok": False, "error": f"Meio inválido: {medium!r}"}, ensure_ascii=False))
    changes, skipped, previous = [], [], {}
    boost_tcp(changes)
    if medium in ("wifi", "ambos"):
        boost_wifi(changes)
    if medium in ("cabo", "ambos"):
        boost_cable(changes, skipped, previous)
    if resolved_active() and not dns.dns_already_custom():
        write(dns.RESOLVED_CONF, dns.BOOST_DNS_TEXT)
        run(["systemctl", "restart", "systemd-resolved"])
        changes.append("DNS rápido (Cloudflare/Google/Quad9) junto com o DNS da rede: funciona em qualquer Wi-Fi")
    else:
        skipped.append("DNS já personalizado (mantido)")
    return {"changed": changes, "already_ok": skipped, "previous": previous}


# Volta cada valor anotado no boost.
def net_revert(args):
    restored = []
    for file in (SYSCTL_FILE, NM_WIFI_CONF):
        file.unlink(missing_ok=True)
    for legacy in sorted(SYSCTL_FILE.parent.glob("99-tony-*.conf")):  # scripts de rede antigos do Tony
        legacy.unlink(missing_ok=True)
        restored.append(f"Ajuste antigo do Tony removido: {legacy.name} (vale por completo ao reiniciar o PC)")
    had_dns = dns.RESOLVED_CONF.exists()
    dns.RESOLVED_CONF.unlink(missing_ok=True)
    powersave_on = False
    for arg in args:
        key, _, value = arg.partition("=")
        if key == "powersave_on":
            powersave_on = value == "1"
        elif key in BOOST_SYSCTL and SAFE_VALUE.match(value):
            run(["sysctl", "-q", "-w", f"{key}={value}"])
            restored.append(f"{key} = {value}")
        elif key.startswith("eee_") and SAFE_DEV.match(key[4:]) and value == "on":
            run(["ethtool", "--set-eee", key[4:], "eee", "on"])
            restored.append(f"{key[4:]}: EEE ligado de novo")
        elif key.startswith("ring_") and SAFE_DEV.match(key[5:]) and re.fullmatch(r"\d{1,6}:\d{1,6}", value):
            rx, tx = value.split(":")
            run(["ethtool", "-G", key[5:], "rx", rx, "tx", tx])
            restored.append(f"{key[5:]}: buffers de volta a RX {rx}, TX {tx}")
    if powersave_on:
        for dev in wireless_devices():
            run(["iw", "dev", dev, "set", "power_save", "on"])
    reload_nm()
    if had_dns and resolved_active():
        run(["systemctl", "restart", "systemd-resolved"])
    return {"restored": restored}


def downloads_boost():
    """Downloads/instalações: pacotes em paralelo + espelhos mais rápidos."""
    changes = []
    if PACMAN_CONF.exists():
        text = PACMAN_CONF.read_text(errors="ignore")
        if not re.search(r"^\s*ParallelDownloads", text, re.M):
            if not Path(str(PACMAN_CONF) + BAK).exists():
                shutil.copy2(PACMAN_CONF, str(PACMAN_CONF) + BAK)
            new, count = re.subn(r"^#\s*ParallelDownloads.*$", f"ParallelDownloads = {PARALLEL}", text, flags=re.M)
            if not count:
                new = re.sub(r"^\[options\]\s*$", f"[options]\nParallelDownloads = {PARALLEL}", text, count=1, flags=re.M)
            PACMAN_CONF.write_text(new)
            changes.append(f"pacman baixando {PARALLEL} pacotes ao mesmo tempo")
        else:
            changes.append("pacman já baixava em paralelo (mantido)")
    if DNF_CONF.exists() and "max_parallel_downloads" not in DNF_CONF.read_text(errors="ignore"):
        if not Path(str(DNF_CONF) + BAK).exists():
            shutil.copy2(DNF_CONF, str(DNF_CONF) + BAK)
        with open(DNF_CONF, "a", encoding="utf-8") as fh:
            fh.write(f"\nmax_parallel_downloads={PARALLEL}\nfastestmirror=True\n")
        changes.append(f"dnf baixando {PARALLEL} pacotes ao mesmo tempo, espelho mais rápido")
    changes.append(mirrors()["what"])
    return {"changed": changes}


def downloads_revert():
    restored = []
    for conf in (PACMAN_CONF, DNF_CONF, Path("/etc/pacman.d/mirrorlist")):
        bak = Path(str(conf) + BAK)
        if bak.exists():
            shutil.move(str(bak), str(conf))
            restored.append(f"{conf} restaurado do backup")
    return {"restored": restored or ["Nada para restaurar (configuração original mantida)."]}


def mirrors():
    if shutil.which("cachyos-rate-mirrors"):
        out, what = run(["cachyos-rate-mirrors"], timeout=900), "CachyOS + Arch (cachyos-rate-mirrors)"
    elif shutil.which("reflector") and Path("/etc/pacman.d/mirrorlist").exists():
        bak = Path("/etc/pacman.d/mirrorlist" + BAK)
        if not bak.exists():
            shutil.copy2("/etc/pacman.d/mirrorlist", bak)
        out = run(["reflector", "--latest", "20", "--protocol", "https", "--sort", "rate",
                   "--save", "/etc/pacman.d/mirrorlist"], timeout=900)
        what = "Arch: 20 espelhos HTTPS mais rápidos (reflector)"
    elif shutil.which("dnf"):
        out, what = run(["dnf", "makecache", "--refresh"], timeout=900), "Fedora: cache renovado (fastestmirror)"
    elif shutil.which("apt-get"):
        out, what = run(["apt-get", "update"], timeout=900), "Debian/Ubuntu: listas atualizadas"
    else:
        raise SystemExit(json.dumps({"ok": False, "error": "Gerenciador de pacotes não reconhecido."}, ensure_ascii=False))
    if out.returncode != 0:
        raise SystemExit(json.dumps({"ok": False, "error": (out.stderr or out.stdout)[-400:]}, ensure_ascii=False))
    return {"what": what}


# Instala pacotes do sistema (nomes validados por SAFE_PKG antes).
def pkg_install(names):
    bad = [n for n in names if not SAFE_PKG.match(n)]
    if not names or bad:
        raise SystemExit(json.dumps({"ok": False, "error": f"Nome de pacote inválido: {bad or '(vazio)'}"}, ensure_ascii=False))
    if shutil.which("pacman"):
        cmd = ["pacman", "-S", "--needed", "--noconfirm", *names]
    elif shutil.which("apt-get"):
        cmd = ["apt-get", "install", "-y", *names]
    elif shutil.which("dnf"):
        cmd = ["dnf", "install", "-y", *names]
    elif shutil.which("zypper"):
        cmd = ["zypper", "--non-interactive", "install", *names]
    else:
        raise SystemExit(json.dumps({"ok": False, "error": "Gerenciador de pacotes não reconhecido."}, ensure_ascii=False))
    out = run(["env", "DEBIAN_FRONTEND=noninteractive", *cmd], timeout=1800)
    if out.returncode != 0:
        raise SystemExit(json.dumps({"ok": False, "error": (out.stderr or out.stdout)[-600:]}, ensure_ascii=False))
    return {"installed": names}


def uninstall():
    Path(POLICY_PATH).unlink(missing_ok=True)
    Path(HELPER_PATH).with_name("admin_dns.py").unlink(missing_ok=True)
    Path(HELPER_PATH).unlink(missing_ok=True)
    return {"uninstalled": True}


# Ponto de entrada: confere que está como root, fixa um PATH seguro e roda SÓ ações da lista "actions".
def main(argv):
    if os.geteuid() != 0:
        print(json.dumps({"ok": False, "error": "Rode via pkexec."}, ensure_ascii=False))
        return 1
    os.environ["PATH"] = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
    action, args = (argv[0] if argv else ""), argv[1:]
    actions = {
        "status": lambda: {"version": HELPER_VERSION},
        "net-boost": lambda: net_boost(args[0] if args else ""),
        "net-revert": lambda: net_revert(args),
        "net-dns-fix": dns.net_dns_fix,
        "net-dns-revert": dns.net_dns_revert,
        "downloads-boost": downloads_boost,
        "downloads-revert": downloads_revert,
        "pkg-install": lambda: pkg_install(args),
        "uninstall": uninstall,
    }
    if action not in actions:
        print(json.dumps({"ok": False, "error": f"Ação não permitida: {action!r}"}, ensure_ascii=False))
        return 2
    print(json.dumps({"ok": True, **actions[action]()}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
