"""Entrada para jogos: segurar teclas/botões por um tempo, mover o mouse e ler a janela ativa.

Linux Wayland -> teclado/mouse virtual próprio (tony/uinput.py); plano B: ydotool. kdotool = janela ativa
Linux X11     -> xdotool
Windows/macOS -> pyautogui (+ pygetwindow / osascript para a janela ativa)

Tudo que é apertado é SEMPRE solto no fim, mesmo se der erro no meio.

IDEIA CENTRAL (para aprender): cada sistema operacional tem uma ferramenta diferente para
"apertar uma tecla". Em vez de espalhar esses detalhes pelo Tony, este arquivo esconde todos
eles atrás de três funções simples: hold (segurar), tap (tocar) e look (mover o mouse). Quem
usa só pensa em "segura a tecla w"; o arquivo decide qual ferramenta chamar. Isso se chama
"camada de abstração".
"""

from __future__ import annotations

import shutil  # shutil.which("programa") -> diz se um programa existe no PC (como o comando `which`).
import subprocess  # roda programas externos (ydotool, xdotool...) a partir do Python.
import time  # time.sleep(segundos) -> espera; usado para segurar a tecla por um tempo.
from typing import Any

from tony import uinput  # nosso teclado/mouse virtual próprio para o Wayland (não depende de programa externo).
from tony import wl_keyboard  # teclado virtual NATIVO do Wayland (não-HID): passa pelo Kaspersky, sem programa externo.
# Do módulo desktop trazemos tabelas de teclas e checagens de sistema:
#   EVDEV_KEYS: nome da tecla -> número que o kernel do Linux usa (ex.: "space" -> 57).
#   XDOTOOL_KEYS: nome da tecla -> nome que o xdotool espera.
#   IS_LINUX / IS_MAC: True/False dizendo em que sistema estamos.
#   is_wayland(): True se o Linux está usando Wayland (e não o X11 antigo).
#   _pyautogui(): carrega a biblioteca pyautogui (Windows/macOS) só quando precisa.
#   _missing_tool_hint(): texto de ajuda ("instale o ydotool...") quando falta uma ferramenta.
from tony.desktop import EVDEV_KEYS, IS_LINUX, IS_MAC, XDOTOOL_KEYS, _missing_tool_hint, _pyautogui, is_wayland
from tony.errors import TonyError  # erro "amigável" do Tony: tem a mensagem e uma dica de como resolver.

MAX_HOLD_SECONDS = 30.0  # trava de segurança: nunca segurar uma tecla por mais de 30 s (evita travar o jogo).
TOOL_TIMEOUT_SECONDS = 10  # se uma ferramenta externa demorar mais que isso, desiste (evita o Tony congelar).

# Quatro tabelas que traduzem o NOME do botão do mouse ("mouse_left"...) para o código de
# CADA ferramenta. Precisamos de uma por ferramenta porque cada uma usa um código diferente:
_YDOTOOL_BUTTONS = {"mouse_left": 0x00, "mouse_right": 0x01, "mouse_middle": 0x02}  # ydotool usa números (hex).
_UINPUT_BUTTONS = {"mouse_left": uinput.BTN_LEFT, "mouse_right": uinput.BTN_RIGHT, "mouse_middle": uinput.BTN_MIDDLE}  # uinput usa as constantes do kernel.
_XDOTOOL_BUTTONS = {"mouse_left": "1", "mouse_right": "3", "mouse_middle": "2"}  # xdotool usa "1/2/3" como texto.
_PYAUTOGUI_BUTTONS = {"mouse_left": "left", "mouse_right": "right", "mouse_middle": "middle"}  # pyautogui usa palavras.
# Nomes dos modificadores no wtype (o do super chama "logo"); as demais teclas usam o nome XKB (XDOTOOL_KEYS).
_WTYPE_MODS = {"ctrl": "ctrl", "alt": "alt", "altgr": "altgr", "shift": "shift", "super": "logo", "command": "logo"}

# Cache do teste "o teclado virtual /dev/uinput realmente funciona?". _UNSET = "ainda não testei".
_UNSET = object()
_HID_BLOCKED: Any = _UNSET


# Um antivírus (Kaspersky "Prevenção de ataques BadUSB") deixa o /dev/uinput existir, mas DESCARTA em
# silêncio as teclas do teclado virtual, porque ele parece um teclado USB novo. Esta função detecta isso
# uma vez (o teste aperta o Caps Lock e é lento, por isso o resultado fica em cache) para o Tony já escolher
# um caminho que NÃO cria teclado USB (o wtype, via protocolo do compositor Wayland) e não falhar calado.
def _hid_input_blocked() -> bool:
    global _HID_BLOCKED
    if _HID_BLOCKED is _UNSET:
        try:
            from tony import kaspersky

            _HID_BLOCKED = kaspersky.input_works() is False  # None (não sei) ou True (funciona) => não bloqueado
        except Exception:  # noqa: BLE001 — na dúvida, assume que não está bloqueado
            _HID_BLOCKED = False
    return bool(_HID_BLOCKED)


def _run(args: list[str]) -> bool:
    """Roda um programa externo e devolve True se ele terminou bem (código de saída 0).

    `args` é a lista com o programa e seus parâmetros, ex.: ["ydotool", "key", "57:1"].
    `capture_output=True` esconde a saída do programa (não queremos poluir o terminal).
    O `try/except` evita que o Tony quebre se o programa não existir ou travar.
    """
    try:
        return subprocess.run(args, capture_output=True, timeout=TOOL_TIMEOUT_SECONDS).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False  # deu erro para rodar -> consideramos que falhou, sem derrubar o Tony.


def _output(args: list[str]) -> str | None:
    """Igual ao _run, mas devolve o TEXTO que o programa imprimiu (ou None se falhou/veio vazio).

    Usado para perguntar coisas ao sistema, ex.: "qual o título da janela ativa?".
    """
    if not shutil.which(args[0]):  # o programa (args[0]) nem existe no PC? então nem tenta.
        return None
    try:
        # `text=True` faz a saída vir como texto (str) em vez de bytes crus.
        out = subprocess.run(args, capture_output=True, text=True, timeout=TOOL_TIMEOUT_SECONDS)
    except (OSError, subprocess.SubprocessError):
        return None
    # Só devolve se terminou bem (returncode 0) E imprimiu algo. `.strip()` tira espaços/quebras das pontas.
    return out.stdout.strip() if out.returncode == 0 and out.stdout.strip() else None


def active_window_title() -> str | None:
    """Título da janela em primeiro plano, ou None se não der para saber.

    É a peça de SEGURANÇA mais importante dos jogos: antes de apertar qualquer tecla, o Tony
    confere se a janela da frente é mesmo o jogo (e não o navegador). Cada sistema descobre isso
    de um jeito diferente, por isso os vários caminhos abaixo.
    """
    if IS_LINUX:
        if is_wayland():
            # No Wayland usamos o kdotool: "pega a janela ativa" e depois "pega o nome dela".
            return _output(["kdotool", "getactivewindow", "getwindowname"])
        return _output(["xdotool", "getactivewindow", "getwindowname"])  # no X11, o xdotool faz o mesmo.
    if IS_MAC:
        # No macOS, um pequeno script AppleScript pergunta qual app está em primeiro plano.
        script = 'tell application "System Events" to get name of first process whose frontmost is true'
        return _output(["osascript", "-e", script])
    try:
        import pygetwindow  # no Windows, a biblioteca pygetwindow dá o título da janela ativa.

        return pygetwindow.getActiveWindowTitle() or None  # `or None` troca "" (vazio) por None.
    except Exception:  # noqa: BLE001 — sem pygetwindow, só não sabemos o título
        return None


# ---------------------------------------------------------------- por ferramenta
# As quatro funções abaixo fazem a MESMA coisa ("aperte ou solte estas teclas/botões"),
# cada uma usando uma ferramenta. `down=True` significa APERTAR; `down=False` significa SOLTAR.
# Todas devolvem True se conseguiram, para quem chamou poder tentar a próxima se uma falhar.
def _ydotool_events(inputs: list[str], down: bool) -> bool:
    # Separa a lista em teclas (ex.: "w") e botões de mouse (ex.: "mouse_left"), que o ydotool trata diferente.
    keys = [i for i in inputs if i not in _YDOTOOL_BUTTONS]  # "list comprehension": filtra a lista.
    buttons = [i for i in inputs if i in _YDOTOOL_BUTTONS]
    if any(k not in EVDEV_KEYS for k in keys):  # alguma tecla desconhecida? então o ydotool não serve aqui.
        return False
    ok = True
    if keys:
        # Monta "numero:1" (apertar) ou "numero:0" (soltar) para cada tecla e manda tudo de uma vez.
        ok = _run(["ydotool", "key", *[f"{EVDEV_KEYS[k]}:{1 if down else 0}" for k in keys]])
    for button in buttons:
        flag = 0x40 if down else 0x80  # ydotool usa 0x40 para "pressionar" e 0x80 para "soltar" o botão.
        # `flag | código` combina os dois bits; `and ok` acumula: só fica True se TUDO deu certo.
        ok = _run(["ydotool", "click", hex(flag | _YDOTOOL_BUTTONS[button])]) and ok
    return ok


def _wtype_events(inputs: list[str], down: bool) -> bool:
    # wtype usa o protocolo de teclado virtual do Wayland (zwp_virtual_keyboard_v1): entrega as teclas
    # DIRETO no compositor, sem criar um teclado USB no /dev/uinput. Por isso o Kaspersky (BadUSB) e afins
    # NÃO o bloqueiam. Só teclado, porém: devolve False se vier um botão de mouse, para outro backend tentar.
    if any(i in _UINPUT_BUTTONS for i in inputs):
        return False
    mods = [i for i in inputs if i in _WTYPE_MODS]
    keys = [i for i in inputs if i not in _WTYPE_MODS]
    # wtype aceita um nome de keysym XKB (Return, Escape, space...) OU um único caractere literal (a, 1).
    if any(k not in XDOTOOL_KEYS and len(k) != 1 for k in keys):
        return False  # tecla que o wtype não saberia nomear -> deixa o uinput/ydotool tentar
    args = ["wtype"]
    if down:  # apertar: primeiro os modificadores (-M), depois segurar cada tecla (-P mantém pressionada)
        for mod in mods:
            args += ["-M", _WTYPE_MODS[mod]]
        for key in keys:
            args += ["-P", XDOTOOL_KEYS.get(key, key)]
    else:  # soltar: libera as teclas (-p) e depois os modificadores (-m), na ordem inversa
        for key in keys:
            args += ["-p", XDOTOOL_KEYS.get(key, key)]
        for mod in mods:
            args += ["-m", _WTYPE_MODS[mod]]
    return True if len(args) == 1 else _run(args)  # lista vazia (nada a apertar) -> sucesso trivial


def _wlkbd_events(inputs: list[str], down: bool) -> bool:
    # Entrada nativa do Wayland (tony/wl_keyboard.py): fala com o compositor, não cria teclado/mouse USB,
    # então passa pelo Kaspersky. No KDE (fake_input) cobre teclas E botões de mouse; no zwp, só teclas.
    return wl_keyboard.keys_by_name(inputs, down)


def _uinput_events(inputs: list[str], down: bool) -> bool:
    # Se algum item não é tecla conhecida NEM botão conhecido, o uinput não dá conta -> False.
    if any(i not in EVDEV_KEYS and i not in _UINPUT_BUTTONS for i in inputs):
        return False
    try:
        # Para cada item, usa o código do botão se for botão, senão o código da tecla. `or` aqui funciona
        # porque _UINPUT_BUTTONS.get(i) devolve None quando i não é botão, caindo no EVDEV_KEYS[i].
        uinput.keys([_UINPUT_BUTTONS.get(i) or EVDEV_KEYS[i] for i in inputs], down)
    except OSError:
        return False  # sem permissão no /dev/uinput, por exemplo -> falhou.
    return True


def _xdotool_events(inputs: list[str], down: bool) -> bool:
    ok = True
    for item in inputs:
        if item in _XDOTOOL_BUTTONS:  # é botão de mouse?
            ok = _run(["xdotool", "mousedown" if down else "mouseup", _XDOTOOL_BUTTONS[item]]) and ok
        else:  # é tecla: usa o nome que o xdotool entende (XDOTOOL_KEYS), ou o próprio nome se não houver tradução.
            ok = _run(["xdotool", "keydown" if down else "keyup", XDOTOOL_KEYS.get(item, item)]) and ok
    return ok


def _pyautogui_events(inputs: list[str], down: bool) -> bool:
    gui = _pyautogui()  # carrega a biblioteca pyautogui (Windows/macOS).
    for item in inputs:
        if item in _PYAUTOGUI_BUTTONS:
            # `(gui.mouseDown if down else gui.mouseUp)(...)` escolhe a função e já a chama na mesma linha.
            (gui.mouseDown if down else gui.mouseUp)(button=_PYAUTOGUI_BUTTONS[item])
        else:
            key = {"escape": "esc"}.get(item, item)  # pyautogui chama o Esc de "esc".
            (gui.keyDown if down else gui.keyUp)(key)
    return True


def _backend(inputs: list[str] | None = None):
    """Escolhe qual ferramenta usar AGORA e devolve (nome, função). É o "cérebro" da abstração.

    Preferências por sistema (todas as que não são /dev/uinput sobrevivem ao Kaspersky/BadUSB):
      - Windows/macOS: pyautogui (SendInput / CGEvent — APIs do próprio SO, não teclado USB).
      - Linux X11: xdotool (XTEST, via servidor X — também não é teclado USB).
      - Linux Wayland: uinput (nosso, melhor para jogos) QUANDO não está bloqueado; se um antivírus
        bloqueia o /dev/uinput, cai para o wtype (protocolo do compositor, não-HID) para teclas; o
        ydotool fica por último, pois também usa /dev/uinput e sofre o mesmo bloqueio.

    `inputs` permite saber se a ação exige o mouse: o wtype só faz teclado, então ações com botão de
    mouse precisam de um caminho HID (uinput/ydotool) de qualquer jeito.
    """
    if IS_LINUX and is_wayland():
        needs_mouse = bool(inputs) and any(i in _UINPUT_BUTTONS for i in inputs)
        blocked = _hid_input_blocked()  # antivírus descartando o teclado virtual?
        # Só escolhemos um backend "não-HID" (nativo/wtype) quando ele consegue mapear TODAS as
        # teclas/botões pedidos; senão quem chama falharia em vez de cair para o uinput.
        wl_ok = bool(inputs) and wl_keyboard.available() and wl_keyboard.can_handle(inputs)
        wtype_ok = bool(inputs) and not needs_mouse and all(
            i in _WTYPE_MODS or i in XDOTOOL_KEYS or len(i) == 1 for i in inputs)
        if uinput.available() and not blocked:
            return "uinput", _uinput_events  # caminho preferido (melhor para jogos), quando funciona
        if wl_ok:
            return "wl_keyboard", _wlkbd_events  # nativo, não-HID: passa pelo Kaspersky (teclas e, no KDE, mouse)
        if wtype_ok and shutil.which("wtype"):
            return "wtype", _wtype_events  # wtype externo (plano B do nativo), só teclas
        if shutil.which("ydotool") and not blocked:
            return "ydotool", _ydotool_events
        if uinput.available():  # última tentativa: pode estar bloqueado, mas é o que há
            return "uinput", _uinput_events
        raise TonyError("Não consigo controlar o teclado/mouse no Wayland.", _missing_tool_hint())
    if IS_LINUX and shutil.which("xdotool"):
        return "xdotool", _xdotool_events
    return "pyautogui", _pyautogui_events


# ---------------------------------------------------------------- API
# Estas três funções (hold, tap, look) são o que o resto do Tony realmente usa.
def hold(inputs: list[str], seconds: float) -> dict[str, Any]:
    """Segura juntos teclas/botões por `seconds` (0 = só um toque) e solta tudo.

    Exemplo: hold(["ctrl", "w"], 2) = segura Ctrl+W por 2 segundos (correr pra frente no Minecraft).
    Devolve um dicionário contando o que foi feito (quais teclas, quanto tempo, qual ferramenta).
    """
    if not inputs:  # lista vazia -> não há o que apertar.
        raise TonyError("Nenhuma tecla para apertar.", "")
    # "Prende" o tempo entre 0 e o máximo: max(0, ...) impede negativo; min(..., MAX) impede exagero.
    seconds = max(0.0, min(float(seconds), MAX_HOLD_SECONDS))
    method, events = _backend(inputs)  # descobre a ferramenta certa para ESTAS teclas/botões.
    try:
        if not events(inputs, True):  # APERTA tudo (down=True). Se falhar, avisa qual tecla não foi.
            raise TonyError(f"Não consegui apertar {', '.join(inputs)}.", _missing_tool_hint())
        time.sleep(seconds if seconds > 0 else 0.05)  # espera segurando; se seconds=0, um toque bem curto.
    finally:
        # `finally` roda SEMPRE, mesmo se deu erro acima: garante que as teclas sejam SOLTAS (down=False).
        # Solta na ordem inversa (reversed) — boa prática, como "último a entrar, primeiro a sair".
        events(list(reversed(inputs)), False)
    return {"held": inputs, "seconds": seconds, "method": method}


def tap(inputs: list[str], times: int = 1, interval: float = 0.15) -> dict[str, Any]:
    """Toca (aperta e solta rápido) as teclas/botões `times` vezes, com uma pausinha entre cada.

    Ex.: tap(["space"], 3) = pular 3 vezes. `interval` é a pausa (em segundos) entre os toques.
    """
    # `range(...)` repete o bloco. max(1, min(times, 50)): pelo menos 1, no máximo 50 (trava de segurança).
    # O `_` é um nome de variável "lixo": usamos quando não nos importa o valor do contador.
    for _ in range(max(1, min(times, 50))):
        result = hold(inputs, 0)  # cada toque é um hold de duração 0.
        time.sleep(interval)
    return {**result, "times": times}  # `{**result, ...}` copia o dicionário e acrescenta "times".


def look(dx: int, dy: int) -> dict[str, Any]:
    """Move o mouse relativo à posição atual (gira a câmera nos jogos 3D).

    `dx` = quanto mexer na horizontal (positivo = direita), `dy` = na vertical (positivo = baixo).
    "Relativo" quer dizer "a partir de onde o mouse está", e não "para um ponto fixo da tela" —
    é assim que os jogos giram a câmera.
    """
    if IS_LINUX and is_wayland():
        blocked = _hid_input_blocked()
        if uinput.available() and not blocked:
            try:
                uinput.close_abs()  # o ponteiro absoluto bloqueia o movimento relativo da câmera
                uinput.move(dx, dy)
                return {"look": [dx, dy], "method": "uinput"}
            except OSError:
                pass  # plano B abaixo
        if wl_keyboard.move_rel(dx, dy):  # mouse nativo (fake_input do KDE): passa pelo Kaspersky
            return {"look": [dx, dy], "method": "wl_keyboard"}
        if uinput.available():  # última tentativa pelo /dev/uinput (pode estar bloqueado)
            try:
                uinput.close_abs()
                uinput.move(dx, dy)
                return {"look": [dx, dy], "method": "uinput"}
            except OSError:
                pass
        if shutil.which("ydotool") and _run(["ydotool", "mousemove", "-x", str(dx), "-y", str(dy)]):
            return {"look": [dx, dy], "method": "ydotool"}
        raise TonyError("Não consegui mover o mouse no Wayland.",
                        # O mouse no Wayland só anda por /dev/uinput (ou ydotool, que usa o mesmo). Não há um
                        # equivalente "não-HID" ao wtype para o ponteiro, então sob o Kaspersky a câmera/cliques
                        # precisam da proteção liberada; teclas continuam funcionando pelo wtype.
                        (_missing_tool_hint() + " Se o Kaspersky estiver bloqueando o mouse virtual, rode "
                         "`tony liberar-teclado`." if _hid_input_blocked() else _missing_tool_hint()))
    if IS_LINUX and shutil.which("xdotool") and _run(["xdotool", "mousemove_relative", "--", str(dx), str(dy)]):
        return {"look": [dx, dy], "method": "xdotool"}
    _pyautogui().moveRel(dx, dy, duration=0.2)  # Windows/macOS: move relativo, suave (0,2 s).
    return {"look": [dx, dy], "method": "pyautogui"}
