"""Frases e operações de arquivos/rede/web extra."""

import zipfile
from pathlib import Path

import pytest

from tony import files
from tony.errors import TonyError
from tony.parser import parse

CASES = [
    ("procura o arquivo relatorio no pc todo", "find_files", {"name": "relatorio", "whole_pc": True}),
    ("procura a pasta Projetos", "find_files", {"folders": True}),
    ("procura arquivos *.pdf na pasta downloads", "find_files", {"name": "*.pdf", "root": "downloads"}),
    ("procura o arquivo relatorio na pasta atual", "find_files", {"root": "."}),
    ('procura o texto "senha do wifi" na pasta documentos', "grep_files", {"text": "senha do wifi"}),
    ("copia notas.txt para a pasta documentos", "copy_file", {"src": "notas.txt", "dst": "documentos"}),
    ('move "a b.txt" para "~/Documentos"', "move_file", {"src": "a b.txt"}),
    ("renomeia foto.jpg para praia.jpg", "rename_file", {"dst": "praia.jpg"}),
    ("apaga o arquivo velho.txt", "trash", {"path": "velho.txt"}),
    ("manda velho.txt pra lixeira", "trash", {"path": "velho.txt"}),
    ("compacta a pasta Projetos", "compress", {"src": "Projetos"}),
    ("descompacta fotos.zip na pasta downloads", "extract_archive", {"dst": "downloads"}),
    ("quanto espaço tem no disco", "disk_usage", {}),
    ("mostra os maiores arquivos da pasta downloads", "largest_files", {"root": "downloads"}),
    ("arquivos modificados nos últimos 3 dias", "recent_files", {"hours": 72.0}),
    ("qual o tamanho da pasta Downloads", "file_info", {"path": "Downloads"}),
    ("testa a velocidade da internet", "net_speed", {}),
    ("qual é o meu ip", "net_status", {}),
    ("a internet está funcionando?", "net_status", {}),
    ("pinga google.com", "ping", {"host": "google.com"}),
    ("o site g1.globo.com está no ar?", "site_check", {}),
    ("lista as redes wifi", "wifi_list", {}),
    ('conecta no wifi "Casa 5G" com a senha "abc123"', "wifi_connect", {"ssid": "Casa 5G", "password": "abc123"}),
    ("quais dispositivos estão na rede", "net_devices", {}),
    ("mostra as portas abertas", "open_ports", {}),
    ("baixa https://exemplo.com/a.pdf", "download", {"target": "https://exemplo.com/a.pdf"}),
    ("baixa o arquivo clicando em Download PDF", "download", {"target": "Download PDF"}),
    ("salva a página em pdf", "save_page", {"format": "pdf"}),
    ("salva a página completa", "save_page", {"format": "mhtml"}),
    ("seleciona Brasil no campo País", "select_option", {"option": "Brasil", "field": "País"}),
    ("envia o arquivo ~/foto.jpg", "upload", {"path": "~/foto.jpg"}),
    ("passa o mouse em Produtos", "hover", {"text": "Produtos"}),
    ("vai para a aba 2", "switch_tab", {"n": 2}),
    ("muda para a última aba", "switch_tab", {"n": -1}),
    # não podem ser capturadas pelos handlers novos:
    ("move o mouse para 10, 20", "mouse_move", {}),
    ("manda um oi no whatsapp", "unknown", {}),
    ("procura playwright no github", "search", {"site": "github"}),
    ('extrai ".preco"', "extract", {"selector": ".preco"}),
]


@pytest.mark.parametrize(("phrase", "kind", "params"), CASES)
def test_new_phrases(phrase, kind, params):
    action = parse(phrase)[0]
    assert action.kind == kind
    for key, value in params.items():
        assert action.params[key] == value


def test_steps_split_on_new_verbs():
    kinds = [a.kind for a in parse("copia a.txt para b.txt e depois apaga a.txt e baixa https://x.com/f.zip")]
    assert kinds == ["copy_file", "trash", "download"]


def test_copy_move_rename_never_overwrite(tmp_path):
    (tmp_path / "a.txt").write_text("A")
    (tmp_path / "b.txt").write_text("B")
    for op in (files.copy, files.move, files.rename):
        with pytest.raises(TonyError):
            op("a.txt", "b.txt", str(tmp_path))
    assert (tmp_path / "b.txt").read_text() == "B"
    files.copy("a.txt", "c.txt", str(tmp_path))
    files.rename("c.txt", "d.txt", str(tmp_path))
    assert (tmp_path / "d.txt").read_text() == "A"


def test_trash_refuses_home_and_root(tmp_path):
    with pytest.raises(TonyError):
        files.trash(str(Path.home()), None)
    with pytest.raises(TonyError):
        files.trash("/", None)


def test_find_and_grep(tmp_path):
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "Relatório Final.txt").write_text("linha 1\na senha é xyz\n")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "relatorio.js").write_text("senha")
    found = files.find_files("relatorio", [tmp_path])
    assert found["count"] == 1 and "Relatório Final.txt" in found["results"][0]
    hits = files.grep("SENHA", [tmp_path])
    assert hits["count"] == 1 and hits["matches"][0]["line"] == 2


def test_zip_roundtrip_and_zip_slip(tmp_path):
    (tmp_path / "p").mkdir()
    (tmp_path / "p" / "x.txt").write_text("x")
    z = files.compress("p", None, str(tmp_path))["zip"]
    files.extract(z, "out", str(tmp_path))
    assert (tmp_path / "out" / "p" / "x.txt").read_text() == "x"
    evil = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil, "w") as zf:
        zf.writestr("../../fora.txt", "mal")
    with pytest.raises(TonyError):
        files.extract(str(evil), "dest", str(tmp_path))
    assert not (tmp_path.parent / "fora.txt").exists()


@pytest.mark.parametrize(("phrase", "kind"), [
    ("dá um boost na internet", "net_boost"), ("ativa o boost de rede", "net_boost"),
    ("reverte a aceleração dos downloads", "downloads_revert"), ("turbina o wifi", "net_boost"), ("otimiza a rede", "net_boost"),
    ("melhora o sinal do wifi", "net_boost"), ("reverte o boost da rede", "net_revert"),
    ("desfaz a otimização da rede", "net_revert"), ("volta a internet ao normal", "net_revert"),
    ("diagnostica a rede", "net_diagnose"), ("como está o sinal do wifi?", "net_diagnose"),
    ("testa a velocidade da internet", "net_speed"),
    ("acelera os downloads", "net_mirrors"), ("acelera as instalações", "net_mirrors"),
    ("usa os espelhos mais rápidos", "net_mirrors"),
    ("o que o tony ativou?", "list_activated"), ("mostra o que foi ativado", "list_activated"),
    ("reverte tudo", "revert_all"), ("desfaz tudo que o tony ativou", "revert_all"),
])
def test_boost_phrases(phrase, kind):
    assert parse(phrase)[0].kind == kind


def test_admin_helper_rejects_unknown_actions_and_bad_packages(monkeypatch, capsys):
    from tony import admin_helper
    monkeypatch.setattr(admin_helper.os, "geteuid", lambda: 0)
    assert admin_helper.main(["rm", "-rf", "/"]) == 2
    with pytest.raises(SystemExit):
        admin_helper.main(["pkg-install", "ok-pkg", "; rm -rf /"])
    assert "não permitida" in capsys.readouterr().out


def test_admin_helper_refuses_without_root(monkeypatch, capsys):
    from tony import admin_helper
    monkeypatch.setattr(admin_helper.os, "geteuid", lambda: 1000)
    assert admin_helper.main(["status"]) == 1


def test_admin_run_stops_when_user_says_no(monkeypatch):
    from tony import admin
    monkeypatch.setattr(admin, "_require_linux", lambda: None)
    monkeypatch.setattr(admin, "confirm", lambda q: False)
    called = []
    monkeypatch.setattr(admin.subprocess, "run", lambda *a, **k: called.append(a))
    with pytest.raises(TonyError):
        admin.run("net-boost", question="?")
    assert not called


def test_url_variants():
    from tony.browser import _url_variants
    assert _url_variants("https://exemplo.com/a") == ["https://exemplo.com/a", "https://www.exemplo.com/a",
                                                      "http://exemplo.com/a"]
    assert _url_variants("https://www.x.com") == ["https://www.x.com", "https://x.com", "http://www.x.com"]
    assert _url_variants("http://localhost:8799/") == ["http://localhost:8799/"]


@pytest.mark.parametrize(("phrase", "medium"), [
    ("ativa o boost de rede no wifi", "wifi"), ("ativa o boost de rede no cabo", "cabo"),
    ("dá um boost na internet a cabo", "cabo"), ("turbina o wi-fi", "wifi"), ("ativa o boost de rede", None),
    ("boost na rede cabo e wifi", "ambos"),
])
def test_boost_medium(phrase, medium):
    action = parse(phrase)[0]
    assert action.kind == "net_boost" and action.params.get("medium") == medium


def test_helper_rejects_bad_medium(monkeypatch):
    from tony import admin_helper
    monkeypatch.setattr(admin_helper.os, "geteuid", lambda: 0)
    with pytest.raises(SystemExit):
        admin_helper.main(["net-boost", "rm -rf"])


@pytest.mark.parametrize("phrase", ["reverter boost de rede", "reverte o boost da rede", "desfaz o boost de rede"])
def test_revert_boost_short_command(phrase):
    assert parse(phrase)[0].kind == "net_revert"


@pytest.mark.parametrize("phrase", [
    'abre https://web.whatsapp.com/send?phone=55&text=ativa%20o%20boost%20de%20rede%20no%20wifi',
    'digita "ativa o boost de rede no wifi"',
    'digita "reverte tudo" e aperta enter',
    'escreve "qual é o meu ip"',
    'busca como dar boost na rede wifi',
])
def test_words_inside_text_never_trigger_network_actions(phrase):
    kinds = {a.kind for a in parse(phrase)}
    assert not kinds & {"net_boost", "net_revert", "revert_all", "net_status", "downloads_revert", "net_mirrors"}


def test_open_link_with_query_opens_link():
    url = "https://web.whatsapp.com/send?phone=5519&text=boost%20rede"
    action = parse(f"abre {url}")[0]
    assert action.kind == "navigate" and action.params["url"] == url


@pytest.mark.parametrize("phrase", ["testa a velocidade da internet no site", "mede a velocidade no fast.com",
                                    "testa a velocidade pelo site"])
def test_site_speed_phrases(phrase):
    assert parse(phrase)[0].kind == "site_speed"


def test_speed_summary():
    from tony.engine import _speed_summary
    before = {"download_mbps": 100.0, "upload_mbps": 50.0, "latency_ms": "10", "latency_under_load_ms": "200"}
    after = {"download_mbps": 150.0, "upload_mbps": 50.0, "latency_ms": "8", "latency_under_load_ms": "90"}
    text = _speed_summary(before, after)
    assert "100.0 → 150.0 Mbps (+50%)" in text and "200 → 90" in text
