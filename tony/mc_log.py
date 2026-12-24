"""O log do jogo (logs/latest.log): o que o Minecraft respondeu, lido enquanto ele roda — só leitura.

O jogo escreve no log, na hora, cada mensagem que aparece no chat (linhas com "[CHAT]"). É assim
que o Tony "ouve" as respostas ("Game rule advance_time is now set to false", "Unknown command"...)
e acompanha uma construção em etapas ("[Tony: muralha] 3/24: ...").
"""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

from tony import mc_world

CHAT_MARK = "[CHAT] "
POLL_SECONDS = 0.5


def log_path(world: Path | None = None) -> Path | None:
    """latest.log do jogo deste mundo; sem mundo, o log mais recente entre as instalações do PC."""
    if world is not None:
        candidates = [mc_world.game_dir(world) / "logs" / "latest.log"]
    else:
        candidates = [saves.parent / "logs" / "latest.log" for saves in mc_world.saves_dirs()]
    found = [path for path in candidates if path.is_file()]
    return max(found, key=lambda path: path.stat().st_mtime) if found else None


def log_end(path: Path | None) -> int:
    """Tamanho atual do log: ler a partir daqui = só o que o jogo escrever depois."""
    try:
        return path.stat().st_size if path else 0
    except OSError:
        return 0


def read_since(path: Path, offset: int) -> tuple[list[str], int]:
    """Linhas completas escritas depois de `offset` e o novo offset. Log recriado (jogo reaberto) = do começo."""
    if path.stat().st_size < offset:
        offset = 0
    with path.open("rb") as handle:
        handle.seek(offset)
        raw = handle.read()
    end = raw.rfind(b"\n") + 1  # só linhas completas; o pedaço final fica para a próxima leitura
    return raw[:end].decode("utf-8", errors="replace").splitlines(), offset + end


def chat_text(line: str) -> str | None:
    """Texto que apareceu no chat, ou None se a linha do log não é do chat."""
    at = line.find(CHAT_MARK)
    return line[at + len(CHAT_MARK):].strip() if at >= 0 else None


def chat_since(path: Path, offset: int) -> list[str]:
    """Mensagens do chat escritas depois de `offset`."""
    lines, _ = read_since(path, offset)
    return [text for text in (chat_text(line) for line in lines) if text is not None]


def follow(path: Path, offset: int, done: Callable[[str], bool], timeout: float) -> tuple[list[str], int, bool]:
    """Acompanha o chat até done(mensagem) ser verdade ou o tempo acabar: (mensagens, offset, terminou?).

    Devolve TODAS as mensagens lidas, inclusive as que vieram junto e depois da que encerrou.
    """
    deadline = time.monotonic() + timeout
    seen: list[str] = []
    while True:
        lines, offset = read_since(path, offset)
        texts = [text for text in (chat_text(line) for line in lines) if text is not None]
        seen += texts
        if any(done(text) for text in texts):
            return seen, offset, True
        if time.monotonic() >= deadline:
            return seen, offset, False
        time.sleep(POLL_SECONDS)
