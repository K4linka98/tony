# Contribuindo com o Tony (`tony-mcp`) 🤖🦾👁️ · Contributing

Obrigado pelo interesse em ajudar o **Tony** a enxergar melhor, agir com mais precisão e aprender novos
fluxos de trabalho no computador! Dá para contribuir de duas formas: **ensinando lições** (o que funcionou
numa tarefa real) ou **melhorando o código** (novas ferramentas, correções, documentação).

Thank you for helping Tony learn! Contribute **lessons** (what worked on a real task) or **code**.

---

## 1. Development setup · Ambiente de desenvolvimento

```bash
git clone https://github.com/K4linka98/tony.git
cd tony/tony-mcp
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e ".[dev]" ruff
```

Run everything CI runs · Rode o mesmo que o CI roda:

```bash
ruff check .                         # lint (rules pinned in pyproject.toml)
python -m pytest -q                  # unit tests — they never touch your real screen
python scripts/validate_lessons.py   # validates community_lessons/*.jsonl
```

Try the server by hand · Teste o servidor na mão:

```bash
mcp dev src/tony_mcp/server.py    # MCP Inspector in the browser (from mcp[cli])
```

## 2. Contributing lessons (`.jsonl`) · Enviando lições

Lessons are created locally when an agent calls `record_skill_lesson`; they are saved in
`trajectories/tony_lessons.jsonl` (git-ignored, never uploaded automatically).

Start from the model file **`examples/sample_lessons.jsonl`** · Use como modelo o arquivo de exemplos.
`recall_lessons` already searches `examples/` and `community_lessons/`, so merged lessons help every user.

**Regras obrigatórias de privacidade · Mandatory privacy rules**

1. **Review every line.** Remove anything that identifies a person, company, private site,
   account, file name or anything you would not post publicly.
   **Revise cada linha** e apague o que identificar pessoas, empresas, sites privados, contas ou arquivos.
   **Zero dados sensíveis:** nada de nomes reais, e-mails, senhas, pastas pessoais (`C:\Users\SeuNome`) ou tokens.
   **Sem imagens:** o repositório não aceita prints (`.png`, `.jpg`), só `.jsonl` de texto estruturado.
2. Share **only lessons**. Never submit `tony_actions.jsonl` (it is a raw action log).
   Envie **só lições**; nunca o `tony_actions.jsonl`.
3. Copy the cleaned file to `community_lessons/<github-user>-<YYYY-MM-DD>.jsonl`.
4. Validate: `python scripts/validate_lessons.py community_lessons/<file>.jsonl`.
   It rejects invalid JSON, non-lesson entries and text that still contains an e-mail,
   URL, long number (phone/ID/card), token/key or a home-folder user name.
5. Open a Pull Request titled `lessons: <short topic>` (e.g. `lessons: LibreOffice Calc basics`).
   CI (`.github/workflows/ci.yml`) runs the same checks on every PR.

A good lesson is **abstract and reusable**:

```json
{"schema_version": 1, "kind": "lesson", "timestamp": "2026-12-09T14:00:00+00:00",
 "task_summary": "Open a terminal on KDE Linux",
 "action_sequence": ["press_key ['ctrl', 'alt', 't']", "wait_seconds 1", "get_active_window to confirm 'Konsole'"],
 "success": true, "notes": "If nothing opens, use the app launcher: press_key ['super'], paste_text <app name>."}
```

Failed lessons (`"success": false`) are welcome too when `notes` explain what to avoid.

## 3. Contributing code · Enviando código

1. Fork, then create a branch: `feat/<tool-name>` or `fix/<short-description>`.
2. Write a test first (`tests/`), then the code. Keep files under ~500 lines
   (split helpers like `imaging.py`, `window.py`, `clipboard.py`).
3. Rules every new tool must follow:
   - Strict type hints and a docstring written **for the AI**: the AI chooses tools by reading it, so say
     *what* it does, *when* to use it, units, limits and an example.
   - Validate every input (coordinates inside the screen, clamped durations/sizes) and raise
     `ValueError` with a message that tells the AI how to fix the call.
   - Wrap the body with `_tracked(...)` so the call is logged — and add any parameter that may hold
     private text to `SECRET_PARAMS` in `memory.py` so it is redacted.
   - Never `print()` (stdout is the MCP channel); use `logging`. Never write screenshots to disk.
   - Keep `pyautogui.FAILSAFE = True`.
   - Anything that touches the OS must validate input. The terminal tool (`terminal.py`) stays
     **opt-in** (`TONY_MCP_ALLOW_TERMINAL`) — never make it on by default or weaken `BLOCKED_PATTERNS`.
4. Run `ruff check .` and `python -m pytest -q`, update `README.md` (tool table), and open a PR using
   Conventional Commits in the title (`feat: add find_text tool`, `fix: ...`, `docs: ...`).

## 4. Code of conduct · Conduta

Be kind and constructive. Never submit content that collects or exposes other people's data,
bypasses security controls, or automates abuse of websites or games.
Seja gentil. Não envie nada que exponha dados de terceiros ou burle proteções.

By contributing you agree your work is released under the [MIT License](LICENSE).
