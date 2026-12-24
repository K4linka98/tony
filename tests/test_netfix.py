"""Internet que não funciona numa rede: frases, DNS em modo rígido, conserto/reversão e veredito."""

import json
import os
import socket
import struct
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from tony import admin_dns, admin_helper, netfix
from tony.errors import hint_for
from tony.parser import parse

# Igual ao PC que ficava sem internet na rede da escola (DNS-over-TLS/DNSSEC obrigatórios + "~.").
STRICT_LEGACY = "[Resolve]\nDNS=1.1.1.1 8.8.8.8 9.9.9.9\nFallbackDNS=1.0.0.1\nDNSOverTLS=yes\nDNSSEC=yes\nCache=yes\n"
USER_DNS = "[Resolve]\nDNS=1.1.1.1 1.0.0.1\nDomains=~.\n"
LEGACY_RESOLV = "nameserver 1.1.1.1\nnameserver 8.8.8.8\nnameserver 9.9.9.9\noptions edns0 trust-ad\n"


@pytest.mark.parametrize(("phrase", "kind", "sites"), [
    ("a internet não funciona nessa rede", "net_troubleshoot", None),
    ("nessa rede o claude não entra", "net_troubleshoot", ["claude.ai"]),
    ("não consigo entrar no site meucurso.com.br", "net_troubleshoot", ["meucurso.com.br"]),
    ("o wifi da escola conecta mas nenhum site abre", "net_troubleshoot", None),
    ("estou sem internet", "net_troubleshoot", None),
    ("o wifi conecta mas fica sem internet", "net_troubleshoot", None),
    ("por que o chatgpt não abre?", "net_troubleshoot", ["chatgpt.com"]),
    ("não tô conseguindo acessar o claude", "net_troubleshoot", ["claude.ai"]),
    ("conserta a internet", "net_fix", None),
    ("arruma o wifi", "net_fix", None),
    ("resolve o problema da internet", "net_fix", None),
    ("faz a internet funcionar nessa rede", "net_fix", None),
    ("corrige o dns", "net_fix", None),
    ("desfaz o conserto da rede", "net_fix_revert", None),
    ("reverte o conserto da internet", "net_fix_revert", None),
])
def test_repair_phrases(phrase, kind, sites):
    action = parse(phrase)[0]
    assert action.kind == kind
    assert action.params.get("sites") == sites


@pytest.mark.parametrize(("phrase", "kind"), [
    ("resolve google.com", "dns_lookup"), ("a internet está funcionando?", "net_status"),
    ("diagnostica a rede", "net_diagnose"), ("reverte o boost da rede", "net_revert"),
    ('digita "a internet não funciona"', "type_text"), ("volta a internet ao normal", "net_revert"),
    ("abre o claude.ai", "navigate"), ("conecta no wifi sem senha", "wifi_connect"),
])
def test_repair_phrases_do_not_steal_other_actions(phrase, kind):
    assert parse(phrase)[0].kind == kind


@pytest.mark.parametrize("phrase", ["lista as redes sem internet", "carrega a pagina sem imagens",
                                    "não quero que o tony abra o navegador"])
def test_loose_negations_are_not_network_complaints(phrase):
    assert parse(phrase)[0].kind not in ("net_troubleshoot", "net_fix")


@pytest.fixture()
def school_pc(tmp_path, monkeypatch):
    """systemd-resolved e /etc/resolv.conf falsos, iguais aos do PC que não navegava na rede da escola."""
    etc = tmp_path / "etc"
    dropins = etc / "resolved.conf.d"
    dropins.mkdir(parents=True)
    (etc / "resolved.conf").write_text("[Resolve]\n")
    (dropins / "99-tony-dns.conf").write_text(STRICT_LEGACY)
    (dropins / "dns.conf").write_text(USER_DNS)
    resolv = etc / "resolv.conf"
    resolv.write_text(LEGACY_RESOLV)
    stub = tmp_path / "run" / "stub-resolv.conf"
    stub.parent.mkdir()
    stub.write_text("nameserver 127.0.0.53\n")
    calls, flags = [], {"immutable": True, "fed": True}

    def fake_run(cmd, timeout=120):
        calls.append(cmd)
        if cmd[0] == "chattr":
            flags["immutable"] = cmd[1] == "+i"
        if cmd[:2] == ["resolvectl", "dns"]:
            out = "Global: 1.1.1.1\nLink 2 (enp1s0):\nLink 3 (wlan0):" + (" 10.0.0.53 8.8.8.8\n" if flags["fed"] else "\n")
        elif cmd[:2] == ["lsattr", "-d"]:
            out = f"{'----i----' if flags['immutable'] else '---------'} {cmd[-1]}"
        else:
            out = ""
        return subprocess.CompletedProcess(cmd, 0, out, "")

    for name, value in {
        "RESOLVED_MAIN": etc / "resolved.conf", "RESOLVED_DIR": dropins, "RESOLVED_DROPIN_DIRS": (dropins,),
        "RESOLVED_CONF": dropins / "98-tony-dns.conf", "ADAPT_CONF": dropins / "zz-tony-rede-adaptavel.conf",
        "RESOLV_CONF": resolv, "STUB": stub, "NET_STATE": tmp_path / "var" / "rede.json",
        "run": fake_run, "resolved_active": lambda: True,
    }.items():
        monkeypatch.setattr(admin_dns, name, value)
    monkeypatch.setattr(admin_dns.shutil, "which", lambda name: f"/usr/bin/{name}")
    return {"dropins": dropins, "resolv": resolv, "stub": stub, "calls": calls, "flags": flags}


def test_detects_everything_that_broke_the_school_network(school_pc):
    codes = [p["code"] for p in netfix.config_problems()]
    assert codes == ["legado", "dot_obrigatorio", "dnssec_obrigatorio", "dns_da_rede_ignorado", "resolv_travado"]


def test_fix_follows_the_network_and_revert_never_brings_back_the_rigid_mode(school_pc):
    dropins, resolv = school_pc["dropins"], school_pc["resolv"]
    result = admin_dns.net_dns_fix()
    assert not (dropins / "99-tony-dns.conf").exists()
    assert (dropins / "99-tony-dns.conf.tony-bak").read_text() == STRICT_LEGACY
    override = (dropins / "zz-tony-rede-adaptavel.conf").read_text()
    assert "Domains=\n" in override and "DNSOverTLS" not in override and "DNSSEC" not in override
    assert resolv.is_symlink() and Path(os.readlink(resolv)) == school_pc["stub"]
    assert ["chattr", "-i", str(resolv)] in school_pc["calls"]
    assert ["systemctl", "restart", "systemd-resolved"] in school_pc["calls"]
    assert netfix.config_problems() == [] and result["changed"] and not result["failed"]
    assert (dropins / "dns.conf").read_text() == USER_DNS  # o arquivo do usuário não é tocado

    reverted = admin_dns.net_dns_revert()
    assert not (dropins / "zz-tony-rede-adaptavel.conf").exists()
    assert resolv.is_symlink() and not (dropins / "99-tony-dns.conf").exists()
    assert len(reverted["not_restored"]) == 2 and not reverted["failed"]


def test_revert_gives_back_a_resolv_conf_written_by_the_user(school_pc):
    resolv = school_pc["resolv"]
    resolv.write_text("nameserver 192.168.0.1\n")
    admin_dns.net_dns_fix()
    admin_dns.net_dns_revert()
    assert not resolv.is_symlink() and resolv.read_text() == "nameserver 192.168.0.1\n"
    assert ["chattr", "+i", str(resolv)] in school_pc["calls"]


def test_old_tony_resolv_conf_is_recognized_even_with_comments(school_pc):
    school_pc["resolv"].write_text("# Tony\nnameserver 9.9.9.9\nnameserver 1.1.1.1\nnameserver 8.8.8.8\n")
    admin_dns.net_dns_fix()
    assert json.loads(admin_dns.NET_STATE.read_text())["resolv"]["restore"] is False


def test_without_stub_the_resolv_conf_is_only_unlocked(school_pc):
    school_pc["stub"].unlink()
    result = admin_dns.net_dns_fix()
    resolv = school_pc["resolv"]
    assert not resolv.is_symlink() and resolv.read_text() == LEGACY_RESOLV
    assert ["chattr", "-i", str(resolv)] in school_pc["calls"] and not result["failed"]


def test_resolv_conf_is_left_alone_when_no_network_feeds_resolved(school_pc):
    school_pc["flags"].update(fed=False, immutable=False)
    school_pc["resolv"].write_text("nameserver 192.168.1.1\n")  # escrito pelo dhcpcd/connman: funciona
    admin_dns.net_dns_fix()
    assert not school_pc["resolv"].is_symlink()
    assert "resolv" not in json.loads(admin_dns.NET_STATE.read_text())


def test_fix_twice_keeps_the_original_backup(school_pc):
    admin_dns.net_dns_fix()
    second = admin_dns.net_dns_fix()
    state = json.loads(admin_dns.NET_STATE.read_text())
    assert state["resolv"]["restore"] is False and second["failed"] == []


def test_activated_lists_old_tony_leftovers(school_pc, monkeypatch):
    from tony import activated, netboost

    monkeypatch.setattr(netboost, "legacy_sysctl", lambda: [])
    items = activated._network_fix_and_legacy()
    assert any("versão antiga" in i["what"] and i["revert"] == netfix.FIX_HINT for i in items)
    assert any("travado" in i["what"] for i in items)


def test_override_only_neutralizes_what_is_rigid():
    text = admin_dns.override_text({"DNSOverTLS": "yes", "DNSSEC": "allow-downgrade",
                                    "Domains": ["~.", "~corp.local"]})
    assert "DNSOverTLS=no" in text and "DNSSEC" not in text and "Domains=\nDomains=~corp.local\n" in text
    assert admin_dns.override_text({"DNSOverTLS": "opportunistic", "DNSSEC": "", "Domains": []}) is None


def test_resolved_settings_follow_systemd_rules(tmp_path):
    first, second = tmp_path / "a.conf", tmp_path / "b.conf"
    first.write_text("[Resolve]\nDomains=~.\nDNSOverTLS=yes\n")
    second.write_text("[Resolve]\nDomains=\nDNSOverTLS=opportunistic\n# DNSSEC=yes\n[Outro]\nDNSSEC=yes\n")
    assert admin_dns.resolved_settings([first, second]) == {"DNSOverTLS": "opportunistic", "DNSSEC": "",
                                                            "DNSStubListener": "", "Domains": []}


def test_boost_dns_never_forces_dns_over_tls_nor_ignores_the_network():
    assert "DNSOverTLS" not in admin_dns.BOOST_DNS_TEXT and "Domains" not in admin_dns.BOOST_DNS_TEXT


def test_run_never_raises_for_missing_commands():
    assert admin_dns.run(["comando-que-nao-existe-tony"]).returncode == 127


def test_helper_runs_the_new_actions_only_as_root(monkeypatch, school_pc, capsys):
    monkeypatch.setenv("PATH", os.environ.get("PATH", ""))
    monkeypatch.setattr(admin_helper.os, "geteuid", lambda: 0)
    assert admin_helper.main(["net-dns-fix"]) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True
    monkeypatch.setattr(admin_helper.os, "geteuid", lambda: 1000)
    assert admin_helper.main(["net-dns-revert"]) == 1


def test_installed_helper_finds_its_dns_part_in_isolated_mode(tmp_path):
    """Como em /usr/local/lib/tony: python3 -I (sem o pacote no sys.path) e admin_dns.py ao lado."""
    source = Path(admin_helper.__file__).parent
    (tmp_path / "tony-admin").write_bytes((source / "admin_helper.py").read_bytes())
    (tmp_path / "admin_dns.py").write_bytes((source / "admin_dns.py").read_bytes())
    out = subprocess.run([sys.executable, "-I", str(tmp_path / "tony-admin"), "status"],
                         capture_output=True, text=True, timeout=60)
    assert json.loads(out.stdout.strip().splitlines()[-1]) == {"ok": False, "error": "Rode via pkexec."}


def _report(sites, problems=(), connectivity="full"):
    return {"network": {"connected": True, "connectivity": connectivity},
            "pc_dns_problems": [{"code": code, "what": code} for code in problems], "sites": sites}


def test_verdict_offers_the_fix_when_the_pc_ignores_the_network_dns():
    text, fix = netfix._verdict(_report([{"site": "claude.ai", "ok": False, "cause": "pc_dns"}],
                                        ["dot_obrigatorio"], "limited"))
    assert fix == netfix.FIX_HINT and "modo rígido" in text


def test_verdict_sends_to_the_login_page_first():
    text, fix = netfix._verdict(_report([{"site": "google.com", "ok": False, "cause": "pc_dns"}], [], "portal"))
    assert fix == netfix.LOGIN_HINT and "login" in text


def test_verdict_never_offers_to_bypass_a_network_block():
    text, fix = netfix._verdict(_report([{"site": "google.com", "ok": True},
                                         {"site": "claude.ai", "ok": False, "cause": "network_block"}]))
    assert fix is None and "claude.ai" in text and "não burla" in text


def test_verdict_warns_before_the_user_reaches_a_school_network():
    text, fix = netfix._verdict(_report([{"site": "google.com", "ok": True}], ["dns_da_rede_ignorado"]))
    assert fix == netfix.FIX_HINT and text.startswith("Internet OK")


def test_dns_query_reads_the_answer_of_a_specific_server():
    server = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    server.bind(("127.0.0.1", 0))

    def answer():
        data, addr = server.recvfrom(512)
        reply = (data[:2] + struct.pack(">HHHHH", 0x8180, 1, 1, 0, 0) + data[12:]
                 + b"\xc0\x0c" + struct.pack(">HHIH", 1, 1, 60, 4) + socket.inet_aton("10.0.0.53"))
        server.sendto(reply, addr)

    threading.Thread(target=answer, daemon=True).start()
    try:
        assert netfix.dns_query("127.0.0.1", "claude.ai", port=server.getsockname()[1]) == ["10.0.0.53"]
    finally:
        server.close()


def test_dns_query_returns_none_when_nobody_answers():
    silent = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    silent.bind(("127.0.0.1", 0))
    try:
        assert netfix.dns_query("127.0.0.1", "claude.ai", port=silent.getsockname()[1], timeout=0.3) is None
    finally:
        silent.close()


def test_dns_errors_point_to_the_network_troubleshooter():
    assert "não funciona nessa rede" in hint_for(OSError("[Errno -3] Temporary failure in name resolution"))


def test_engine_knows_the_new_actions():
    from tony.engine import _files_and_network

    assert {"net_troubleshoot", "net_fix", "net_fix_revert"} <= set(_files_and_network("x", {}, None))


# ---------------------------------------------------------------- Wi-Fi com página de login (portal)
MERAKI = ("https://na.network-auth.com/splash/X-example.0.000/auth?mac=00%3A11%3A22%3A33%3A44%3A55"
          "&client_mac=66:77:88:99:AA:BB&continue_url=http%3A%2F%2F127.0.0.1%2F")


@pytest.mark.parametrize(("phrase", "site"), [
    ("faz login no wifi", None),
    ("faz login no wifi para abrir meucurso.com.br", "meucurso.com.br"),
    ("abre a página de login do wifi", None),
    ("loga na rede da escola", None),
])
def test_wifi_login_phrases(phrase, site):
    action = parse(phrase)[0]
    assert action.kind == "net_portal_login" and action.params.get("site") == site


@pytest.mark.parametrize("phrase", ["busca como fazer login no wifi", "faz login no youtube",
                                    'digita "faz login no wifi"'])
def test_wifi_login_phrases_do_not_steal_others(phrase):
    assert parse(phrase)[0].kind != "net_portal_login"


@pytest.fixture()
def fake_http():
    """Servidor HTTP local que responde como a rede (portal Meraki, internet liberada, redirecionamento)."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    behavior = {"status": 204, "location": None}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 — nome exigido pelo http.server
            self.send_response(behavior["status"])
            if behavior["location"]:
                self.send_header("Location", behavior["location"])
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield behavior, f"http://127.0.0.1:{server.server_address[1]}/generate_204"
    server.shutdown()


def test_find_portal_spots_the_meraki_login_even_with_the_site_inside_the_link(fake_http, monkeypatch):
    behavior, url = fake_http
    monkeypatch.setattr(netfix, "PORTAL_PROBES", (url,))
    behavior.update(status=307, location=MERAKI)  # o continue_url contém o próprio site: não pode confundir
    assert netfix.find_portal() == MERAKI
    behavior.update(status=204, location=None)  # internet liberada
    assert netfix.find_portal() is None
    behavior.update(status=301, location="https://www.127.0.0.1/curso")  # http -> https do mesmo site
    assert netfix.find_portal() is None
    behavior.update(status=302, location="/login")  # endereço relativo = mesmo site
    assert netfix.find_portal() is None


def test_wait_released_returns_as_soon_as_https_opens(monkeypatch):
    answers = iter([False, False, True])
    monkeypatch.setattr(netfix, "_https_ready", lambda host: next(answers))
    monkeypatch.setattr(netfix, "RELEASE_POLL_SECONDS", 0)
    assert netfix.wait_released("meucurso.com.br", timeout=5) is True
    monkeypatch.setattr(netfix, "_https_ready", lambda host: False)
    assert netfix.wait_released(None, timeout=0.05) is False


def test_filter_block_page_is_reported_as_a_network_rule(monkeypatch):
    monkeypatch.setattr(netfix, "_resolve", lambda host: ["208.91.112.55"])
    result = netfix._check_site("claude.ai", [], False)
    assert result["cause"] == "network_block" and "FortiGuard" in result["why"]


def test_engine_portal_login_opens_the_login_then_the_course(monkeypatch, tmp_path):
    import asyncio

    from tony.config import load_settings
    from tony.engine import Engine

    monkeypatch.setenv("TONY_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("TONY_OUTPUT_DIR", str(tmp_path / "out"))
    monkeypatch.setenv("TONY_AUTO_UPDATE", "0")
    opened = []

    class FakeBrowser:
        is_open = False

        async def navigate(self, url):
            opened.append(url)
            return {"url": url}

        def __getattr__(self, name):  # demais ações do navegador (voltar, fechar...): não usadas aqui
            async def nothing(*args, **kwargs):
                return {}
            return nothing

    monkeypatch.setattr(netfix, "login_page_info", lambda url: {"title": "ESCOLA–ALUNOS e PROFESSORES"})
    monkeypatch.setattr(netfix, "wait_released", lambda site: True)

    async def scenario():
        engine = Engine(load_settings())
        engine.browser = FakeBrowser()
        monkeypatch.setattr(netfix, "find_portal", lambda site: MERAKI)
        with_portal = await engine.run("faz login no wifi para abrir meucurso.com.br")
        monkeypatch.setattr(netfix, "find_portal", lambda site: None)
        without_portal = await engine.run("faz login no wifi")
        return with_portal, without_portal

    with_portal, without_portal = asyncio.run(scenario())
    assert with_portal["ok"] and opened == [MERAKI, "https://meucurso.com.br/"]
    assert without_portal["ok"] and without_portal["steps"][0]["result"]["portal"] is False
