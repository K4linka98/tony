"""Jogos (frases, perfis, trava de segurança) e o que o Tony aprende sobre os programas."""

import json

import pytest

from tony import game_input, game_profiles, games, knowledge
from tony.errors import TonyError
from tony.parser import parse

CASES = [
    ("joga minecraft", "game_launch", {"name": "minecraft"}),
    ("anda pra frente 3 segundos", "game_act", {"control": "frente", "seconds": 3.0, "sprint": False}),
    ("corre pra frente 5 segundos", "game_act", {"control": "frente", "sprint": True}),
    ("pula 3 vezes", "game_act", {"control": "pular", "times": 3}),
    ("agacha 2 segundos", "game_act", {"control": "agachar", "seconds": 2.0}),
    ("minera 4 segundos", "game_act", {"control": "atacar", "seconds": 4.0}),
    ("quebra o bloco", "game_act", {"control": "atacar", "seconds": games.DEFAULT_MINE_SECONDS}),
    ("coloca o bloco", "game_act", {"control": "usar"}),
    ("come", "game_act", {"control": "usar", "seconds": games.DEFAULT_EAT_SECONDS}),
    ("olha pra direita", "game_look", {"direction": "direita", "amount": 1.0}),
    ("olha um pouco pra cima", "game_look", {"direction": "cima", "amount": 0.4}),
    ("vira pra trás", "game_look", {"direction": "tras"}),
    ("seleciona o slot 3", "game_act", {"control": "slot3"}),
    ("abre o inventário", "game_act", {"control": "inventario"}),
    ("solta o item", "game_act", {"control": "soltar"}),
    ("pausa o jogo", "game_act", {"control": "menu"}),
    ("pula no terraria", "game_act", {"control": "pular", "game": "terraria"}),
    ("aprende os programas do pc", "learn", {}),
    ("o que você aprendeu", "knowledge_summary", {}),
    # não pode roubar frases de outras áreas
    ("abaixa o volume", "volume_set", {}),
    ("coloca lofi", "youtube_play", {}),
    ("seleciona Brasil no campo País", "select_option", {}),
    ("vai para a aba 2", "switch_tab", {}),
    ("move o mouse para 10, 20", "mouse_move", {}),
]


@pytest.mark.parametrize("phrase,kind,params", CASES)
def test_parse(phrase, kind, params):
    action = parse(phrase)[0]
    assert action.kind == kind
    for key, value in params.items():
        assert action.params[key] == value


def test_game_steps_split():
    kinds = [a.params.get("control") for a in parse("corre pra frente 3 segundos, pula e minera 2 segundos")]
    assert kinds == ["frente", "pular", "atacar"]


def test_minecraft_user_keys(tmp_path):
    options = tmp_path / "options.txt"
    options.write_text("lang:pt_br\nkey_key.forward:key.keyboard.z\nkey_key.sneak:key.keyboard.left.control\n"
                       "key_key.attack:key.mouse.left\nkey_key.hotbar.1:key.keyboard.1\nkey_key.chat:key.keyboard.f13\n")
    keys = game_profiles.read_minecraft_keys(options)
    assert keys == {"frente": "z", "agachar": "ctrl", "atacar": "mouse_left", "slot1": "1"}
    assert game_profiles.read_minecraft_keys(tmp_path / "nao-existe.txt") == {}


@pytest.mark.parametrize("title,key", [("Minecraft* 1.21.4", "minecraft"), ("Terraria: Dig Peon, Dig!", "terraria"),
                                       ("~ : claude — Konsole", None), ("Minecraft wiki - YouTube", None),
                                       ("Minecraft Launcher", None), ("Minecraft 1.21.4 - Singleplayer", "minecraft")])
def test_profile_by_window(title, key):
    profile = game_profiles.profile_by_window(title)
    assert (profile.key if profile else None) == key


@pytest.fixture
def pressed(monkeypatch):
    calls = []
    monkeypatch.setattr(game_input, "hold", lambda inputs, seconds: calls.append(("hold", inputs, seconds)) or {})
    monkeypatch.setattr(game_input, "tap", lambda inputs, times=1: calls.append(("tap", inputs, times)) or {})
    monkeypatch.setattr(game_input, "look", lambda dx, dy: calls.append(("look", dx, dy)) or {})
    return calls


def test_refuses_when_no_game_in_front(monkeypatch, pressed):
    monkeypatch.setattr(game_input, "active_window_title", lambda: "~ : claude — Konsole")
    with pytest.raises(TonyError, match="Nenhum jogo"):
        games.game_act({"control": "atacar", "seconds": 5})
    assert pressed == []  # nada foi apertado no terminal


def test_acts_on_game_in_front(monkeypatch, pressed):
    monkeypatch.setattr(game_input, "active_window_title", lambda: "Minecraft* 1.21.4")
    monkeypatch.setattr(game_profiles, "read_minecraft_keys", lambda path=None: {})
    games.game_act({"control": "frente", "seconds": 2, "sprint": True})
    games.game_act({"control": "pular", "times": 2})
    games.game_look({"direction": "esquerda", "amount": 1.0})
    assert pressed[0] == ("hold", ["ctrl", "w"], 2)
    assert pressed[1] == ("tap", ["space"], 2)
    assert pressed[2] == ("look", -game_profiles.MINECRAFT.look_pixels, 0)


def test_unknown_control_lists_actions(monkeypatch, pressed):
    monkeypatch.setattr(game_input, "active_window_title", lambda: "Terraria: Shut Up and Dig Gaiden!")
    with pytest.raises(TonyError, match="não tem a ação"):
        games.game_act({"control": "correr", "times": 1})


def test_hold_always_releases(monkeypatch):
    events = []

    def fake_events(inputs, down):
        events.append((tuple(inputs), down))
        return True

    def interrupted_sleep(seconds):
        raise KeyboardInterrupt

    monkeypatch.setattr(game_input, "_backend", lambda inputs=None: ("fake", fake_events))
    monkeypatch.setattr(game_input.time, "sleep", interrupted_sleep)
    with pytest.raises(KeyboardInterrupt):
        game_input.hold(["w", "mouse_left"], 3)
    assert events == [(("w", "mouse_left"), True), (("mouse_left", "w"), False)]


def test_wtype_events_press_and_release(monkeypatch):
    # wtype deve montar APERTAR com -M (modificador) e -P (segura a tecla), e SOLTAR com -p e -m na ordem inversa.
    calls = []
    monkeypatch.setattr(game_input, "_run", lambda args: calls.append(args) or True)
    assert game_input._wtype_events(["ctrl", "w"], True) is True
    assert game_input._wtype_events(["ctrl", "w"], False) is True
    assert calls == [["wtype", "-M", "ctrl", "-P", "w"], ["wtype", "-p", "w", "-m", "ctrl"]]


def test_wtype_refuses_mouse(monkeypatch):
    # wtype é só teclado: um botão de mouse devolve False para outro backend (uinput/ydotool) assumir.
    monkeypatch.setattr(game_input, "_run", lambda args: True)
    assert game_input._wtype_events(["mouse_left"], True) is False


def _wayland_blocked(monkeypatch, *, wl_available=True, can_handle=True, which=True):
    # Cenário comum: Linux Wayland, /dev/uinput bloqueado (Kaspersky). Controla o nativo e o PATH.
    monkeypatch.setattr(game_input, "IS_LINUX", True)
    monkeypatch.setattr(game_input, "is_wayland", lambda: True)
    monkeypatch.setattr(game_input.uinput, "available", lambda: True)
    monkeypatch.setattr(game_input.wl_keyboard, "available", lambda: wl_available)
    monkeypatch.setattr(game_input.wl_keyboard, "can_handle", lambda inputs: can_handle)
    monkeypatch.setattr(game_input.shutil, "which", lambda name: ("/usr/bin/" + name) if which else None)
    monkeypatch.setattr(game_input, "_HID_BLOCKED", True)


def test_backend_prefers_native_when_hid_blocked(monkeypatch):
    # Bloqueado: teclas (e, no KDE, botões de mouse) vão pelo teclado/mouse NATIVO do Wayland.
    _wayland_blocked(monkeypatch)
    assert game_input._backend(["w"])[0] == "wl_keyboard"
    assert game_input._backend(["mouse_left"])[0] == "wl_keyboard"


def test_backend_mouse_falls_to_uinput_when_native_cant(monkeypatch):
    # Nativo que não cobre o pedido (ex.: zwp, que não faz mouse): a ação de mouse volta ao uinput.
    _wayland_blocked(monkeypatch, can_handle=False)
    assert game_input._backend(["mouse_left"])[0] == "uinput"


def test_backend_falls_to_wtype_when_native_unavailable(monkeypatch):
    # Sem o nativo (ex.: GNOME ou socket ausente), o wtype externo assume as teclas.
    _wayland_blocked(monkeypatch, wl_available=False)
    assert game_input._backend(["w"])[0] == "wtype"


def test_backend_prefers_uinput_when_not_blocked(monkeypatch):
    # Sem bloqueio, o uinput (melhor para jogos) continua sendo o preferido no Wayland.
    _wayland_blocked(monkeypatch)
    monkeypatch.setattr(game_input, "_HID_BLOCKED", False)
    assert game_input._backend(["w"])[0] == "uinput"


def test_learn_reads_apps_and_games_only(tmp_path, monkeypatch):
    apps = tmp_path / "applications"
    apps.mkdir()
    (apps / "org.kde.kcalc.desktop").write_text(
        "[Desktop Entry]\nType=Application\nName=KCalc\nName[pt_BR]=Calculadora\nExec=kcalc %U\nCategories=Qt;Utility;\n")
    (apps / "hidden.desktop").write_text("[Desktop Entry]\nType=Application\nName=X\nNoDisplay=true\n")
    steam = tmp_path / "Steam" / "steamapps"
    steam.mkdir(parents=True)
    (steam / "appmanifest_105600.acf").write_text('"AppState"\n{\n "appid" "105600"\n "name" "Terraria"\n}')
    (steam / "appmanifest_1493710.acf").write_text('"AppState"\n{\n "appid" "1493710"\n "name" "Proton Experimental"\n}')
    monkeypatch.setenv("TONY_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(knowledge, "DESKTOP_DIRS", (apps,))
    monkeypatch.setattr(knowledge, "STEAM_DIRS", (tmp_path / "Steam",))
    monkeypatch.setattr(knowledge, "_minecraft", lambda: [])
    monkeypatch.setattr(knowledge.sys, "platform", "linux")

    result = knowledge.learn()
    assert result["learned_apps"] == 1 and result["learned_games"] == ["Terraria"]
    assert result["apps_by_category"] == {"Utility": 1}
    saved = json.loads((tmp_path / "home" / "conhecimento.json").read_text(encoding="utf-8"))
    assert saved["apps"][0]["exec"] == "kcalc"
    assert knowledge.find_app("calculadora")["id"] == "org.kde.kcalc"
    assert knowledge.find_game("terraria")["launch"] == ["steam", "steam://rungameid/105600"]
    assert knowledge.find_game("xadrez") is None


# ---------------------------------------------------------------- novos controles + seleção de jogo
@pytest.mark.parametrize("phrase, kind, control", [
    ("jogos", "game_list", None),
    ("lista de jogos", "game_list", None),
    ("controla o minecraft", "game_select", None),
    ("usa o perfil do terraria", "game_select", None),
    ("troca de mao", "game_act", "trocar_mao"),
    ("pega o bloco", "game_act", "pegar_bloco"),
    ("muda a camera", "game_act", "perspectiva"),
    ("tela cheia", "game_act", "tela_cheia"),
    ("jogadores", "game_act", "jogadores"),
    ("abre as conquistas", "game_act", "conquistas"),
    ("solta tudo", "game_act", "soltar_tudo"),
])
def test_parse_new_game_commands(phrase, kind, control):
    action = parse(phrase)[0]
    assert action.kind == kind
    if control:
        assert action.params["control"] == control


def test_minecraft_profile_has_new_controls():
    controls = game_profiles.MINECRAFT.controls
    assert controls["trocar_mao"] == "f"
    assert controls["pegar_bloco"] == "mouse_middle"
    assert controls["perspectiva"] == "f5"
    assert controls["tela_cheia"] == "f11"
    assert controls["jogadores"] == "tab"
    assert controls["conquistas"] == "l"


def test_mouse_middle_in_every_button_map():
    for mapping in (game_input._UINPUT_BUTTONS, game_input._YDOTOOL_BUTTONS,
                    game_input._XDOTOOL_BUTTONS, game_input._PYAUTOGUI_BUTTONS):
        assert "mouse_middle" in mapping


def test_soltar_tudo_and_new_controls_press(monkeypatch, pressed):
    monkeypatch.setattr(game_input, "active_window_title", lambda: "Minecraft* 1.21.4")
    monkeypatch.setattr(game_profiles, "read_minecraft_keys", lambda path=None: {})
    games.game_act({"control": "soltar_tudo"})
    games.game_act({"control": "pegar_bloco"})
    games.game_act({"control": "perspectiva"})
    assert pressed[0] == ("tap", ["ctrl", "q"], 1)
    assert pressed[1] == ("tap", ["mouse_middle"], 1)
    assert pressed[2] == ("tap", ["f5"], 1)


def test_game_select_persists_and_lists(monkeypatch, tmp_path):
    monkeypatch.setenv("TONY_HOME", str(tmp_path))
    monkeypatch.setattr(game_input, "active_window_title", lambda: "Minecraft* 1.21.4")
    monkeypatch.setattr(game_profiles, "read_minecraft_keys", lambda path=None: {})
    out = games.game_select({"game": "terraria"})
    assert out["selecionado"] == "Terraria"
    assert games.selected_game() == "terraria"
    listing = {j["chave"]: j for j in games.game_list()["jogos"]}
    assert listing["minecraft"]["na_frente"] is True
    assert listing["terraria"]["selecionado"] is True


def test_active_profile_falls_back_to_selected(monkeypatch, tmp_path):
    import tony.desktop

    monkeypatch.setenv("TONY_HOME", str(tmp_path))
    games.set_selected_game("minecraft")
    monkeypatch.setattr(game_profiles, "read_minecraft_keys", lambda path=None: {})
    titles = iter(["~ : claude — Konsole", "Minecraft* 1.21.4"])
    monkeypatch.setattr(game_input, "active_window_title", lambda: next(titles, "Minecraft* 1.21.4"))
    monkeypatch.setattr(tony.desktop, "focus_window", lambda name: True)
    assert games._active_profile(None).key == "minecraft"


def test_minecraft_options_finds_flatpak(monkeypatch, tmp_path):
    flat = tmp_path / "var" / "app" / "com.mojang.Minecraft" / ".minecraft"
    flat.mkdir(parents=True)
    (flat / "options.txt").write_text("key_key.jump:key.keyboard.space\n", encoding="utf-8")
    monkeypatch.setattr(game_profiles, "_MINECRAFT_DIRS", (tmp_path / "nada" / ".minecraft", flat))
    assert game_profiles.minecraft_options() == flat / "options.txt"
    assert game_profiles.read_minecraft_keys()["pular"] == "space"


def test_focus_window_where_skips_the_launcher(monkeypatch):
    from tony import desktop

    names = {"L1": "Minecraft Launcher", "G1": "Minecraft 26.4 - Singleplayer"}
    activated = []
    monkeypatch.setattr(desktop, "IS_LINUX", True)
    monkeypatch.setattr(desktop, "is_wayland", lambda: True)
    monkeypatch.setattr(desktop.shutil, "which", lambda tool: "/usr/bin/" + tool)
    monkeypatch.setattr(desktop, "_lines", lambda args: ["L1", "G1"] if args[1] == "search" else [names[args[2]]])
    monkeypatch.setattr(desktop, "_run", lambda args: activated.append(args[2]) or True)
    found = desktop.focus_window_where("Minecraft", lambda title: game_profiles.profile_by_window(title) is not None)
    assert found == {"focused": "Minecraft 26.4 - Singleplayer", "method": "kdotool"}
    assert activated == ["G1"]


def test_focus_window_where_none_when_no_window_fits(monkeypatch):
    from tony import desktop

    monkeypatch.setattr(desktop, "IS_LINUX", True)
    monkeypatch.setattr(desktop, "is_wayland", lambda: True)
    monkeypatch.setattr(desktop.shutil, "which", lambda tool: "/usr/bin/" + tool)
    monkeypatch.setattr(desktop, "_lines", lambda args: ["L1"] if args[1] == "search" else ["Minecraft Launcher"])
    monkeypatch.setattr(desktop, "_run", lambda args: pytest.fail("não deveria ativar o launcher"))
    assert desktop.focus_window_where("Minecraft", lambda title: False) is None


def test_active_profile_focuses_game_window_not_launcher(monkeypatch, tmp_path):
    import tony.desktop

    monkeypatch.setenv("TONY_HOME", str(tmp_path))
    monkeypatch.setattr(game_profiles, "read_minecraft_keys", lambda path=None: {})
    titles = iter(["Minecraft Launcher", "Minecraft 26.4 - Singleplayer"])
    monkeypatch.setattr(game_input, "active_window_title", lambda: next(titles, "Minecraft 26.4 - Singleplayer"))
    seen = []

    def fake_where(name, accept):
        seen.append((accept("Minecraft Launcher"), accept("Minecraft 26.4 - Singleplayer")))
        return {"focused": "Minecraft 26.4 - Singleplayer"}

    monkeypatch.setattr(tony.desktop, "focus_window_where", fake_where)
    monkeypatch.setattr(tony.desktop, "focus_window", lambda name: pytest.fail("plano B não deveria rodar"))
    assert games._active_profile("minecraft").key == "minecraft"
    assert seen == [(False, True)]
