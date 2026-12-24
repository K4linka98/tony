# Tony 🤖 — sua IA mexendo no seu computador

O **Tony** dá às IAs (Claude Code, Codex/ChatGPT, Kimi, Gemini) o poder de **fazer coisas no seu PC**.
Você pede em português, a IA pensa e o Tony executa: abre sites e programas, pesquisa, clica, digita,
lê a tela, organiza arquivos, resolve problemas de rede e até joga.

![Demonstração: a IA clica em botões pelo nome, escreve e fecha o editor](docs/demo.gif)

```bash
tony "abre o youtube e toca lofi"
tony "busca notebook gamer no mercado livre e depois clica no primeiro resultado"
tony "agentes: pesquisa python asyncio"
```

Feito para **Linux, Windows e macOS** (usado no dia a dia no Linux, testado no Windows; no macOS ainda faltam
testes manuais). Gratuito e de código aberto. Página do projeto: https://K4linka98.github.io/tony

## 📖 Guia

1. [O que o Tony faz](#1-o-que-o-tony-faz)
2. [O que o Tony tem](#2-o-que-o-tony-tem)
3. [Como funciona](#3-como-funciona)
4. [A equipe de agentes](#4-a-equipe-de-agentes)
5. [Como instalar](#5-como-instalar)
6. [Como usar](#6-como-usar)
7. [Privacidade e segurança](#7-privacidade-e-segurança)
8. [Limites: o que ele não faz](#8-limites-o-que-ele-não-faz)

Referência: [frases](#️-o-que-o-tony-entende) · [modos de uso](#-modos-de-uso) · [configuração](#️-configuração-variáveis-de-ambiente) ·
[problemas comuns](#-problemas-comuns) · [desenvolvimento](#️-desenvolvimento)

---

## 1. O que o Tony faz

- **Navegador:** abre sites, pesquisa, clica, preenche formulários, baixa arquivos, salva páginas em PDF.
- **Programas:** abre, foca e fecha janelas, digita, aperta atalhos, controla o volume.
- **Tela:** tira prints para a IA olhar, lê textos (OCR) e clica em um botão pelo nome.
- **Arquivos:** procura no PC todo, copia, move, renomeia, compacta e mostra o que ocupa espaço.
- **Internet:** testa a velocidade, descobre por que um site não abre e conserta o DNS (com a sua permissão).
- **Jogos:** anda, pula, minera e constrói no Minecraft; também tem perfil para Terraria.
- **Trabalho em equipe:** 14 agentes que programam, pesquisam, testam, corrigem e limpam.

## 2. O que o Tony tem

| Parte | Para quê |
|---|---|
| **Comando `tony`** | entende frases em português, sem precisar decorar comandos |
| **Skill** | ensina a sua IA a usar o Tony sozinha, instalada automaticamente |
| **Equipe de agentes** | 7 duplas que debatem antes de entregar |
| **Tony Vision & Action (MCP)** | 22 ferramentas de visão, mouse e teclado para a IA |
| **Memória de lições** | guarda no seu PC os passos que deram certo, para reaproveitar |
| **Diagnóstico** | `tony doctor` acha o que falta e `tony doctor --fix` corrige |
| **Atualização automática** | confere o GitHub uma vez por dia |

## 3. Como funciona

```
Você pede  →  a IA planeja  →  o Tony executa no PC  →  a IA confere o resultado  →  você recebe a resposta
```

**Quem pensa é a IA; o Tony é as mãos e os olhos.** Ele transforma a frase em ações, executa uma por vez e
responde se deu certo. Se algo falha, a resposta traz uma dica (`hint`) para a IA se corrigir.
O navegador do Tony usa um perfil próprio, separado do seu.

## 4. A equipe de agentes

São **14 agentes, 2 para cada função**. Ficam dormindo e só acordam quando você pede:

| Função | Dupla | Exemplo |
|---|---|---|
| Programar | Construtor · Arquiteto | `tony "agentes: programa um script que renomeia fotos"` |
| Pesquisar, baixar, instalar | Explorador · Bibliotecário | `tony "agentes: instala o vlc"` |
| Revisar e testar | Testador · Revisor | `tony "agentes: revisa a pasta ~/projetos/app"` |
| Achar e corrigir erros | Diagnosticador · Verificador | `tony "agentes: corrige os erros na pasta ~/projetos/app"` |
| Ler os logs | Leitor do Tony · Leitor do sistema | `tony "agentes: vê os logs"` |
| Limpar o lixo | Faxineiro · Fiscal | `tony "agentes: limpa o lixo da pasta ~/projetos/app"` |
| Controlar o PC | Lado direito · Lado esquerdo | `tony "agentes: abre o youtube"` |

**Eles debatem:** cada um faz a sua proposta, critica a do colega, e a melhor é escolhida (ou as duas são unidas).
Na limpeza, o Fiscal veta o que não for cache, print ou temporário do Tony. No controle do PC, o Lado esquerdo
confere o plano e veta comandos perigosos que reconhece.

**Gastam poucos tokens**, porque são programas em Python, não IAs: só o resumo volta para a sua IA.
Por isso há um limite: para **escrever código sozinhos**, precisam de um modelo local no
[Ollama](https://ollama.com) que caiba na memória. Sem ele, preparam o projeto, a sua IA escreve o código e eles revisam.

Um pedido pode acordar várias duplas: `tony "agentes: programa um jogo da velha e depois testa"`.
Para ver ou desligar: `tony "agentes"` · `tony "desliga os agentes"` · `tony "desliga os agentes de limpeza"`.

## 5. Como instalar

**Precisa de:** internet e uma IA que rode comandos no PC (veja [quais funcionam](#em-quais-ias-funciona)).
Não precisa ter Git nem Python: o que faltar é baixado só para o Tony.

**Jeito mais fácil:** abra o **[INSTALAR_NA_IA.md](INSTALAR_NA_IA.md)**, copie o bloco de texto e cole na sua IA.

**Ou instale você mesmo:**

| Sistema | Comando |
|---|---|
| Linux / macOS (terminal) | `curl -fsSL https://raw.githubusercontent.com/K4linka98/tony/main/install.sh \| bash` |
| Windows (PowerShell) | `irm https://raw.githubusercontent.com/K4linka98/tony/main/install.ps1 \| iex` |

**Sem terminal, no Windows:** clique em **Code → Download ZIP** aqui no GitHub, extraia e dê dois cliques em `instalar.cmd`.

Depois, **abra um terminal novo, reinicie a sua IA** e confira:

```bash
tony doctor
tony "abre o google"
```

O instalador coloca tudo em `~/.tony`, instala o navegador Chromium, cria o comando `tony`, copia a skill para
as IAs encontradas e registra o servidor MCP. Para remover, veja o fim do [INSTALAR_NA_IA.md](INSTALAR_NA_IA.md).

### Em quais IAs funciona

| IA | Como o Tony entra | Pasta da skill |
|---|---|---|
| **Claude Code** | Skill (automático) e/ou MCP | `~/.claude/skills/tony/` |
| **Codex** (ChatGPT/GPT) | Skill (automático) e/ou MCP | `~/.codex/skills/tony/` e `~/.agents/skills/tony/` |
| **Kimi Code CLI** (Kimi K2/K3) | Skill (automático) e/ou MCP | `~/.kimi-code/skills/tony/`, `~/.kimi/skills/tony/`, `~/.agents/skills/tony/` |
| **Gemini CLI** | Skill (automático) e/ou MCP | `~/.gemini/skills/tony/`, `~/.agents/skills/tony/` |
| **Claude Desktop** e outros apps com MCP | MCP | — |
| Qualquer agente que rode comandos | lendo `~/.tony/app/skill/SKILL.md` | — |

> O chat comum no navegador (chatgpt.com, kimi.com, claude.ai) **não** roda programas no seu PC,
> então não consegue usar o Tony. Use os apps/CLIs acima.

## 6. Como usar

**Pela IA (recomendado):** fale normalmente. A skill já ensina a IA a chamar o Tony.

> *"Abre o YouTube e toca uma música do Coldplay."*
> *"Procura o arquivo relatorio no meu PC e copia para a pasta Documentos."*
> *"Usa os agentes do Tony para revisar a pasta do meu projeto."*

Se ela não usar sozinha, diga: *"use o Tony para isso"*.

**Direto no terminal:** `tony "frase"`. Três dicas:
- comece com um **verbo**: `abre`, `busca`, `clica`, `lê`, `procura`;
- junte passos com `e` ou `depois`: `tony "abre o google e pesquisa receita de bolo"`;
- use **aspas** para texto exato: `tony 'digita "olá" no campo busca'`.

Deu errado? `tony erros` mostra o motivo e a dica. `tony ajuda` mostra mais exemplos.

## 7. Privacidade e segurança

- **O Tony roda no seu PC** e não tem servidor próprio. Mas a **IA que você usa recebe** o que ele lê para ela:
  textos, resultados e prints. Feche o que for privado antes de pedir algo com a tela.
- **Senhas:** em logins, o Tony abre a página e **você** digita.
- **Administrador:** ações que pedem essa permissão só rodam com o seu "Sim".
- **Arquivos apagados** com a frase `apaga` vão para a lixeira.
- **Acompanhe:** ele controla mouse e teclado de verdade. Fique por perto, principalmente nas primeiras vezes.

## 8. Limites: o que ele não faz

- Não funciona no chat comum do navegador (chatgpt.com, claude.ai, kimi.com, gemini.google.com).
- Não resolve captcha nem burla bloqueios de rede.
- A leitura de tela (OCR) pode errar letras, principalmente em jogos e fontes enfeitadas.
- No Linux com Wayland, mouse e teclado fora do navegador podem precisar de um passo extra: `tony doctor` explica.

---

## 🔄 Atualização automática

Uma vez por dia, em segundo plano, o Tony confere este repositório e baixa a versão nova, com ou sem Git
instalado. Vale também para quem instalou de um ZIP ou pendrive.

- Forçar agora: `tony atualizar` · Só verificar: `tony atualizar --checar`
- Desligar: variável de ambiente `TONY_AUTO_UPDATE=0`
- Se as dependências mudarem (`pyproject.toml`), elas são reinstaladas; a skill é recopiada para as IAs.

---

## 🗣️ O que o Tony entende

Frases começando com um **verbo**; vários passos unidos com `e`, `depois`, `em seguida` ou `;`.
Use **aspas** para texto exato. Lista completa na skill: [skill/SKILL.md](skill/SKILL.md).

| Área | Exemplos |
|---|---|
| Sites | `abre o youtube` · `vai para g1.globo.com` |
| Busca | `busca tênis no mercado livre` · `pesquisa receita de bolo` · `procura X no github/amazon/shopee/wikipedia` |
| Vídeo/música | `toca lofi no youtube` · `coloca uma música do Coldplay` |
| Clique | `clica no primeiro resultado` · `clica no botão Comprar` · `clica em "#id"` |
| Digitação | `digita "olá" no campo busca e aperta enter` · `preenche o campo email com a@b.com` |
| Leitura | `lê a tela` · `mostra os links` · `lê os formulários` · `faz ocr` |
| Desktop | `abre o vscode` · `abre o terminal` · `aperta ctrl+c no desktop` · `foca a janela Firefox` |
| Web extra | `baixa https://site.com/a.pdf` · `salva a página em pdf` · `seleciona Brasil no campo País` · `envia o arquivo ~/foto.jpg` · `vai para a aba 2` |
| Jogos | `joga minecraft` · `anda pra frente 3 segundos` · `pula` · `minera 4 segundos` · `olha pra direita` · `seleciona o slot 2` (só com o jogo na frente) |
| Aprender o PC | `tony aprender` — programas, jogos e teclas dos jogos em `~/.tony/conhecimento.json` |
| Arquivos | `cria o arquivo "a.txt" com "oi"` · `lê o arquivo a.txt` · `lista os arquivos da pasta ~/Downloads` |
| Arquivos no PC todo | `procura o arquivo relatorio no pc todo` · `procura o texto "senha" na pasta documentos` · `copia/move/renomeia …` · `apaga x.txt` (lixeira) · `compacta/descompacta …` · `quanto espaço tem no disco` · `mostra os maiores arquivos` |
| Rede | `a internet está funcionando?` · `qual é o meu ip` · `testa a velocidade da internet` · `testa a velocidade no site` (fast.com) · `pinga google.com` · `o site X está no ar?` · `lista as redes wifi` · `quais dispositivos estão na rede` · `mostra as portas abertas` |
| Boost de rede | `diagnostica a rede` · `ativa o boost de rede` (pergunta Cabo/Wi-Fi) · `reverter boost de rede` · `acelera os downloads` · `reverte a aceleração dos downloads` |
| Internet não funciona | `a internet não funciona nessa rede` · `o site meucurso.com.br não abre` · `não entra no claude` (diagnóstico, só leitura) · `faz login no wifi` (rede com página de login: abre o login e espera liberar) · `conserta a internet` (1 "Sim": DNS que se adapta a qualquer rede) · `desfaz o conserto da rede` |
| Equipe de agentes | `agentes: pesquisa python asyncio` · `agentes: revisa a pasta ~/app` · `agentes: vê os logs` (14 agentes, 2 por função; dormem até você pedir) |
| Terminal | `executa "git status"` |

A resposta é sempre **JSON** (`ok`, `steps`, `result`). Em caso de erro vem um **`hint`** dizendo como corrigir —
a IA lê e se corrige sozinha.

---

## 🧩 Modos de uso

### 1. Comando (CLI) — o que a skill usa
```bash
tony "frase"            # executa
tony ajuda              # exemplos
tony doctor [--fix]     # diagnóstico / correção automática
tony erros [N]          # últimos erros com dica de correção
tony log [N]            # últimas linhas do log
tony status | parar     # servidor em segundo plano
tony --direto "frase"   # sem servidor (o navegador fecha no fim)
tony ligar-fundo        # Tony sempre ligado com o PC + pedidos em segundo plano por padrão
tony desligar-fundo     # volta ao normal
tony --fundo "frase"    # só esta frase em segundo plano · --agora: espera o resultado
tony tarefas            # últimas tarefas em segundo plano · tony tarefa <id>: resultado de uma
```
O primeiro comando sobe um **servidor local em segundo plano** que mantém o navegador aberto entre comandos
(fecha sozinho após 30 min parado).

**Modo fundo** (`tony ligar-fundo`): o servidor vira um serviço do sistema (systemd do usuário no Linux,
LaunchAgent no macOS, pasta Inicializar no Windows), inicia com o PC e não fecha sozinho. Cada pedido
volta na hora com o id da tarefa, entra numa fila e uma notificação avisa quando termina. Leituras
(`lê a tela`, `mostra os links`…) continuam respondendo na hora, porque a IA precisa do resultado.

### 2. MCP — ferramentas nativas na IA
```bash
claude mcp add --scope user tony -- tony mcp      # Claude Code
codex mcp add tony -- tony mcp                    # Codex
```
Claude Desktop / Kimi / Gemini: adicione um servidor MCP com comando `tony` e argumento `mcp`
(no Windows use o caminho `%USERPROFILE%\.tony\bin\tony.cmd`).
Ferramentas: `tony(frase, pasta, segundo_plano)`, `tony_tarefas(id)`, `tony_erros(quantidade)`, `tony_exemplos()`.

### 2b. MCP Vision & Action — olhos, braços e memória (`tony-mcp/`)
Servidor MCP separado, em Python, que dá à IA print da tela como imagem (com grade e zoom), mouse/teclado
(`pyautogui`, ou um mouse/teclado virtual `uinput` no Wayland, com fail-safe), **clicar por texto** (`click_text`,
via OCR), botões pela acessibilidade do sistema (`list_elements`) e uma memória local de lições
(`recall_lessons`, `suggest_lesson`, `record_skill_lesson`) com privacidade (texto digitado nunca é gravado).
O instalador já instala e registra; para registrar de novo nas IAs: `tony instalar-mcp`.
Detalhes e JSON para outros clientes: [tony-mcp/README.md](tony-mcp/README.md). Para contribuir: [CONTRIBUTING.md](CONTRIBUTING.md).

### 3. API HTTP local
```bash
tony servidor --porta 8765
curl -H "Authorization: Bearer $(cat ~/.tony/token)" \
     -d '{"phrase":"abre o google"}' http://127.0.0.1:8765/run
```
Escuta só em `127.0.0.1` e exige o token de `~/.tony/token` (criado com permissão só do dono).
Rotas: `GET /status`, `POST /run {"phrase", "cwd"}`, `POST /jobs {"phrase", "cwd"}` (segundo plano),
`GET /jobs`, `GET /jobs/<id>`, `POST /shutdown`.

---

## 🔐 "Sim" em vez de senha (Linux)

Ações de administrador (boost de rede, espelhos, instalar programas) mostram uma janela **Sim/Não**.
Para não pedir senha depois do "Sim", rode **uma vez**:

```bash
tony ativar-admin      # pede a senha esta única vez
tony admin-status      # enabled: true
tony desativar-admin   # volta a pedir senha
tony ativado           # lista tudo o que o Tony mudou no sistema
tony reverter-tudo     # desfaz boost de rede, conserto da rede e modo "Sim sem senha"
```

Segurança: isso instala um ajudante fechado (`/usr/local/lib/tony/tony-admin` + `admin_dns.py`, só root escreve) que aceita
**apenas** uma lista fixa de ações com argumentos validados — nunca comandos livres. Mesmo assim, qualquer
programa rodando como seu usuário poderá pedir essas ações sem senha; ative só se aceitar isso.
Depois de uma atualização do Tony que mude o ajudante, a senha é pedida mais uma vez para reinstalá-lo.
No Windows o próprio sistema já pede só um "Sim" (UAC).

---

## ⚙️ Configuração (variáveis de ambiente)

| Variável | Padrão | Para quê |
|---|---|---|
| `TONY_HOME` | `~/.tony` | instalação, logs, token, perfil do navegador |
| `TONY_OUTPUT_DIR` | `Área de trabalho/Tony_Automation` | prints e dados extraídos |
| `TONY_HEADLESS` | `0` | `1` = navegador invisível |
| `TONY_AUTO_UPDATE` | `1` | `0` = não se atualizar sozinho |
| `TONY_SCREENSHOTS` | `0` | `1` = print automático a cada ação |
| `TONY_OLLAMA_MODEL` | automático | modelo local (Ollama) que os agentes de programação usam |
| `TONY_REPO_URL` / `TONY_BRANCH` | este repositório / `main` | fonte das atualizações |

O navegador usa um **perfil próprio** (`~/.tony/browser-profile`): logins feitos nele continuam salvos.

---

## 🩺 Problemas comuns

| Sintoma | Solução |
|---|---|
| `tony: command not found` | abra um terminal novo ou use `~/.tony/bin/tony` |
| Navegador não abre / "Executable doesn't exist" | `tony doctor --fix` (o Tony também tenta instalar sozinho) |
| Teclas/mouse fora do navegador não funcionam no **Linux Wayland** | instale o `ydotool` e ative o serviço (`tony doctor` mostra o comando) |
| Focar janelas no **KDE Wayland** | instale o `kdotool` |
| Captcha / "verificação de robô" | resolva na janela do navegador; o Tony avisa com `warning` |
| Wi-Fi conecta mas **nenhum site abre** (escola, trabalho, hotel) — nem a IA responde | no terminal: `tony "a internet não funciona nessa rede"`; se ele indicar, `tony "conserta a internet"`. Rede com página de login → `tony "faz login no wifi"` (o navegador comum não mostra o login porque os sites usam HTTPS). Site bloqueado pela rede → é regra da rede (o Tony não burla) |
| Ver o que deu errado | `tony erros` ou `~/.tony/logs/tony.log` |

---

## 🛠️ Desenvolvimento

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[all,dev]"
.venv/bin/python -m pytest
```

Estrutura:
```
tony/
  cli.py          comando `tony`
  parser.py       frase -> ações (textutil.py, sites.py ajudam)
  engine.py       executa as ações, registra erros com dica
  browser.py      Playwright (page_scripts.py = JS de leitura)
  system.py       comandos, apps, terminal, arquivos (multiplataforma)
  desktop.py      teclado/mouse/janelas/print (X11, Wayland, Windows, macOS)
  server.py       servidor HTTP local (127.0.0.1 + token) / daemon
  client.py       fala com o servidor, sobe ele se preciso
  mcp_server.py   servidor MCP
  updater.py      atualização pelo GitHub (com ou sem git)
  agents*.py      a equipe de 14 agentes
  skills.py       instala o SKILL.md nas IAs
  doctor.py       diagnóstico e correção
skill/SKILL.md    a skill (instruções para a IA)
install.sh / install.ps1 / INSTALAR_NA_IA.md
```

### Versão nova
Aumente `__version__` em `tony/__init__.py`, rode os testes e faça commit e push na `main`: os usuários recebem sozinhos.

## Licença

MIT
