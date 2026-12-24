"""Jogar de verdade com os olhos: achar um alvo na tela (visão) e agir — mirar a cruz nele e minerar.

Liga `vision` (reconhece o que está na tela) a `game_input` (gira a câmera e segura o clique):
é "servo-visual" — observa, corrige a mira um pouco, observa de novo, até centralizar; então minera.

Segurança: só age se a janela da frente for um jogo conhecido (nunca mexe no navegador/editor por engano).
"""

from __future__ import annotations

import time
from typing import Any

from tony import game_input, screen, vision
from tony.errors import TonyError

# A cruz do Minecraft fica no centro da janela. Para minerar um bloco, centralizamos ele na cruz.
AIM_GAIN = 0.5           # quanto do erro (px) vira movimento de mouse; <1 evita passar do ponto
AIM_TOLERANCE_PX = 60    # perto o bastante do centro para a cruz pegar o bloco
AIM_MAX_TRIES = 8
AIM_SETTLE = 0.12
TRACK_RADIUS_PX = 220    # ao mirar, segue o MESMO alvo entre quadros (não troca de bloco a cada leitura)
SCAN_TURNS = 6           # quantas viradas ao procurar o alvo em volta
SCAN_STEP = 160          # quanto girar a câmera a cada virada de procura
MINE_SECONDS = 2.5       # quanto tempo segurar o clique para quebrar um bloco
MAX_ROUNDS = 40          # teto de segurança para não minerar para sempre


# Trava de segurança: se a janela da frente não for um jogo, recusa (nunca clica no navegador por engano).
def _game_box() -> tuple[int, int, int, int]:
    """Caixa da janela do jogo na frente; recusa se não for um jogo (evita agir no programa errado)."""
    title = game_input.active_window_title()
    if not screen._is_game_window(title):
        raise TonyError(f"Nenhum jogo na frente (janela: '{title or 'desconhecida'}').",
                        "Deixe o Minecraft na frente e dentro do mundo (não no menu).")
    box = screen.active_window_box()
    if box is None:
        raise TonyError("Não consegui medir a janela do jogo.", "Clique no jogo e repita.")
    return box


def _center(box: tuple[int, int, int, int]) -> tuple[int, int]:
    return (box[0] + box[2]) // 2, (box[1] + box[3]) // 2


# min(..., key=...) acha o item com a MENOR distância até o centro (distância ao quadrado, sem raiz: mais rápido).
def _nearest_to_center(found: list[dict[str, Any]], center: tuple[int, int]) -> dict[str, Any] | None:
    if not found:
        return None
    return min(found, key=lambda h: (h["x"] - center[0]) ** 2 + (h["y"] - center[1]) ** 2)


# Igual, mas só aceita alvos dentro de um raio: serve para continuar seguindo o MESMO bloco entre quadros.
def _nearest_to(found: list[dict[str, Any]], point: tuple[int, int], radius: int | None = None) -> dict[str, Any] | None:
    if not found:
        return None
    best = min(found, key=lambda h: (h["x"] - point[0]) ** 2 + (h["y"] - point[1]) ** 2)
    if radius is not None and (best["x"] - point[0]) ** 2 + (best["y"] - point[1]) ** 2 > radius ** 2:
        return None
    return best


# Servo-visual: olha -> calcula o erro (dx, dy) até o centro -> gira a câmera um pouco -> olha de novo.
# AIM_GAIN < 1 faz girar só parte do erro, para não passar do ponto.
def aim_at(target: str) -> dict[str, Any]:
    """Gira a câmera até a cruz (centro) ficar sobre o alvo. Trava num alvo e segue ele entre quadros."""
    box = _game_box()
    cx, cy = _center(box)
    locked = None  # posição do alvo travado; começamos pelo mais próximo do centro
    last = None
    for attempt in range(AIM_MAX_TRIES):
        found = vision.see(target, window=True)["achados"]
        hit = _nearest_to(found, locked, TRACK_RADIUS_PX) if locked else _nearest_to_center(found, (cx, cy))
        if hit is None:
            hit = _nearest_to_center(found, (cx, cy))  # perdeu o alvo travado: pega o mais central
        if hit is None:
            return {"found": False, "tries": attempt, "target": target}
        dx, dy = hit["x"] - cx, hit["y"] - cy
        last, locked = hit, (hit["x"], hit["y"])
        if abs(dx) <= AIM_TOLERANCE_PX and abs(dy) <= AIM_TOLERANCE_PX:
            return {"found": True, "centered": True, "tries": attempt, "at": [hit["x"], hit["y"]], "how": hit.get("how")}
        game_input.look(int(AIM_GAIN * dx), int(AIM_GAIN * dy))  # vira a câmera na direção do alvo
        time.sleep(AIM_SETTLE)
    return {"found": True, "centered": False, "tries": AIM_MAX_TRIES,
            "at": [last["x"], last["y"]] if last else None, "how": last.get("how") if last else None}


# Minerar = segurar o botão esquerdo do mouse alguns segundos.
def mine(seconds: float = MINE_SECONDS) -> dict[str, Any]:
    """Segura o clique esquerdo para quebrar o bloco que está na cruz."""
    _game_box()  # recusa se não for o jogo
    return game_input.hold(["mouse_left"], max(0.2, float(seconds)))


# Plano B: se o alvo não aparece, gira a câmera em passos procurando em volta.
def _scan_for(target: str) -> bool:
    """Gira a câmera algumas vezes procurando o alvo; para assim que ele aparecer."""
    for _ in range(SCAN_TURNS):
        if vision.see(target, window=True)["achados"]:
            return True
        game_input.look(SCAN_STEP, 0)
        time.sleep(AIM_SETTLE)
    return bool(vision.see(target, window=True)["achados"])


# Repete mirar + minerar várias vezes e devolve um "diário" legível do que fez em cada rodada.
def harvest(target: str, rounds: int = 5, mine_seconds: float = MINE_SECONDS) -> dict[str, Any]:
    """Olha, mira e minera o alvo (madeira, minério…) algumas vezes. Diário do que fez."""
    rounds = max(1, min(int(rounds), MAX_ROUNDS))
    diary: list[str] = []
    mined = 0
    for r in range(rounds):
        aim = aim_at(target)
        if not aim["found"]:
            if not _scan_for(target):  # plano B: procurar em volta
                diary.append(f"Rodada {r + 1}: não vejo '{target}' na tela (nem girando a câmera).")
                break
            aim = aim_at(target)
        if not aim.get("found"):
            diary.append(f"Rodada {r + 1}: perdi o alvo ao mirar.")
            break
        mine(mine_seconds)
        mined += 1
        diary.append(f"Rodada {r + 1}: mirei em {aim.get('at')} (por {aim.get('how')}) e minerei {mine_seconds}s.")
        time.sleep(AIM_SETTLE)
    return {"ok": mined > 0, "target": target, "mined_rounds": mined, "diary": diary}
