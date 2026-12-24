# Tony Vision & Action (`tony-mcp`)

> **EN** · An open-source [MCP](https://modelcontextprotocol.io) skill that gives any compatible AI agent
> **eyes** (screenshots), **arms** (mouse and keyboard) and a **local learning memory** so Tony gets better
> at using the computer over time.
>
> **PT-BR** · Uma skill open-source no padrão [MCP](https://modelcontextprotocol.io) que dá a qualquer agente
> de IA compatível **olhos** (captura de tela), **braços** (mouse e teclado) e uma **memória de aprendizado
> local**, para o Tony evoluir no uso do computador.

The AI is the brain. Tony is the body: it **sees**, **acts** and **remembers what worked**.
A IA é o cérebro. O Tony é o corpo: ele **vê**, **age** e **lembra o que funcionou**.

---

## English

### Install

Requires Python 3.10+.

```bash
git clone https://github.com/K4linka98/tony.git
cd tony/tony-mcp

# with uv
uv venv && uv pip install -e .
# or with pip
python -m venv .venv && . .venv/bin/activate && pip install -e .
```

Linux notes: X11 works out of the box. On **Wayland**, screenshots fall back to `grim` / `spectacle` /
`gnome-screenshot` automatically (because `mss` sees a black XWayland screen), and `pyautogui` can only move the
mouse over XWayland windows, so on Wayland mouse/keyboard automatically use a **virtual uinput device** instead
(needs write access to `/dev/uinput`, usually the `input` group; force a backend with `TONY_MCP_INPUT=pyautogui|uinput`).
`tkinter` is **not** required.
`paste_text` needs a clipboard tool on Linux: `wl-clipboard` (Wayland) or `xclip` (X11); KDE's klipper also works.
`get_active_window` uses `kdotool` (KDE) or `xdotool` (X11) on Linux and `pygetwindow` on Windows/macOS.

### Configure your MCP client

Claude Desktop (`claude_desktop_config.json`), Cursor, Windsurf, Cline and most clients use this shape:

```json
{
  "mcpServers": {
    "tony": {
      "command": "tony-mcp",
      "args": [],
      "env": { "TONY_MCP_TRAJECTORIES": "/absolute/path/to/tony-mcp/trajectories" }
    }
  }
}
```

If `tony-mcp` is not on the PATH, use the full path of the venv (`/path/.venv/bin/tony-mcp`) or
`"command": "uv", "args": ["--directory", "/path/to/tony-mcp", "run", "tony-mcp"]`.

Claude Code: `claude mcp add --scope user tony-vision -- tony-mcp`
Codex CLI: `codex mcp add tony-vision -- tony-mcp`

### Tools

| Tool | What it does |
|---|---|
| `get_screen_info()` | Screen width/height, cursor `(x, y)` and the list of monitors. Call first. |
| `take_screenshot(resize_factor=0.5, show_grid=False, monitor_index=0)` | Captures the screen in memory (never saved), resizes with Pillow and returns an MCP `Image` (JPEG) **plus a note** with the coordinate rule. `show_grid=True` draws a light numbered grid whose labels are **real screen coordinates** (much more precise clicks). `monitor_index`: 0 = all, 1..N = one monitor. |
| `crop_screenshot(x, y, width, height, zoom=1.0, show_grid=False)` | Full-resolution capture of one region (zoom up to 4×) to read tiny text or hit small icons. |
| `get_active_window()` | Title and rectangle of the focused window — check it before acting, so a pop-up never gets your click. |
| `move_mouse(x, y, duration=0.2)` | Smoothly moves the cursor. |
| `click_at(x, y, button="left", clicks=1)` | Moves and clicks (`left`/`right`/`middle`, 1–3 clicks). |
| `drag_mouse(start_x, start_y, end_x, end_y, duration=0.5)` | Click-and-drag between two points. |
| `scroll_screen(clicks, x=None, y=None)` | Scroll (positive = up, negative = down), optionally over a point. |
| `type_text(text, interval=0.02)` | Types text in the focused window. Never logged literally. |
| `paste_text(text)` | Clipboard + Ctrl+V (Command+V on macOS): instant, and accents/emoji never break (ç, ã, é). Never logged literally. |
| `press_key(keys)` | One key (`["enter"]`) or a shortcut (`["ctrl", "c"]`). |
| `wait_seconds(seconds)` | Waits up to 30 s for pages/programs to load before the next screenshot. |
| `run_terminal_command(command, timeout=15)` | Runs one shell command (max 30 s, no stdin, output cut at 4000 chars) and returns `exit_code`, `stdout`, `stderr`. **Off by default** — see *Terminal* below. |
| `record_skill_lesson(task_summary, action_sequence, success, notes="")` | Saves an anonymized lesson to `trajectories/tony_lessons.jsonl`. |
| `recall_lessons(query, limit=5)` | Searches your lessons **plus** `examples/` and `community_lessons/` by keywords (accents ignored) and returns the successful step sequences, best match first. |
| `list_skill_lessons(limit=10)` | Reads the most recent lessons. |
| `find_text(text, monitor_index=0, region=None)` | Finds where `text` is written on screen (OCR, accents/case ignored) and returns the center `x`, `y` and box of each match, tightest match first. Needs Tesseract (`pip install -e ".[ocr]"`). |
| `click_text(text, occurrence=1, button="left", clicks=1, region=None)` | Clicks the center of the matched text — "click Save" without coordinates. Not found → `ok: false` with a hint. |
| `wait_for_text(text, timeout=10, region=None, gone=False)` | Waits until `text` appears (or disappears with `gone=True`), up to 30 s, and returns as soon as it does. |
| `do_steps(steps)` | Runs up to 20 simple GUI steps (`{"tool": ..., "args": {...}}`) in one call, stopping at the first failure. Only mouse/keyboard/wait/text tools — never the terminal or lessons. |
| `list_elements(query="", limit=40)` | Clickable elements of the focused window (buttons, links, fields) from the OS **accessibility tree**, with exact boxes. Linux: AT-SPI; Windows: `uiautomation`. Empty → accessibility is off; use `find_text`. |
| `suggest_lesson(task_summary="")` | Drafts a lesson from the action log since the last lesson (screenshots collapsed, failures in notes). Saves nothing: review, anonymize, then `record_skill_lesson`. |

### The agent loop

0. `recall_lessons("<the task>")` — reuse what worked before.
1. `get_screen_info` → 2. `take_screenshot(show_grid=True)` (zoom with `crop_screenshot` if small) →
3. look at the image and decide → 4. `get_active_window` to confirm the target → one small action
(`click_at`, `paste_text`, `press_key`...) → 5. `wait_seconds` if something loads → screenshot again to verify → repeat.
6. When the task is done, `suggest_lesson` drafts the lesson; review it and save with `record_skill_lesson`.

### Safety

- `pyautogui.FAILSAFE = True`: slam the mouse into any **screen corner** to abort immediately.
- Every coordinate is validated against the screen resolution before the mouse moves.
- All inputs have limits (durations ≤ 5 s, clicks ≤ 3, text ≤ 5000 chars, ≤ 4 keys per shortcut).
- Logs go to **stderr** (`logging`), never stdout, so the MCP `stdio` channel is never corrupted.
- Screenshots are never written to disk (the Wayland fallback uses a private temp file deleted at once).

### Terminal (opt-in)

`run_terminal_command` makes many tasks 10× faster (folders, files, git, scripts), but a shell is powerful,
so it is **disabled until you enable it** in the client config:

```json
"env": { "TONY_MCP_ALLOW_TERMINAL": "1" }
```

Even when enabled it refuses destructive or high-risk commands (`rm -r/-f`, `mkfs`/`dd`/disk format, writes to
`/dev`, shutdown/reboot, `sudo`/`su`/`pkexec`/`runas`, `curl … | sh`, Windows `del /s`, `rd /s`, `reg delete`, fork
bombs), never waits for keyboard input, runs in your home folder and logs only the program name and argument count.
**A blocklist is a guard-rail, not a sandbox** — enable it only with an AI client you trust, ideally one that asks
before each tool call.

### How local learning works

Two JSON Lines files are created in `trajectories/` (git-ignored, **never uploaded**):

| File | Written when | Contains |
|---|---|---|
| `tony_actions.jsonl` | automatically, after every tool call | tool name, UTC timestamp, success/error, duration, **redacted** params |
| `tony_lessons.jsonl` | when the agent calls `record_skill_lesson` | abstract task summary, ordered steps that worked, success, notes |

Privacy rules enforced by `memory.py`:

- **No screenshots** are ever logged.
- The text typed with `type_text` becomes `<REDACTED_TEXT: length=N>` — passwords never reach the disk.
- E-mails, URLs, long numbers (phones, IDs, cards), long tokens/keys and home-folder user names are
  masked (`<EMAIL>`, `<URL>`, `<NUMBER>`, `<TOKEN>`, `~`).

Ready-made examples live in `examples/sample_lessons.jsonl` (try `recall_lessons("abrir terminal do vs code")`).
Example lesson line:

```json
{"schema_version": 1, "kind": "lesson", "timestamp": "2026-12-09T14:00:00+00:00",
 "task_summary": "Open the browser and search the web",
 "action_sequence": ["press_key ['super']", "type_text <browser name>", "press_key ['enter']",
                     "take_screenshot to confirm", "press_key ['ctrl', 'l']", "type_text <query>", "press_key ['enter']"],
 "success": true, "notes": "Wait ~2 s for the window before typing."}
```

### Contributing your lessons (voluntary)

Your lessons help Tony learn new workflows — but **only if you choose** to share them.

1. Open `trajectories/tony_lessons.jsonl` in a text editor.
2. **Review every line.** Delete any line that mentions people, companies, private sites, file names,
   account names or anything you would not post publicly. Only `tony_lessons.jsonl` is meant for sharing —
   never send `tony_actions.jsonl`.
3. Copy the cleaned file to `community_lessons/<your-github-user>-<YYYY-MM-DD>.jsonl`.
4. Run the same check CI runs: `python scripts/validate_lessons.py community_lessons/<file>.jsonl`
   (valid JSON, lesson schema, and no e-mail/URL/number/token/home path left).
5. Open a Pull Request titled `lessons: <short topic>`. Maintainers review it before merging.

Code contributions are welcome too — see **[CONTRIBUTING.md](CONTRIBUTING.md)** (dev setup, tests, rules for new tools).

### License

MIT — see [LICENSE](LICENSE).

---

## Português (BR)

### Instalação

Precisa de Python 3.10+.

```bash
git clone https://github.com/K4linka98/tony.git
cd tony/tony-mcp

# com uv
uv venv && uv pip install -e .
# ou com pip
python -m venv .venv && . .venv/bin/activate && pip install -e .
```

Linux: no X11 funciona direto. No **Wayland**, o print cai automaticamente para `grim` / `spectacle` /
`gnome-screenshot` (o `mss` enxerga uma tela XWayland preta), e o `pyautogui` só move o mouse sobre janelas
XWayland; por isso, no Wayland o mouse/teclado usam **sozinhos** um dispositivo virtual `uinput` (precisa de acesso a
`/dev/uinput`, normalmente o grupo `input`; force com `TONY_MCP_INPUT=pyautogui|uinput`). **Não** precisa de `tkinter`.

### Configurar o cliente MCP

```json
{
  "mcpServers": {
    "tony": {
      "command": "tony-mcp",
      "args": [],
      "env": { "TONY_MCP_TRAJECTORIES": "/caminho/absoluto/tony-mcp/trajectories" }
    }
  }
}
```

Se `tony-mcp` não estiver no PATH, use o caminho completo do venv (`/caminho/.venv/bin/tony-mcp`).
Claude Code: `claude mcp add --scope user tony-vision -- tony-mcp` · Codex: `codex mcp add tony-vision -- tony-mcp`

### Ferramentas

| Ferramenta | O que faz |
|---|---|
| `get_screen_info()` | Resolução, posição do cursor e lista de monitores. Chame primeiro. |
| `take_screenshot(resize_factor=0.5, show_grid=False, monitor_index=0)` | Captura na memória (nunca salva) e devolve a imagem JPEG + uma nota com a regra de coordenadas. `show_grid=True` desenha uma grade numerada com **coordenadas reais da tela** (cliques muito mais precisos). `monitor_index`: 0 = todos, 1..N = um monitor. |
| `crop_screenshot(x, y, width, height, zoom=1.0, show_grid=False)` | Recorte de uma região em resolução total (zoom até 4×) para ler texto miúdo ou acertar ícones pequenos. |
| `get_active_window()` | Título e retângulo da janela em foco — confira antes de agir, para um pop-up não roubar o clique. |
| `move_mouse(x, y, duration=0.2)` | Move o cursor suavemente. |
| `click_at(x, y, button="left", clicks=1)` | Move e clica (`left`/`right`/`middle`, 1–3 cliques). |
| `drag_mouse(...)` | Clica e arrasta entre dois pontos. |
| `scroll_screen(clicks, x=None, y=None)` | Rola (positivo = cima, negativo = baixo). |
| `type_text(text, interval=0.02)` | Digita na janela em foco. O texto nunca vai para o log. |
| `paste_text(text)` | Área de transferência + Ctrl+V: instantâneo e sem quebrar acentos (ç, ã, é). Não vai para o log. |
| `press_key(keys)` | Uma tecla (`["enter"]`) ou atalho (`["ctrl", "c"]`). |
| `wait_seconds(seconds)` | Espera até 30 s algo carregar antes do próximo print. |
| `run_terminal_command(command, timeout=15)` | Roda um comando no terminal (máx. 30 s, saída cortada em 4000 caracteres). **Desligado por padrão**: ative com `"TONY_MCP_ALLOW_TERMINAL": "1"` no `env`. Comandos destrutivos (`rm -rf`, formatar disco, desligar, `sudo`, `curl \| sh`, `reg delete`…) são sempre recusados. |
| `record_skill_lesson(...)` | Grava uma lição anônima em `trajectories/tony_lessons.jsonl`. |
| `recall_lessons(query, limit=5)` | Busca nas suas lições **e** em `examples/` e `community_lessons/` por palavras-chave (sem ligar para acento) e traz os passos que deram certo. |
| `list_skill_lessons(limit=10)` | Lê as lições mais recentes. |
| `find_text(text, monitor_index=0, region=None)` | Acha onde `text` está escrito na tela (OCR, sem ligar para acento/maiúscula) e devolve `x`, `y` do centro e a caixa de cada ocorrência. Precisa do Tesseract (`pip install -e ".[ocr]"`). |
| `click_text(text, occurrence=1, button="left", clicks=1, region=None)` | Clica no centro do texto achado — "clica em Salvar" sem coordenada. Não achou → `ok: false` com dica. |
| `wait_for_text(text, timeout=10, region=None, gone=False)` | Espera o texto aparecer (ou sumir, com `gone=True`), até 30 s, e responde na hora. |
| `do_steps(steps)` | Até 20 passos simples (`{"tool": ..., "args": {...}}`) numa chamada, parando no primeiro erro. Só mouse/teclado/espera/texto — nunca terminal nem lições. |
| `list_elements(query="", limit=40)` | Botões, links e campos da janela em foco pela **acessibilidade do sistema**, com caixas exatas. Linux: AT-SPI; Windows: `uiautomation`. Vazio → acessibilidade desligada; use `find_text`. |
| `suggest_lesson(task_summary="")` | Monta um rascunho de lição a partir do log desde a última lição. Não grava nada: revise, anonimize e chame `record_skill_lesson`. |

### Segurança

- `pyautogui.FAILSAFE = True`: jogue o mouse num **canto da tela** para abortar na hora.
- Coordenadas validadas contra a resolução antes de mover o mouse; limites em todos os parâmetros.
- Logs vão para o **stderr** (`logging`), nunca stdout — o canal `stdio` do MCP não quebra.
- Prints nunca são gravados em disco.

### Como funciona o aprendizado local

- `trajectories/tony_actions.jsonl` — automático, a cada ferramenta: só metadados (ferramenta, horário UTC,
  sucesso/erro, duração, parâmetros **redigidos**). O texto digitado vira `<REDACTED_TEXT: length=N>`.
- `trajectories/tony_lessons.jsonl` — quando a IA chama `record_skill_lesson`: resumo abstrato da tarefa e os
  passos que funcionaram. E-mails, URLs, números longos (CPF, telefone, cartão), tokens e nomes de usuário em
  caminhos são mascarados automaticamente.
- Tudo fica **só no seu computador** (pasta no `.gitignore`). Nada é enviado.

### Como contribuir com suas lições (voluntário)

1. Abra `trajectories/tony_lessons.jsonl`.
2. **Revise linha por linha** e apague qualquer uma que cite pessoas, empresas, sites privados, nomes de arquivos
   ou contas. Compartilhe só o `tony_lessons.jsonl` — **nunca** o `tony_actions.jsonl`.
3. Copie o arquivo limpo para `community_lessons/<seu-usuario>-<AAAA-MM-DD>.jsonl`.
4. Rode a mesma checagem do CI: `python scripts/validate_lessons.py community_lessons/<arquivo>.jsonl`
   e abra um Pull Request `lessons: <assunto>`. O GitHub Actions (`.github/workflows/ci.yml`) roda lint, testes
   e essa validação em todo PR.

Contribuições de código também são bem-vindas — veja o **[CONTRIBUTING.md](CONTRIBUTING.md)**.

### Licença

MIT — veja [LICENSE](LICENSE).
