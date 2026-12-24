"""Frases com "... na janela do X": a mesma ação, mas numa janela que pode estar atrás.

  clica em 531 327 na janela do minecraft   -> window_click (x, y = posição na imagem da janela)
  aperta esc na janela do minecraft         -> window_keys
  digita /time set day na janela do kwrite  -> window_type

COMO LER ESTE ARQUIVO (para aprender):
  Em vez de reescrever o entendimento de "clica", "aperta" e "digita", cortamos o final
  "na janela do X", pedimos ao parser normal para entender o começo da frase e só
  trocamos o tipo da ação (mouse_click -> window_click...). Reaproveitar é melhor que copiar.
  O parse_step chega como PARÂMETRO (e não por import) para não criar um import circular
  (parser.py importa este arquivo; se este importasse o parser.py, um esperaria o outro).
"""

from __future__ import annotations

import re
from collections.abc import Callable

from tony.actions import Action

# "<o resto da frase> na janela do|da|de <nome>" (o nome vai até o fim da frase).
_SUFFIX = re.compile(r"^(?P<body>.+?)\s+n[ao]\s+janela\s+(?:do|da|de)\s+(?P<name>[^\s\"'].*?)\s*[.!]?$",
                     re.IGNORECASE)
# Ação normal -> versão "na janela".
_TO_WINDOW = {"mouse_click": "window_click", "press_keys": "window_keys", "type_text": "window_type"}


def in_window(step: str, parse_step: Callable[[str], Action]) -> Action | None:
    """Action de janela em segundo plano, ou None se a frase não for desse tipo."""
    match = _SUFFIX.match(step)
    if not match:
        return None
    inner = parse_step(match.group("body"))
    kind = _TO_WINDOW.get(inner.kind)
    if kind is None:  # ex.: "tira um print da janela do X" continua com o parser normal.
        return None
    name = match.group("name").strip()
    if kind == "window_click":
        params = {"name": name, "x": inner.params["x"], "y": inner.params["y"],
                  "button": inner.params.get("button", "left")}
    elif kind == "window_keys":
        params = {"name": name, "keys": inner.params["keys"]}
    else:
        params = {"name": name, "text": inner.params["text"]}
    return Action(kind, params)
