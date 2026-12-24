"""Perfis de jogos: que tecla/botão faz cada ação e como reconhecer a janela do jogo.

Teclas usam os nomes do Tony ("w", "space", "shift", "ctrl", "escape", "1"...);
botões do mouse são "mouse_left" e "mouse_right".
Quando o jogo guarda as teclas num arquivo (Minecraft: options.txt), as do usuário valem.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

# O Minecraft pode estar instalado de várias formas (padrão, flatpak, snap, launcher baixado à parte).
# Lugares onde o Minecraft pode estar instalado (normal, Flatpak, Snap...).
_MINECRAFT_DIRS = (
    Path.home() / ".minecraft",
    Path.home() / ".var" / "app" / "com.mojang.Minecraft" / ".minecraft",
    Path.home() / "snap" / "minecraft" / "current" / ".minecraft",
    Path.home() / "Downloads" / "Minecraft" / ".minecraft",
)


def minecraft_options() -> Path:
    """Caminho do options.txt do Minecraft, achando a instalação onde ela estiver."""
    for base in _MINECRAFT_DIRS:
        option = base / "options.txt"
        if option.exists():
            return option
    return _MINECRAFT_DIRS[0] / "options.txt"


MINECRAFT_OPTIONS = minecraft_options()


@dataclass(frozen=True)
# Um perfil de jogo: nome, como reconhecer a janela (regex do título) e "ação -> tecla".
class GameProfile:
    key: str
    name: str
    window: str  # regex (sem acento, minúsculo) do título da janela
    controls: dict[str, str] = field(default_factory=dict)
    look_pixels: int = 300  # quanto o mouse anda num "olha pra direita"


# Ações comuns: frente, tras, esquerda, direita, pular, agachar, correr, atacar, usar,
# inventario, soltar, menu, chat, cima, baixo, slot1..slot9(0)
# Dict comprehension: cria {"slot1": "1", ..., "slot9": "9"} numa linha só.
_HOTBAR = {f"slot{n}": str(n) for n in range(1, 10)}

MINECRAFT = GameProfile("minecraft", "Minecraft", r"^minecraft\*?\s+\d+\.\d+", {
    "frente": "w", "tras": "s", "esquerda": "a", "direita": "d", "pular": "space", "agachar": "shift",
    "correr": "ctrl", "atacar": "mouse_left", "usar": "mouse_right", "inventario": "e", "soltar": "q",
    "menu": "escape", "chat": "t", "comando": "t", "trocar_mao": "f", "pegar_bloco": "mouse_middle",
    "perspectiva": "f5", "tela_cheia": "f11", "jogadores": "tab", "conquistas": "l", **_HOTBAR,
})
TERRARIA = GameProfile("terraria", "Terraria", r"^terraria(?::|$)", {
    "esquerda": "a", "direita": "d", "cima": "w", "baixo": "s", "frente": "d", "tras": "a", "pular": "space",
    "atacar": "mouse_left", "usar": "mouse_right", "inventario": "escape", "soltar": "t", "menu": "escape",
    "gancho": "e", "cura": "h", "mana": "j", "agachar": "s", **_HOTBAR, "slot10": "0",
}, look_pixels=150)
GENERIC = GameProfile("generico", "Jogo (WASD)", r"$^", {
    "frente": "w", "tras": "s", "esquerda": "a", "direita": "d", "pular": "space", "agachar": "ctrl",
    "correr": "shift", "atacar": "mouse_left", "usar": "mouse_right", "inventario": "i", "menu": "escape",
    "interagir": "e", **_HOTBAR,
})
# Perfis por chave: PROFILES["minecraft"]. O GENERIC usa a regex "$^" que nunca casa (só é usado se escolhido).
PROFILES = {p.key: p for p in (MINECRAFT, TERRARIA, GENERIC)}

# options.txt do Minecraft: nome interno -> ação do Tony
# Nome interno das teclas no options.txt do Minecraft -> nome da ação no Tony.
_MINECRAFT_KEY_NAMES = {
    "key.forward": "frente", "key.back": "tras", "key.left": "esquerda", "key.right": "direita",
    "key.jump": "pular", "key.sneak": "agachar", "key.sprint": "correr", "key.attack": "atacar",
    "key.use": "usar", "key.inventory": "inventario", "key.drop": "soltar", "key.chat": "chat",
    "key.swapOffhand": "trocar_mao", "key.pickItem": "pegar_bloco", "key.playerlist": "jogadores",
    "key.advancements": "conquistas", "key.togglePerspective": "perspectiva", "key.fullscreen": "tela_cheia",
    "key.command": "comando",
    **{f"key.hotbar.{n}": f"slot{n}" for n in range(1, 10)},
}
_MINECRAFT_SPECIAL = {
    "left.shift": "shift", "right.shift": "shift", "left.control": "ctrl", "right.control": "ctrl",
    "left.alt": "alt", "right.alt": "alt", "space": "space", "escape": "escape", "enter": "enter", "tab": "tab",
}


def _minecraft_key(value: str) -> str | None:
    """'key.keyboard.left.shift' -> 'shift'; 'key.mouse.left' -> 'mouse_left'."""
    if value.startswith("key.mouse."):
        button = value.removeprefix("key.mouse.")
        return {"left": "mouse_left", "right": "mouse_right", "middle": "mouse_middle"}.get(button)
    if not value.startswith("key.keyboard."):
        return None
    key = value.removeprefix("key.keyboard.")
    if key in _MINECRAFT_SPECIAL:
        return _MINECRAFT_SPECIAL[key]
    return key if re.fullmatch(r"[a-z0-9]", key) else None


# Lê as teclas que o PRÓPRIO jogador configurou no Minecraft, para o Tony apertar as teclas certas.
def read_minecraft_keys(path: Path | None = None) -> dict[str, str]:
    """Teclas que o usuário configurou no Minecraft (vazio se o jogo ainda não criou o arquivo)."""
    path = path or minecraft_options()
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return {}
    keys: dict[str, str] = {}
    for line in lines:
        match = re.match(r"^key_(key\.[\w.]+):(\S+)$", line.strip())
        if match and match.group(1) in _MINECRAFT_KEY_NAMES:
            key = _minecraft_key(match.group(2))
            if key:
                keys[_MINECRAFT_KEY_NAMES[match.group(1)]] = key
    return keys


# Perfil final: teclas padrão com as do usuário por cima (o que o usuário mudou vale mais).
def profile_for(key: str) -> GameProfile:
    """Perfil com as teclas do usuário aplicadas por cima das padrão."""
    profile = PROFILES.get(key, GENERIC)
    if profile.key == "minecraft":
        user_keys = read_minecraft_keys()
        if user_keys:
            return GameProfile(profile.key, profile.name, profile.window, {**profile.controls, **user_keys},
                               profile.look_pixels)
    return profile


# Descobre o jogo pelo título da janela da frente.
def profile_by_window(title: str) -> GameProfile | None:
    from tony.textutil import fold

    folded = fold(title).strip()
    for profile in PROFILES.values():
        if re.search(profile.window, folded):
            return profile_for(profile.key)
    return None
