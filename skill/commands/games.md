---
name: games
description: Controlar um jogo pelo Tony (Minecraft, Terraria e outros) — ver, escolher e jogar pela IA.
allowed-tools: ["Bash", "Read"]
---

# /games — jogar com o Tony

O usuário quer que você controle um jogo no computador dele usando o **Tony** (o comando de
terminal `tony`). Lembre do papel: **você é o cérebro; o Tony é as mãos e os olhos.**

Pedido do usuário: "$ARGUMENTS"

## Passo a passo

1. **Veja os jogos:** rode `tony jogos` — lista os jogos que o Tony controla, qual está na frente
   e qual foi escolhido.
2. **Escolha o jogo:**
   - Se o usuário disse qual jogo (no pedido acima), rode `tony "controla o <jogo>"`
     (ex.: `tony "controla o minecraft"`). A escolha fica valendo por padrão.
   - Se não disse, pergunte qual jogo ele quer.
3. **Abra o jogo, se preciso:** `tony "joga <jogo>"`. Espere o jogo abrir e o usuário entrar num
   mundo/partida. No Wayland/KDE, peça para o jogo ficar **em janela e "Manter acima"** (botão
   direito na barra de título → Mais ações → Manter acima); em tela cheia o print pode vir preto.
4. **Jogue com frases do Tony** (sempre com a janela do jogo na frente):
   - Andar: `tony "anda pra frente 2 segundos"` · `tony "corre pra frente 3 segundos"`
   - Câmera: `tony "olha pra direita"` · `tony "vira pra trás"`
   - Ações: `tony "pula"` · `tony "minera 3 segundos"` · `tony "ataca"` · `tony "coloca o bloco"` ·
     `tony "seleciona o slot 1"`
   - Minecraft extra: `tony "muda a camera"` · `tony "tela cheia"` · `tony "troca de mão"` ·
     `tony "pega o bloco"` · `tony "jogadores"` · `tony "abre as conquistas"` · `tony "solta tudo"`
5. **Enxergar a tela (loop de visão):** quando precisar ver o que está acontecendo, rode
   `tony "tira um print do jogo"`, **abra a imagem** (o caminho vem na resposta) com a ferramenta de
   leitura, decida o próximo passo, aja, e depois **mande apagar**: `tony "apaga o print <caminho>"`.
   Nunca acumule prints.

## Regras

- As frases de jogo só funcionam com a **janela do jogo na frente**; o Tony recusa apertar teclas em
  outro programa (é uma trava de segurança).
- Se o Tony disser que o teclado não funciona, rode `tony liberar-teclado` — desliga só a proteção
  BadUSB do antivírus, pedindo a senha do usuário (reversível com `tony bloquear-teclado`).
- Para a lista completa de ações e detalhes, veja a skill `tony` (seção de jogos).
- Responda em português.
