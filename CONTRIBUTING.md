# Contribuindo com o Tony · Contributing

O repositório tem duas partes:

| Parte | Pasta | Guia |
|---|---|---|
| **Tony Vision & Action** (servidor MCP: visão, mouse/teclado, terminal controlado, lições) | `tony-mcp/` | **[tony-mcp/CONTRIBUTING.md](tony-mcp/CONTRIBUTING.md)** — ambiente, testes, regras para novas ferramentas e como enviar lições `.jsonl` anonimizadas |
| **Tony CLI** (comando `tony` por frases em português) | `tony/`, `tests/` | `python -m venv .venv && .venv/bin/pip install -e ".[all,dev]"` e `.venv/bin/python -m pytest -q` |

Regras para qualquer contribuição:

- **Lições (`.jsonl`)** vão para `tony-mcp/community_lessons/` e passam por
  `python tony-mcp/scripts/validate_lessons.py` (o CI roda o mesmo em todo Pull Request).
  Zero dados pessoais e **nenhuma imagem**.
- Nada de `print()` em servidores MCP (o stdout é o canal do protocolo): use `logging`.
- Toda ação no sistema valida a entrada; nunca enfraqueça travas de segurança (fail-safe, lista de bloqueio do terminal).
- Commits no padrão Conventional Commits (`feat:`, `fix:`, `docs:`, `lessons:`).

Ao contribuir você concorda em publicar seu trabalho sob a [licença MIT](LICENSE).
