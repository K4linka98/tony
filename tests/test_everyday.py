"""Treino: frases que falhavam no log (erros de digitação, verbos sozinhos) e pedidos do dia a dia."""

import pytest

from tony import everyday
from tony.errors import TonyError
from tony.parser import parse
from tony.sites import fuzzy_site

CASES = [
    ("abre o yutube", "navigate", {"url": "https://www.youtube.com"}),
    ("abre o gogle", "navigate", {"url": "https://www.google.com"}),
    ("abre o instagran", "navigate", {"url": "https://www.instagram.com"}),
    ("busca lofi no yutube", "search", {"query": "lofi", "site": "youtube"}),
    ("busca ofertas na shoppe", "search", {"site": "shopee"}),
    ("busca hotel na amazonia", "search", {"query": "hotel na amazonia", "site": "google"}),
    ("abre o vscode", "open_app", {"name": "vscode"}),
    ("aperta enter no desktop", "press_keys", {"keys": ["enter"], "desktop": True}),
    ("que horas são", "clock", {}),
    ("que dia é hoje", "clock", {}),
    ("aumenta o volume", "volume_set", {"delta": everyday.VOLUME_STEP}),
    ("abaixa o som", "volume_set", {"delta": -everyday.VOLUME_STEP}),
    ("coloca o volume em 30", "volume_set", {"level": 30}),
    ("volume 50%", "volume_set", {"level": 50}),
    ("muta o som", "volume_set", {"mute": True}),
    ("tira do mudo", "volume_set", {"mute": False}),
    ("qual o volume", "volume_get", {}),
    ("fecha o firefox", "close_app", {"name": "firefox"}),
    ("encerra o spotify", "close_app", {"name": "spotify"}),
    ("fecha o navegador", "close_browser", {}),
    ("fecha a aba", "close_tab", {}),
    ("coloca lofi", "youtube_play", {"query": "lofi"}),
]


@pytest.mark.parametrize("phrase,kind,params", CASES)
def test_parse(phrase, kind, params):
    action = parse(phrase)[0]
    assert action.kind == kind
    for key, value in params.items():
        assert action.params[key] == value


def test_new_verbs_split_steps():
    kinds = [a.kind for a in parse("abre o youtube e aumenta o volume")]
    assert kinds == ["navigate", "volume_set"]


@pytest.mark.parametrize("name,site", [("yutube", "youtube"), ("netflx", "netflix"), ("amazonia", None),
                                       ("kate", None), ("vscode", None), ("g1.globo.com", None)])
def test_fuzzy_site(name, site):
    found = fuzzy_site(name)
    assert (found.key if found else None) == site


def test_fecha_tudo_is_not_understood():
    assert parse("fecha tudo")[0].kind == "unknown"


@pytest.mark.parametrize("name", ["plasmashell", "claude", "python3", "kwin_wayland"])
def test_close_app_refuses_protected(name):
    with pytest.raises(TonyError):
        everyday.close_app(name)


def test_clock_text():
    result = everyday.clock()
    assert ":" in result["time"] and " de " in result["text"]
