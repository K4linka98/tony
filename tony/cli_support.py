"""Funções auxiliares do CLI (saída, erros recentes)."""

from __future__ import annotations

import json
import sys
from typing import Any

from tony.config import Settings


# Toda resposta do CLI sai por aqui, em JSON: a IA lê esse JSON para saber o que aconteceu.
def emit(data: Any) -> None:
    """Imprime JSON legível no stdout (UTF-8 mesmo no Windows)."""
    text = json.dumps(data, ensure_ascii=False, indent=2, default=str)
    try:
        sys.stdout.write(text + "\n")
    # Terminais antigos do Windows não aceitam acentos: aí escrevemos os bytes UTF-8 direto.
    except UnicodeEncodeError:
        sys.stdout.buffer.write((text + "\n").encode("utf-8"))
    sys.stdout.flush()


# Lê os últimos erros de errors.jsonl (um JSON por linha), usado por "tony erros".
def recent_errors(settings: Settings, limit: int = 5) -> list[dict[str, Any]]:
    path = settings.logs_dir / "errors.jsonl"
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    errors = []
    # lines[-N:] = as últimas N linhas. min/max mantêm N entre 1 e 100.
    for line in lines[-max(1, min(limit, 100)):]:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        entry.pop("trace", None)  # o traceback completo continua no arquivo
        errors.append(entry)
    return errors


# Últimas linhas do tony.log ("tony log"). Sem arquivo, devolve lista vazia em vez de quebrar.
def tail_log(settings: Settings, lines: int = 40) -> list[str]:
    try:
        return (settings.logs_dir / "tony.log").read_text(encoding="utf-8").splitlines()[-lines:]
    except OSError:
        return []
