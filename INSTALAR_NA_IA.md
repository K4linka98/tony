# Instalar o Tony pela sua IA

Copie **todo o bloco abaixo** e cole na sua IA (Claude Code, Codex/ChatGPT, Kimi Code ou Gemini CLI).
Ela instala, configura e testa o Tony sozinha.

> ⚠️ A IA precisa conseguir **rodar comandos no seu computador**. Funciona em: **Claude Code**,
> **Codex** (app ou CLI do ChatGPT), **Kimi Code CLI**, **Gemini CLI** e no **Claude Desktop** (via MCP).
> O chat comum no navegador (chatgpt.com, kimi.com, claude.ai) **não** consegue mexer no seu PC.

---

```text
Instale e configure o Tony (automação do computador) neste PC e passe a usá-lo:

1. Descubra o sistema operacional e rode o instalador:
   - Linux ou macOS (terminal):
     curl -fsSL https://raw.githubusercontent.com/K4linka98/tony/main/install.sh | bash
   - Windows (PowerShell):
     irm https://raw.githubusercontent.com/K4linka98/tony/main/install.ps1 | iex

2. Rode `tony doctor`. Se algo obrigatório estiver faltando, rode `tony doctor --fix`.
   Se aparecer "needs_admin", me mostre os comandos e peça minha permissão antes de usar sudo/administrador.
   (Se `tony` não for encontrado, use ~/.tony/bin/tony ou %USERPROFILE%\.tony\bin\tony.cmd.)

3. Leia as instruções da skill em ~/.tony/app/skill/SKILL.md (no Windows:
   %USERPROFILE%\.tony\app\skill\SKILL.md) e siga-as a partir de agora:
   tudo o que eu pedir para fazer no computador, no navegador ou em aplicativos,
   faça usando o comando `tony` com frases em português.

4. Teste com: tony "abre o google"   e me diga se funcionou.
```

---

### Instalar de um pendrive (ou de uma pasta copiada)

Não precisa ter Git nem Python: o que faltar é baixado só para o Tony (precisa de internet).

| Sistema | O que fazer, dentro da pasta do Tony |
|---|---|
| Windows | clique duas vezes em `instalar.cmd` — ou no PowerShell: `powershell -ExecutionPolicy Bypass -File .\install.ps1` |
| Linux / macOS (terminal, Konsole) | `bash install.sh` |

Depois, na IA, peça: *"Leia ~/.tony/app/skill/SKILL.md (Windows: %USERPROFILE%\.tony\app\skill\SKILL.md),
siga as instruções e teste com `tony "abre o google"`."*
A cópia de pendrive também se atualiza sozinha pelo GitHub.

### Atualizações

Você não precisa fazer nada: o Tony confere o GitHub uma vez por dia e se atualiza sozinho.
Para forçar: `tony atualizar`.

### Desinstalar

```bash
tony desinstalar        # remove a skill das IAs e para o servidor
rm -rf ~/.tony ~/.local/bin/tony    # Linux/macOS  (Windows: apague %USERPROFILE%\.tony)
```
