"""Servidor MCP (stdio) do Tony — para Claude Code, Claude Desktop, Codex, Kimi, Gemini...

Registro (exemplos):
  claude mcp add --scope user tony -- tony mcp
  codex mcp add tony -- tony mcp

As ferramentas repassam a frase para o servidor local, então o navegador é o
mesmo usado pelo comando `tony` no terminal.
IMPORTANTE: nada pode ser impresso no stdout aqui (é o canal do protocolo MCP).
"""

from __future__ import annotations

import asyncio
import json
import os

from tony import client
from tony.cli_support import recent_errors
from tony.config import load_settings
from tony.engine import HELP_EXAMPLES


# As versões da biblioteca mcp mudaram o nome da classe. try/except ImportError testa a nova e depois a antiga.
def _server_class():
    """mcp 2.x chama de MCPServer; mcp 1.x chamava de FastMCP. Aceita os dois."""
    try:
        from mcp.server.mcpserver import MCPServer

        return MCPServer
    except ImportError:
        pass
    try:
        from mcp.server.fastmcp import FastMCP

        return FastMCP
    except ImportError as exc:
        raise SystemExit(f"Pacote 'mcp' indisponível ({exc}): rode `tony doctor --fix`.") from exc


# Monta o servidor MCP com 4 ferramentas. Cada função com @server.tool() vira uma ferramenta que a IA vê;
# a docstring (texto entre aspas triplas) é o MANUAL que a IA lê para saber como usar.
def build_server():
    settings = load_settings()
    server = _server_class()("tony")

    @server.tool()
    # A ferramenta principal: manda a frase para o servidor do Tony e devolve o resultado em JSON.
    async def tony(frase: str, pasta: str | None = None, segundo_plano: bool = False) -> str:
        """Executa no computador do usuário o que a frase pede (navegador, apps, teclado, arquivos, terminal).

        Escreva frases curtas começando com um verbo; vários passos podem ser unidos com "e" ou "depois".
        Exemplos: "abre o youtube e toca lofi" | "busca notebook no mercado livre" |
        "clica no primeiro resultado" | "lê a tela" | "abre o vscode" | 'executa "git status"'.
        `pasta` = pasta usada para caminhos relativos e comandos (padrão: pasta pessoal).
        `segundo_plano=True` = volta na hora com o id da tarefa (veja depois com tony_tarefas);
        leituras ("lê a tela", "mostra os links"...) sempre respondem na hora.
        Se a resposta tiver "ok": false, leia "hint" e corrija (reformule ou rode a correção sugerida).
        """
        from tony.jobs import needs_answer
        from tony.service import background_default

        cwd = pasta or os.path.expanduser("~")
        # Segundo plano: devolve na hora um id de tarefa. Leituras ("lê a tela") sempre esperam a resposta.
        if (segundo_plano or background_default(settings)) and not needs_answer(frase):
            result = await asyncio.to_thread(client.submit, settings, frase, cwd)
        else:
            # asyncio.to_thread roda código "bloqueante" numa thread, sem travar o servidor enquanto espera.
            result = await asyncio.to_thread(client.run, settings, frase, cwd)
        return json.dumps(result, ensure_ascii=False)

    @server.tool()
    async def tony_tarefas(id: str | None = None) -> str:  # noqa: A002 — nome visível para a IA
        """Lista as tarefas em segundo plano ou mostra o resultado completo de uma (pelo id)."""
        return json.dumps(await asyncio.to_thread(client.jobs, settings, id), ensure_ascii=False)

    @server.tool()
    async def tony_erros(quantidade: int = 5) -> str:
        """Mostra os últimos erros do Tony com a dica de correção de cada um."""
        return json.dumps(recent_errors(settings, quantidade), ensure_ascii=False)

    @server.tool()
    async def tony_exemplos() -> str:
        """Lista exemplos de frases que o Tony entende."""
        return json.dumps(HELP_EXAMPLES, ensure_ascii=False)

    return server


# Ponto de entrada de "tony mcp": conversa com a IA pela entrada/saída padrão (stdio).
def main() -> None:
    build_server().run()  # transporte stdio
