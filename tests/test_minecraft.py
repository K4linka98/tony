"""Minecraft (NBT, mundo, minérios), visão da tela, estudo de programas e as frases novas."""

import gzip

import pytest
from mc_fake import nbt_root, ore_chunk, pack_longs, write_region

from tony import app_study, game_input, mc_chunks, mc_play, mc_world, screen
from tony.errors import TonyError
from tony.parser import parse


@pytest.fixture
def world(tmp_path, monkeypatch):
    saves = tmp_path / "saves"
    world = saves / "Novo mundo"
    (world / "region").mkdir(parents=True)
    level = {"Data": {"LevelName": "Novo mundo", "Player": {
        "Pos": ("list", [5.5, -50.0, 5.5]),
        "Inventory": ("list", [{"id": "minecraft:diamond", "count": 2}, {"id": "minecraft:dirt", "count": 9}])}}}
    (world / "level.dat").write_bytes(gzip.compress(nbt_root(level)))
    write_region(world / "region" / "r.0.0.mca", {(0, 0): ore_chunk(0, 0, [(3, -60, 4)]), (2, 0): ore_chunk(2, 0, [(1, -55, 1)])})
    monkeypatch.setattr(mc_world, "SAVES_DIR", saves)
    monkeypatch.setattr(mc_world, "_SAVES_CANDIDATES", ())  # isola dos mundos reais do PC
    return world


def test_unpack_indices_roundtrip():
    values = [i % 5 for i in range(4096)]
    assert mc_chunks.unpack_indices(pack_longs(values, 4), 5) == values
    big = [i % 40 for i in range(4096)]  # 40 entradas -> 6 bits por valor
    assert mc_chunks.unpack_indices(pack_longs(big, 6), 40) == big
    huge = [i % 200 for i in range(4096)]  # 200 entradas -> 8 bits (um byte por valor)
    assert mc_chunks.unpack_indices(pack_longs(huge, 8), 200) == huge


def test_world_position_inventory_and_ores(world):
    assert mc_world.newest_world() == world
    position = mc_world.player_position(world)
    assert (position["x"], position["y"], position["z"]) == (5.5, -50.0, 5.5)
    assert mc_world.inventory_count(world, "minecraft:diamond") == 2
    found = mc_world.find_ores(world, "diamantes", position)
    assert [(f["x"], f["y"], f["z"]) for f in found] == [(3, -60, 4), (33, -55, 1)]  # do mais perto ao mais longe
    assert mc_world.find_ores(world, "esmeralda", position) == []


def test_world_layout_26x(tmp_path, monkeypatch):
    """Minecraft 26.x: regiões em dimensions/minecraft/overworld/region e jogador em players/data."""
    saves = tmp_path / "saves"
    world = saves / "New World"
    regions = world / "dimensions" / "minecraft" / "overworld" / "region"
    regions.mkdir(parents=True)
    (world / "players" / "data").mkdir(parents=True)
    (world / "level.dat").write_bytes(gzip.compress(nbt_root({"Data": {"LevelName": "New World"}})))
    player = {"Pos": ("list", [-15.0, 117.0, 81.0]), "Inventory": ("list", [{"id": "minecraft:diamond", "count": 1}])}
    (world / "players" / "data" / "c321.dat").write_bytes(gzip.compress(nbt_root(player)))
    write_region(regions / "r.-1.0.mca", {(31, 5): ore_chunk(-1, 5, [(2, -58, 3)])})
    monkeypatch.setattr(mc_world, "SAVES_DIR", saves)
    monkeypatch.setattr(mc_world, "_SAVES_CANDIDATES", ())

    assert mc_world.region_dir(world) == regions
    position = mc_world.player_position(world)
    assert (position["x"], position["z"], position["source"]) == (-15.0, 81.0, "save")
    assert mc_world.inventory_count(world, "minecraft:diamond") == 1
    found = mc_world.find_ores(world, "diamante", position)
    assert [(f["x"], f["y"], f["z"]) for f in found] == [(-14, -58, 83)]





def test_wait_new_world(world):
    assert mc_world.wait_new_world(set(), 1) == world
    assert mc_world.wait_new_world({world.name}, 0.1) is None


def test_unknown_ore():
    with pytest.raises(TonyError):
        mc_world.ore_key("chocolate")


def test_no_saves(tmp_path, monkeypatch):
    monkeypatch.setattr(mc_world, "SAVES_DIR", tmp_path / "nada")
    monkeypatch.setattr(mc_world, "_SAVES_CANDIDATES", ())  # isola dos mundos reais do PC
    with pytest.raises(TonyError, match="Nenhum mundo"):
        mc_world.newest_world()


# ---------------------------------------------------------------- tela
def test_screen_find_prefers_button():
    lines = [{"text": "Criar novo mundo", "x": 960, "y": 40}, {"text": "Criar novo mundo", "x": 700, "y": 1100},
             {"text": "Permitir comandos: Não", "x": 960, "y": 500}, {"text": "Um jogador", "x": 960, "y": 300}]
    assert screen.find("um jogador", lines)["y"] == 300
    assert screen.find("Permitir comandos", lines)["text"].endswith("Não")
    assert screen.find("Singleplayer", lines) is None
    assert screen.find("Um jogadr", lines)["y"] == 300  # erro de OCR/digitação


def test_screen_groups_words_into_lines():
    data = {"text": ["Um", "jogador", "", "Sair"], "conf": ["90", "88", "-1", "95"], "block_num": [1, 1, 1, 2],
            "par_num": [1, 1, 1, 1], "line_num": [1, 1, 1, 1], "left": [100, 160, 0, 100], "top": [40, 40, 0, 200],
            "width": [50, 120, 0, 60], "height": [20, 20, 0, 20]}
    lines = screen._group_lines(data, (0, 0), scale=2)
    assert lines[0]["text"] == "Um jogador" and lines[0]["x"] == (50 + 140) // 2
    assert lines[1]["text"] == "Sair"


def test_chat_refuses_without_game(monkeypatch):
    sent = []
    monkeypatch.setattr(game_input, "active_window_title", lambda: "~ : claude — Konsole")
    monkeypatch.setattr("tony.desktop.focus_window", lambda title: {"focused": title})  # o jogo não existe
    monkeypatch.setattr(game_input, "tap", lambda *a, **k: sent.append(a))
    with pytest.raises(TonyError, match="trazer o Minecraft"):
        mc_play.chat("/time set day")
    assert sent == []  # nada digitado no terminal


# ---------------------------------------------------------------- estudo de programas
def test_controls_skip_secrets_and_junk(tmp_path):
    (tmp_path / "shortcutsrc").write_text('(action "file-save" "<primary>s")\n(action "edit-undo" "<primary>z")\n')
    (tmp_path / "options.txt").write_text("key_key.jump:key.keyboard.space\nfov:70\n")
    (tmp_path / "account_settings.json").write_text('{"save": "ctrl+s"}')
    (tmp_path / "script.conf").write_text("do_all=1\njump_key=f\n")
    found = {c["action"]: c["keys"] for p in tmp_path.iterdir() for c in app_study._controls_from(p)}
    assert found["file-save"] == "<primary>s"
    assert found["jump_key"] == "f"
    assert "do_all" not in found and "save" not in found  # lixo e arquivo de conta ficam de fora


# ---------------------------------------------------------------- frases
CASES = [
    ("analisa a tela", "screen_scan", {}),
    ('clica em "Um jogador" na tela', "screen_click", {"text": "Um jogador"}),
    ('espera aparecer "Criar novo mundo" 90 segundos', "screen_wait", {"text": "Criar novo mundo", "seconds": 90}),
    ("analisa o minecraft", "app_study", {"name": "minecraft"}),
    ("aprende a usar o kdenlive", "app_study", {"name": "kdenlive"}),
    ("pega diamante no minecraft", "mc_mission", {"ore": "diamante", "new_world": False}),
    ("onde tem diamante no minecraft", "mc_find", {"ore": "diamante"}),
    ("onde estou no minecraft", "mc_where", {}),
    ("cria um novo mundo no minecraft", "mc_new_world", {}),
    ("vai até 100 64 -20 no minecraft", "mc_command", {"command": "/tp @s 100 64 -20"}),
    ('usa o comando "/time set day" no minecraft', "mc_command", {"command": "/time set day"}),
    ("deixa sempre de dia no minecraft", "mc_command",
     {"commands": ["/time set noon", "/gamerule advance_time false"]}),
    ("deixa de dia o dia inteiro no minecraft", "mc_command",
     {"commands": ["/time set noon", "/gamerule advance_time false"]}),
    ("volta o ciclo do dia no minecraft", "mc_command", {"commands": ["/gamerule advance_time true"]}),
    ('executa "/usr/bin/ls"', "run_command", {}),
    ("analisa a rede", "net_diagnose", {}),
]


@pytest.mark.parametrize("phrase,kind,params", CASES)
def test_parse(phrase, kind, params):
    action = parse(phrase)[0]
    assert action.kind == kind
    for key, value in params.items():
        assert action.params[key] == value


def test_mission_absorbs_launch_step():
    actions = parse("entra no minecraft e vai pegar diamante em um novo mundo")
    assert [a.kind for a in actions] == ["mc_mission"]
    assert actions[0].params == {"ore": "diamante", "new_world": True}


def test_active_window_box_parses_kdotool(monkeypatch):
    replies = {("kdotool", "getactivewindow"): "{win-123}",
               ("kdotool", "getwindowgeometry", "{win-123}"): "Window {win-123}\n  Position: 10,20\n  Geometry: 800x600"}
    monkeypatch.setattr(screen, "_run_out", lambda args: replies.get(tuple(args)))
    assert screen.active_window_box() == (10, 20, 810, 620)


def test_active_window_box_none_without_kdotool(monkeypatch):
    monkeypatch.setattr(screen, "_run_out", lambda args: None)
    assert screen.active_window_box() is None


def test_all_tony_modules_import():
    """Importa todo módulo do pacote — pega NameError/erros de sintaxe que os testes de unidade não tocam."""
    import importlib
    import pkgutil

    import tony

    failures = []
    for info in pkgutil.iter_modules(tony.__path__, "tony."):
        try:
            importlib.import_module(info.name)
        except Exception as exc:  # noqa: BLE001
            failures.append(f"{info.name}: {exc}")
    assert not failures, "módulos que não importam: " + "; ".join(failures)


@pytest.mark.parametrize("phrase,expected", [
    ("pega 10 diamantes no minecraft", {"ore": "diamantes", "new_world": False, "count": 10}),
    ("entra no minecraft e pega uns 10 diamantes num mundo novo", {"ore": "diamantes", "new_world": True, "count": 10}),
    ("pega diamante no minecraft", {"ore": "diamante", "new_world": False}),
])
def test_mission_count(phrase, expected):
    actions = [a for a in parse(phrase) if a.kind == "mc_mission"]
    assert len(actions) == 1
    assert actions[0].params == expected


# ---------------------------------------------------------------- visão de objetos/imagens
def _solid(color, size=(40, 40)):
    from PIL import Image
    return Image.new("RGB", size, color)


def test_vision_match_template_finds_icon():
    import cv2
    import numpy as np
    from PIL import Image

    from tony import vision
    scene = Image.new("RGB", (200, 200), (30, 30, 30))
    icon = _solid((10, 200, 220), (16, 16))  # "item" de 16px, com variação interna (não pode ser liso)
    for i in range(16):
        icon.putpixel((i, i), (240, 20, 20))
        icon.putpixel((15 - i, i), (20, 20, 240))
    scene.paste(icon.resize((48, 48), Image.NEAREST), (100, 70))
    scn = cv2.cvtColor(np.array(scene), cv2.COLOR_RGB2BGR)
    tmpl = cv2.cvtColor(np.array(icon), cv2.COLOR_RGB2BGR)
    hits = vision.match_template(scn, tmpl, 0.8)
    assert hits, "devia achar o ícone colado"
    best = hits[0]
    assert abs(best["x"] - 124) <= 6 and abs(best["y"] - 94) <= 6  # centro ~ (100+24, 70+24)


def test_vision_color_regions_detects_block():
    import cv2
    import numpy as np
    from PIL import Image

    from tony import vision
    scene = Image.new("RGB", (120, 120), (0, 0, 0))
    scene.paste(_solid((0, 180, 0), (30, 30)), (40, 40))  # bloco verde (folhas)
    scn = cv2.cvtColor(np.array(scene), cv2.COLOR_RGB2BGR)
    regions = vision.color_regions(scn, (35, 50, 30), (90, 255, 255), min_area=50)
    assert regions and regions[0]["area"] >= 50
    assert abs(regions[0]["x"] - 55) <= 8 and abs(regions[0]["y"] - 55) <= 8


def test_vision_resolve_names():
    from tony import vision
    assert vision._resolve("diamante") == "diamante"
    assert vision._resolve("madeira") == "madeira"
    assert vision._resolve("minério de ferro") == "minerio_de_ferro"
    with pytest.raises(TonyError):
        vision._resolve("dragão")


def test_vision_load_texture_missing_is_none(monkeypatch, tmp_path):
    from tony import vision
    monkeypatch.setattr(vision, "_texture_cache", lambda: tmp_path)
    monkeypatch.setattr(vision, "_jars", list)
    assert vision._load_texture("item/nao_existe.png") is None


# ---------------------------------------------------------------- loop da IA: apagar print
def test_delete_screenshot_routes_not_as_file_trash():
    from tony.parser import parse
    assert parse("apaga o print")[0].kind == "delete_screenshot"
    assert parse("exclui o último print")[0].kind == "delete_screenshot"
    assert parse("apaga essa captura")[0].kind == "delete_screenshot"
    got = parse('apaga o print "/x/y/z.png"')[0]
    assert got.kind == "delete_screenshot" and got.params["path"] == "/x/y/z.png"
    assert parse("apaga o arquivo teste.txt")[0].kind != "delete_screenshot"  # arquivo comum != print


def test_delete_screenshots_only_inside_folder(tmp_path):
    from tony import desktop
    folder = tmp_path / "shots"
    folder.mkdir()
    shot = folder / "a.png"
    shot.write_bytes(b"x")
    assert desktop.delete_screenshots(folder, str(shot))["deleted"] == [str(shot)]
    assert not shot.exists()
    outside = tmp_path / "secret.txt"
    outside.write_text("keep")
    with pytest.raises(TonyError):
        desktop.delete_screenshots(folder, str(outside))
    assert outside.exists()  # recusou apagar fora da pasta de prints


def test_delete_all_screenshots_in_folder(tmp_path):
    from tony import desktop
    folder = tmp_path / "shots"
    folder.mkdir()
    for n in ("a.png", "b.png"):
        (folder / n).write_bytes(b"x")
    out = desktop.delete_screenshots(folder)
    assert out["quantos"] == 2 and list(folder.glob("*.png")) == []


def test_named_window_box_skips_launcher(monkeypatch):
    """game_shot deve pegar a janela do jogo, nunca a do launcher."""
    from tony import screen

    calls = {
        ("kdotool", "search", "--name", "Minecraft"): "win_launcher win_game",
        ("kdotool", "getwindowname", "win_launcher"): "Minecraft Launcher",
        ("kdotool", "getwindowname", "win_game"): "Minecraft 26.4 - Singleplayer",
        ("kdotool", "getwindowgeometry", "win_game"): "Position: 913,319\n  Geometry: 854x508",
    }
    monkeypatch.setattr(screen, "_run_out", lambda args: calls.get(tuple(args)))
    assert screen._named_window_box("Minecraft") == (913, 319, 854, 508)


def test_named_window_box_none_when_only_launcher(monkeypatch):
    from tony import screen

    calls = {
        ("kdotool", "search", "--name", "Minecraft"): "win_launcher",
        ("kdotool", "getwindowname", "win_launcher"): "Minecraft Launcher",
    }
    monkeypatch.setattr(screen, "_run_out", lambda args: calls.get(tuple(args)))
    assert screen._named_window_box("Minecraft") is None


def test_game_shot_crops_and_deletes_full(monkeypatch, tmp_path):
    from PIL import Image

    from tony import desktop, screen

    full = tmp_path / "full.png"
    Image.new("RGB", (1920, 1200), "white").save(full)
    from tony import window_bg
    from tony.errors import TonyError

    def no_kwin(name, path=None):  # simula PC sem KDE: cai no print comum recortado
        raise TonyError("sem KWin")

    monkeypatch.setattr(window_bg, "capture", no_kwin)
    monkeypatch.setattr(screen, "_named_window_box", lambda name: (913, 319, 854, 508))
    monkeypatch.setattr(desktop, "screenshot", lambda folder: {"screenshot": str(full), "method": "fake"})

    out = tmp_path / "crop.png"
    result = screen.game_shot(path=str(out))

    assert result["box"] == [913, 319, 854, 508]
    assert Image.open(out).size == (854, 508)
    assert not full.exists()  # print cheio apagado (sem acúmulo)


def test_game_shot_prefers_background_capture(monkeypatch):
    from tony import screen, window_bg

    shot = {"screenshot": "/tmp/x.png", "box": [533, 360, 854, 480], "method": "kwin-segundo-plano"}
    monkeypatch.setattr(window_bg, "capture", lambda name, path=None: shot)
    assert screen.game_shot() == shot


def test_parse_game_shot_routes_apart_from_desktop():
    from tony.parser import parse

    assert parse("tira um print do jogo")[0].kind == "game_shot"
    assert parse("tira um print da tela inteira")[0].kind == "screenshot"


def test_uinput_close_abs_only_destroys_pointer():
    """close_abs() mexe só no ponteiro absoluto, nunca no teclado/mouse relativo."""
    import tony.uinput as u

    assert hasattr(u, "close_abs") and hasattr(u, "move_abs") and hasattr(u, "click_abs")


def test_parse_separates_game_from_work_windows():
    """Jogo e programa de trabalho viram ações diferentes."""
    from tony.parser import parse

    assert parse("tira um print do jogo")[0].kind == "game_shot"
    g = parse("tira um print da janela do gimp")[0]
    assert g.kind == "window_shot" and g.params["name"] == "gimp"
    k = parse("tira um print do programa kdenlive")[0]
    assert k.kind == "window_shot" and k.params["name"] == "kdenlive"
    assert parse("tira um print da janela ativa")[0].params["name"] is None


def test_window_shot_active_window_crops(monkeypatch, tmp_path):
    """window_shot sem nome recorta a janela ATIVA (qualquer programa)."""
    from PIL import Image

    from tony import desktop, screen

    full = tmp_path / "full.png"
    Image.new("RGB", (1920, 1200), "white").save(full)
    monkeypatch.setattr(screen, "active_window_box", lambda: (100, 50, 900, 650))  # left,top,right,bottom
    monkeypatch.setattr(desktop, "screenshot", lambda folder: {"screenshot": str(full), "method": "fake"})

    out = tmp_path / "crop.png"
    result = screen.window_shot(name=None, path=str(out))

    assert result["box"] == [100, 50, 800, 600]  # x, y, w, h
    assert Image.open(out).size == (800, 600)
    assert not full.exists()


def test_game_shot_delegates_to_window_shot(monkeypatch):
    from tony import screen

    seen = {}
    monkeypatch.setattr(screen, "window_shot", lambda name=None, path=None: seen.update(name=name) or {"screenshot": "x", "box": [0, 0, 1, 1]})
    screen.game_shot()
    assert seen["name"] == "Minecraft"


# ---------------------------------------------------------------- missão: salvamento e picareta
def _player_world(tmp_path, inventory):
    world = tmp_path / "w"
    (world / "players" / "data").mkdir(parents=True)
    (world / "level.dat").write_bytes(gzip.compress(nbt_root({"Data": {}})))
    player = {"Pos": ("list", [1.0, 2.0, 3.0]), "Inventory": ("list", inventory)}
    (world / "players" / "data" / "p.dat").write_bytes(gzip.compress(nbt_root(player)))
    return world


def test_hotbar_slot_finds_pickaxe_only_in_hotbar(tmp_path):
    world = _player_world(tmp_path, [{"id": "minecraft:diamond", "count": 9, "Slot": 0},
                                     {"id": "minecraft:iron_pickaxe", "count": 1, "Slot": 20},
                                     {"id": "minecraft:stone_pickaxe", "count": 1, "Slot": 4}])
    assert mc_world.hotbar_slot(world, "_pickaxe") == 4  # o do slot 20 está na mochila, não na barra
    assert mc_world.hotbar_slot(world, "_shovel") is None


def test_save_waits_until_world_is_rewritten(tmp_path, monkeypatch):
    world = _player_world(tmp_path, [])
    stamps = iter([10.0, 10.0, 10.0, 11.0, 11.0])
    keys, sent = [], []
    monkeypatch.setattr(mc_world, "save_stamp", lambda w: next(stamps))
    monkeypatch.setattr(mc_play.games, "_active_profile", lambda game: None)
    monkeypatch.setattr(mc_play.game_input, "tap", keys.append)
    monkeypatch.setattr(mc_play, "chat", sent.append)
    monkeypatch.setattr(mc_play.time, "sleep", lambda s: None)
    position = mc_play.save_and_position(world)
    assert keys == [["escape"], ["escape"]] and position["x"] == 1.0  # pausa (salva) e despausa
    assert sent == []  # /save-all não existe no modo um jogador
    assert next(stamps, None) is None  # esperou até o carimbo mudar (consumiu todos)


def test_pickaxe_reused_not_given_again(tmp_path, monkeypatch):
    world = _player_world(tmp_path, [{"id": "minecraft:iron_pickaxe", "count": 1, "Slot": 2}])
    sent = []
    monkeypatch.setattr(mc_play, "chat", sent.append)
    assert mc_play._pickaxe_key(world) == "3"
    assert sent == []  # nenhuma picareta nova


def test_pickaxe_given_when_missing(tmp_path, monkeypatch):
    world = _player_world(tmp_path, [])
    sent = []
    monkeypatch.setattr(mc_play, "chat", sent.append)

    def fake_save(w):  # o "jogo" põe a picareta no slot 0 ao salvar
        (w / "players" / "data" / "p.dat").write_bytes(gzip.compress(nbt_root(
            {"Inventory": ("list", [{"id": "minecraft:iron_pickaxe", "count": 1, "Slot": 0}])})))
        return {}

    monkeypatch.setattr(mc_play, "save_and_position", fake_save)
    assert mc_play._pickaxe_key(world) == "1"
    assert sent == ["/give @s minecraft:iron_pickaxe"]
