"""Testes do parser de frases: cada linha é (frase, [(tipo, params esperados), ...])."""

import pytest

from tony.parser import parse
from tony.textutil import fold, split_steps, strip_fillers

CASES = [
    # --- navegação / abrir
    ("abre o youtube", [("navigate", {"url": "https://www.youtube.com"})]),
    ("Abra o site do Mercado Livre", [("navigate", {"url": "https://www.mercadolivre.com.br"})]),
    ("vai para g1.globo.com", [("navigate", {"url": "https://g1.globo.com"})]),
    ("acessa https://exemplo.com/Pagina?x=1", [("navigate", {"url": "https://exemplo.com/Pagina?x=1"})]),
    ("abre o vscode", [("open_app", {"name": "vscode"})]),
    ("abre o aplicativo do Spotify", [("open_app", {"name": "Spotify"})]),
    ("abre o terminal", [("open_terminal", {})]),
    ("abre o arquivo ~/Documentos/Relatório.pdf", [("open_path", {"path": "~/Documentos/Relatório.pdf"})]),
    ("abre relatorio.pdf", [("open_path", {"path": "relatorio.pdf"})]),
    # --- busca
    ("busca notebook gamer no mercado livre", [("search", {"query": "notebook gamer", "site": "mercadolivre"})]),
    ("pesquisa por Python asyncio", [("search", {"query": "Python asyncio", "site": "google"})]),
    ("procura no github por playwright", [("search", {"query": "playwright", "site": "github"})]),
    ('busca "C++ & Rust" no google', [("search", {"query": "C++ & Rust", "site": "google"})]),
    ("pesquisa python no youtube", [("search", {"query": "python", "site": "youtube"})]),
    # --- youtube
    ("toca lofi no youtube", [("youtube_play", {"query": "lofi"})]),
    ("coloca uma música do Coldplay", [("youtube_play", {"query": "Coldplay"})]),
    ('toca "Lofi Girl"', [("youtube_play", {"query": "Lofi Girl"})]),
    ("abre um vídeo de receita de bolo no youtube", [("youtube_play", {"query": "receita de bolo"})]),
    # --- vários passos
    ("abre o youtube e toca lofi", [("navigate", {}), ("youtube_play", {"query": "lofi"})]),
    ('digita "olá mundo" e aperta enter',
     [("type_text", {"text": "olá mundo"}), ("press_keys", {"keys": ["enter"]})]),
    ("busca camisa e calça no google", [("search", {"query": "camisa e calça", "site": "google"})]),
    ("busca tênis no mercado livre, depois clica no primeiro resultado",
     [("search", {"site": "mercadolivre"}), ("click_nth", {"n": 1})]),
    ('escreve "a e b; c" no campo busca', [("type_text", {"text": "a e b; c", "field": "busca"})]),
    # --- clique
    ("clica no primeiro resultado", [("click_nth", {"n": 1, "what": "resultado"})]),
    ("clique no botão Comprar agora", [("click_text", {"text": "Comprar agora", "role": "button"})]),
    ('clica em "#submit"', [("click_selector", {"selector": "#submit"})]),
    ("clica em Entrar", [("click_text", {"text": "Entrar", "role": None})]),
    ("clica na posição 300, 400", [("mouse_click", {"x": 300, "y": 400})]),
    ("clica em 1064 659", [("mouse_click", {"x": 1064, "y": 659})]),
    ("clica em 1064x659", [("mouse_click", {"x": 1064, "y": 659})]),
    # --- teclado
    ("aperta ctrl+shift+t", [("press_keys", {"keys": ["ctrl", "shift", "t"]})]),
    ("pressiona alt tab", [("press_keys", {"keys": ["alt", "tab"]})]),
    ("dá enter", [("press_keys", {"keys": ["enter"]})]),
    ("aperta o botão salvar", [("click_text", {"text": "salvar", "role": "button"})]),
    # --- digitação
    ("digita Olá Mundo no campo pesquisa", [("type_text", {"text": "Olá Mundo", "field": "pesquisa"})]),
    ('digita "senha123" no desktop', [("type_text", {"text": "senha123", "desktop": True})]),
    ("preenche o campo email com joao@x.com", [("type_text", {"text": "joao@x.com", "field": "email"})]),
    # --- rolar / esperar / print
    ("rola pra baixo", [("scroll", {"direction": "down"})]),
    ("sobe a página", [("scroll", {"direction": "up"})]),
    ("rola até o fim", [("scroll", {"direction": "bottom"})]),
    ("espera 5 segundos", [("wait", {"seconds": 5.0})]),
    ("aguarde 2 min", [("wait", {"seconds": 120.0})]),
    ("tira um print", [("screenshot", {"desktop": False})]),
    ("tira um print da tela inteira", [("screenshot", {"desktop": True})]),
    # --- leitura
    ("lê a tela", [("read_page", {})]),
    ("mostra os links", [("read_links", {})]),
    ("quais são os botões", [("read_buttons", {})]),
    ("lê as tabelas", [("read_tables", {})]),
    ("faz ocr", [("ocr", {})]),
    ('extrai ".price"', [("extract", {"selector": ".price"})]),
    ("onde estou", [("page_info", {})]),
    # --- arquivos
    ('cria o arquivo "notas.txt" com "Comprar pão"', [("write_file", {"path": "notas.txt", "content": "Comprar pão"})]),
    ("salva o arquivo lista.txt com ovos e leite", [("write_file", {"path": "lista.txt", "content": "ovos e leite"})]),
    ("lê o arquivo config.json", [("read_file", {"path": "config.json"})]),
    ("lista os arquivos da pasta ~/Downloads", [("list_files", {"path": "~/Downloads"})]),
    ("cria a pasta Projetos", [("make_dir", {"path": "Projetos"})]),
    # --- sistema
    ('executa "ls -la"', [("run_command", {"command": "ls -la"})]),
    ("roda o comando python --version", [("run_command", {"command": "python --version"})]),
    ("foca a janela Terminal", [("focus_window", {"title": "Terminal"})]),
    ("move o mouse para 10, 20", [("mouse_move", {"x": 10, "y": 20})]),
    # --- navegador
    ("volta", [("back", {})]),
    ("recarrega a página", [("reload", {})]),
    ("fecha o navegador", [("close_browser", {})]),
    ("atualiza o tony", [("update", {})]),
    # --- educação / prefixos
    ("/tony por favor abre o youtube pra mim", [("navigate", {"url": "https://www.youtube.com"})]),
    ("você pode pesquisar receitas veganas?", [("search", {"query": "receitas veganas"})]),
    ("ajuda", [("help", {})]),
    # --- não entendido NÃO vira ação perigosa
    ("qual a direita", [("unknown", {})]),
    ("blablabla", [("unknown", {})]),
]


@pytest.mark.parametrize("phrase,expected", CASES, ids=[c[0] for c in CASES])
def test_parse(phrase, expected):
    actions = parse(phrase)
    got = [(a.kind, a.params) for a in actions]
    assert [a.kind for a in actions] == [e[0] for e in expected], got
    for action, (_, params) in zip(actions, expected):
        for key, value in params.items():
            assert action.params.get(key) == value, (key, got)


def test_fold_keeps_length():
    text = "Ação Ótima ÇÃO ü"
    assert len(fold(text)) == len(text)
    assert fold(text) == "acao otima cao u"


def test_split_ignores_separators_inside_quotes():
    assert split_steps('digita "a e depois b" e aperta enter') == ['digita "a e depois b"', "aperta enter"]


def test_strip_fillers_keeps_case():
    assert strip_fillers("Por favor, abre o YouTube pra mim!") == "abre o YouTube"


def test_empty_phrase_returns_nothing():
    assert parse("   ") == []


def test_write_file_keeps_exact_punctuation_inside_quotes():
    action = parse('cria o arquivo "a.txt" com "Olá, Tony!"')[0]
    assert action.params == {"path": "a.txt", "content": "Olá, Tony!"}


@pytest.mark.parametrize("phrase", ["aperta enter no desktop", "pressiona ctrl+c na janela ativa", "aperta alt tab globalmente"])
def test_desktop_keys_are_recognized(phrase):
    action = parse(phrase)[0]
    assert action.kind == "press_keys" and action.params["desktop"] is True and action.params["keys"]
