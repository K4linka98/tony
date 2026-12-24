"""Visão de objetos e imagens: enxerga itens e blocos na tela casando com as texturas do próprio jogo.

Diferente do `screen` (que lê TEXTO por OCR), aqui o Tony reconhece COISAS pela imagem:
- itens e ícones de menu/inventário  -> casamento de modelo (template matching) com a textura real;
- blocos no mundo 3D (minério, lava, madeira, folhas) -> assinatura de cor (máscara HSV),
  que aguenta melhor a luz e o ângulo do que casar a textura achatada.

Tudo local: as texturas saem do .jar da versão instalada; nada é enviado para fora.
"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path
from typing import Any

from tony.config import load_settings
from tony.errors import TonyError
from tony.log import get_logger

log = get_logger(__name__)

# Onde o Minecraft pode estar (mesmas instalações que o mc_world cobre).
_JAR_GLOBS = (
    Path.home() / ".minecraft" / "versions",
    Path.home() / ".var" / "app" / "com.mojang.Minecraft" / ".minecraft" / "versions",
    Path.home() / "snap" / "minecraft" / "current" / ".minecraft" / "versions",
    Path.home() / "Downloads" / "Minecraft" / ".minecraft" / "versions",
)
TEXTURE_PREFIX = "assets/minecraft/textures/"
# Semelhança mínima (0 a 1) para dizer "achei a textura"; 0.7 = 70% parecido.
DEFAULT_THRESHOLD = 0.7
# Escalas de GUI do Minecraft: o ícone de 16px é desenhado a 2x, 3x, 4x... conforme a tela.
# O jogo desenha ícones ampliados 2x a 6x: testamos a textura em cada escala.
GUI_SCALES = (2, 3, 4, 5, 6)
MIN_COLOR_AREA = 80  # ignora respingos de cor pequenos demais para serem um bloco

# Alvos conhecidos. 'texture' serve para casar o modelo (itens/ícones);
# 'hsv' (faixa em OpenCV: H 0-179, S/V 0-255) serve para achar o bloco no mundo pela cor.
# O que o Tony sabe reconhecer: textura do item e/ou faixa de cor (HSV) do bloco no mundo.
SIGNATURES: dict[str, dict[str, Any]] = {
    "diamante": {"texture": "item/diamond.png", "block": "block/diamond_ore.png",
                 "hsv": [(85, 90, 120), (105, 255, 255)]},  # cyan dos diamantes na pedra
    "minerio_de_ferro": {"block": "block/iron_ore.png", "hsv": [(12, 60, 120), (28, 200, 230)]},
    "minerio_de_carvao": {"block": "block/coal_ore.png", "hsv": [(0, 0, 0), (179, 60, 55)]},
    "madeira": {"block": "block/oak_log.png", "hsv": [(10, 60, 40), (25, 200, 170)]},
    "folhas": {"block": "block/oak_leaves.png", "hsv": [(35, 50, 30), (90, 255, 200)]},
    "lava": {"block": "block/lava_still.png", "hsv": [(5, 150, 180), (25, 255, 255)]},
    "agua": {"block": "block/water_still.png", "hsv": [(95, 80, 60), (125, 255, 255)]},
    "picareta_de_ferro": {"texture": "item/iron_pickaxe.png"},
    "picareta_de_madeira": {"texture": "item/wooden_pickaxe.png"},
    "mesa_de_trabalho": {"texture": "block/crafting_table_front.png"},
    "fornalha": {"texture": "block/furnace_front.png"},
}


# Carrega numpy e OpenCV só quando precisa (são bibliotecas grandes).
def _np_cv():
    try:
        import cv2
        import numpy as np
    except ModuleNotFoundError as exc:  # pragma: no cover - ambiente sem as libs
        raise TonyError("Falta a visão de imagens (numpy/opencv).",
                        "Instale com: .venv/bin/python -m pip install numpy opencv-python-headless") from exc
    return np, cv2


# ---------------------------------------------------------------- texturas do jogo
def _jars() -> list[Path]:
    jars: list[Path] = []
    for versions in _JAR_GLOBS:
        if versions.is_dir():
            jars += sorted(versions.glob("*/*.jar"), key=lambda p: p.stat().st_mtime, reverse=True)
    return jars


def _texture_cache() -> Path:
    cache = Path(load_settings().home) / "textures"
    cache.mkdir(parents=True, exist_ok=True)
    return cache


# As texturas vêm de dentro do .jar do jogo (um .jar é um arquivo zip); extraímos uma vez para ~/.tony/textures.
def extract_textures(force: bool = False) -> dict[str, Any]:
    """Tira as texturas (block/ e item/) do .jar da versão instalada e guarda em ~/.tony/textures."""
    cache = _texture_cache()
    done = (cache / ".done")
    if done.exists() and not force:
        return {"cache": str(cache), "already": True}
    jars = _jars()
    if not jars:
        raise TonyError("Não achei o Minecraft instalado para pegar as texturas.",
                        "Abra o jogo uma vez; depois rode de novo.")
    count = 0
    with zipfile.ZipFile(jars[0]) as z:
        for name in z.namelist():
            if name.startswith(TEXTURE_PREFIX) and name.endswith(".png") and (
                    "/block/" in name or "/item/" in name):
                rel = name[len(TEXTURE_PREFIX):]
                out = cache / rel
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(z.read(name))
                count += 1
    done.write_text(jars[0].name)
    return {"cache": str(cache), "textures": count, "jar": jars[0].name}


def _load_texture(rel: str):
    """Carrega uma textura por caminho relativo (ex.: 'block/diamond_ore.png'); None se não existir."""
    np, cv2 = _np_cv()
    from PIL import Image

    path = _texture_cache() / rel
    try:
        if path.exists():
            img = Image.open(path).convert("RGB")
        else:
            jars = _jars()
            if not jars:
                return None
            with zipfile.ZipFile(jars[0]) as z:
                img = Image.open(io.BytesIO(z.read(TEXTURE_PREFIX + rel))).convert("RGB")
    except (KeyError, FileNotFoundError, OSError):
        return None
    return cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)


# ---------------------------------------------------------------- tela -> imagem
# Print -> imagem no formato do OpenCV (BGR) e apaga o arquivo do print na hora.
def _grab(window: bool):
    """Tira um print, devolve (imagem BGR, deslocamento (left,top)) e apaga o arquivo do print."""
    np, cv2 = _np_cv()
    from PIL import Image

    from tony import desktop, screen

    crop = screen.active_window_box() if window else None
    shot = desktop.screenshot(load_settings().screenshots_dir)["screenshot"]
    try:
        with Image.open(shot) as original:
            img = original.convert("RGB")
            if crop:
                img = img.crop(crop)
            arr = cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)
    finally:
        Path(shot).unlink(missing_ok=True)  # não acumula prints
    offset = (crop[0], crop[1]) if crop else (0, 0)
    return arr, offset


# ---------------------------------------------------------------- reconhecimento
# "Template matching": desliza a textura pela imagem procurando onde ela encaixa melhor.
# É ótimo para ícones planos (inventário), ruim para blocos 3D no mundo.
def match_template(scene, template, threshold: float) -> list[dict[str, Any]]:
    """Acha a textura (em várias escalas de GUI) dentro da cena. Coordenadas no referencial da cena."""
    np, cv2 = _np_cv()
    hits: list[dict[str, Any]] = []
    sh, sw = scene.shape[:2]
    base = template.shape[0]
    for scale in GUI_SCALES:
        size = base * scale
        if size >= sh or size >= sw:
            break
        tmpl = cv2.resize(template, (template.shape[1] * scale, size), interpolation=cv2.INTER_NEAREST)
        res = cv2.matchTemplate(scene, tmpl, cv2.TM_CCOEFF_NORMED)
        ys, xs = np.where(res >= threshold)
        for x, y in zip(xs.tolist(), ys.tolist()):
            hits.append({"x": int(x + tmpl.shape[1] // 2), "y": int(y + tmpl.shape[0] // 2),
                         "w": int(tmpl.shape[1]), "h": int(tmpl.shape[0]), "conf": float(res[y, x])})
    return _dedupe(hits)


# Para blocos no mundo: acha manchas de uma cor (HSV = matiz, saturação, brilho). É só uma PISTA, erra às vezes.
def color_regions(scene, hsv_low, hsv_high, min_area: int = MIN_COLOR_AREA) -> list[dict[str, Any]]:
    """Regiões da cena cuja cor cai na faixa HSV dada (para blocos no mundo). Centro e tamanho de cada."""
    np, cv2 = _np_cv()
    hsv = cv2.cvtColor(scene, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, np.array(hsv_low, dtype=np.uint8), np.array(hsv_high, dtype=np.uint8))
    num, _, stats, centroids = cv2.connectedComponentsWithStats(mask, connectivity=8)
    regions = []
    for i in range(1, num):
        area = int(stats[i, cv2.CC_STAT_AREA])
        if area >= min_area:
            cx, cy = centroids[i]
            regions.append({"x": int(cx), "y": int(cy), "area": area,
                            "w": int(stats[i, cv2.CC_STAT_WIDTH]), "h": int(stats[i, cv2.CC_STAT_HEIGHT])})
    regions.sort(key=lambda r: r["area"], reverse=True)
    return regions


# Junta acertos muito próximos (a mesma coisa achada várias vezes).
def _dedupe(hits: list[dict[str, Any]], gap: int = 10) -> list[dict[str, Any]]:
    hits.sort(key=lambda h: h["conf"], reverse=True)
    kept: list[dict[str, Any]] = []
    for h in hits:
        if all(abs(h["x"] - k["x"]) > gap or abs(h["y"] - k["y"]) > gap for k in kept):
            kept.append(h)
    return kept


# Procura um alvo conhecido ("diamante", "madeira"...) e devolve onde está na tela.
def see(what: str, window: bool = True, threshold: float = DEFAULT_THRESHOLD) -> dict[str, Any]:
    """Procura um alvo conhecido na tela. Usa a textura (itens) e/ou a cor (blocos do mundo)."""
    key = _resolve(what)
    sig = SIGNATURES[key]
    scene, offset = _grab(window)
    found: list[dict[str, Any]] = []
    method = []
    template = _load_texture(sig["texture"]) if sig.get("texture") else None
    if template is not None:
        for h in match_template(scene, template, threshold):
            found.append({**h, "x": h["x"] + offset[0], "y": h["y"] + offset[1], "how": "textura"})
        method.append("textura")
    if sig.get("hsv"):
        low, high = sig["hsv"]
        for r in color_regions(scene, low, high):
            found.append({**r, "x": r["x"] + offset[0], "y": r["y"] + offset[1], "how": "cor"})
        method.append("cor")
    found.sort(key=lambda h: h.get("conf", 0) + h.get("area", 0) / 10000, reverse=True)
    return {"alvo": key, "achados": found[:20], "quantos": len(found), "metodo": method}


# Procura todos os alvos conhecidos de uma vez e conta quantos de cada.
def describe(window: bool = True, threshold: float = DEFAULT_THRESHOLD) -> dict[str, Any]:
    """O que o Tony enxerga na tela, entre os alvos que conhece."""
    scene, offset = _grab(window)
    visible = {}
    for key, sig in SIGNATURES.items():
        n = 0
        template = _load_texture(sig["texture"]) if sig.get("texture") else None
        if template is not None:
            n += len(match_template(scene, template, threshold))
        if sig.get("hsv"):
            low, high = sig["hsv"]
            n += len(color_regions(scene, low, high))
        if n:
            visible[key] = n
    return {"vejo": visible, "nada": not visible}


_ALIASES = {"arvore": "madeira", "tronco": "madeira", "arvores": "madeira", "madeiras": "madeira",
            "folha": "folhas", "ferro": "minerio_de_ferro", "carvao": "minerio_de_carvao",
            "diamantes": "diamante", "minerio_de_diamante": "diamante", "picareta": "picareta_de_ferro"}


def _resolve(what: str) -> str:
    from tony.textutil import fold

    folded = fold(what).strip().replace(" ", "_")
    if folded in SIGNATURES:
        return folded
    if folded in _ALIASES:
        return _ALIASES[folded]
    for key in SIGNATURES:
        if key in folded or folded in key or key.split("_")[0] in folded:
            return key
    raise TonyError(f"Não sei reconhecer '{what}' na tela.",
                    "Conheço: " + ", ".join(k.replace("_", " ") for k in SIGNATURES))
