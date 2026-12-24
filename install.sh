#!/usr/bin/env bash
# Instalador do Tony — Linux e macOS.
#   curl -fsSL https://raw.githubusercontent.com/K4linka98/tony/main/install.sh | bash
#   ou, de uma cópia/pendrive:  bash install.sh
# Não precisa ter git nem Python: o que faltar é baixado só para o Tony.
# Rodar de novo atualiza a instalação. Variáveis opcionais:
#   TONY_HOME (padrão ~/.tony), TONY_REPO_URL, TONY_BRANCH (padrão main)
set -euo pipefail

REPO_URL="${TONY_REPO_URL:-https://github.com/K4linka98/tony.git}"
BRANCH="${TONY_BRANCH:-main}"
TONY_HOME="${TONY_HOME:-$HOME/.tony}"
APP="$TONY_HOME/app"
VENV="$TONY_HOME/venv"
BIN="$TONY_HOME/bin"

say()  { printf '\033[1;36m[tony]\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[tony] aviso:\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31m[tony] ERRO:\033[0m %s\n' "$*" >&2; exit 1; }

hint_install() {
  if command -v pacman >/dev/null; then echo "sudo pacman -S --needed $1"
  elif command -v apt >/dev/null; then echo "sudo apt install -y $2"
  elif command -v dnf >/dev/null; then echo "sudo dnf install -y $1"
  elif command -v brew >/dev/null; then echo "brew install $1"
  else echo "instale '$1' pelo gerenciador de pacotes do seu sistema"; fi
}

# Python portátil (python-build-standalone) baixado quando o PC não tem Python 3.10+.
PBS_TAG="20261215"
PBS_PY="3.12.16"

# Baixa uma URL para um arquivo com curl ou wget (um dos dois sempre existe).
fetch() {  # url destino
  if command -v curl >/dev/null; then curl -fsSL "$1" -o "$2"
  elif command -v wget >/dev/null; then wget -q "$1" -O "$2"
  else die "preciso do curl ou do wget para baixar arquivos"; fi
}

# Pasta de onde o script está rodando (vazia quando veio por "curl ... | bash").
SRC_DIR=""
if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "${BASH_SOURCE[0]}" ]; then
  SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  [ -f "$SRC_DIR/tony/__init__.py" ] || SRC_DIR=""
fi

# ---------------------------------------------------------------- Python (do sistema ou portátil)
mkdir -p "$TONY_HOME" "$BIN"
PY=""
for candidate in "$TONY_HOME/python/bin/python3" python3 python3.13 python3.12 python3.11 python3.10 python; do
  if command -v "$candidate" >/dev/null 2>&1 &&
     "$candidate" -c 'import sys, venv, ensurepip; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
    PY="$candidate"; break
  fi
done
if [ -z "$PY" ]; then
  case "$(uname -s)-$(uname -m)" in
    Linux-x86_64)  TRIPLE="x86_64-unknown-linux-gnu" ;;
    Linux-aarch64) TRIPLE="aarch64-unknown-linux-gnu" ;;
    Darwin-arm64)  TRIPLE="aarch64-apple-darwin" ;;
    Darwin-x86_64) TRIPLE="x86_64-apple-darwin" ;;
    *) die "Python 3.10+ não encontrado e não há Python portátil para $(uname -s)-$(uname -m). Rode: $(hint_install python python3-venv)" ;;
  esac
  say "Python 3.10+ não encontrado — baixando um Python portátil só para o Tony ($PBS_PY)"
  TMP_TGZ="$TONY_HOME/python.tar.gz"
  fetch "https://github.com/astral-sh/python-build-standalone/releases/download/$PBS_TAG/cpython-$PBS_PY%2B$PBS_TAG-$TRIPLE-install_only.tar.gz" "$TMP_TGZ"
  rm -rf "$TONY_HOME/python"
  tar -xzf "$TMP_TGZ" -C "$TONY_HOME"   # cria $TONY_HOME/python/
  rm -f "$TMP_TGZ"
  PY="$TONY_HOME/python/bin/python3"
fi
say "Usando $("$PY" --version)"

# ---------------------------------------------------------------- código
# 1) rodando de dentro da pasta do Tony (pendrive/cópia) -> copia dali
# 2) tem git -> clona/atualiza   3) sem git -> baixa o código do GitHub (.tar.gz)
if [ -n "$SRC_DIR" ] && [ "$SRC_DIR" != "$APP" ]; then
  say "Copiando o Tony de $SRC_DIR"
  rm -rf "$APP"
  mkdir -p "$APP"
  tar -C "$SRC_DIR" --exclude=./.venv --exclude=./.git --exclude='*.egg-info' --exclude='__pycache__' \
      --exclude=.pytest_cache --exclude=.ruff_cache --exclude=./.claude --exclude=./.claude-flow -cf - . |
    tar -C "$APP" -xf -
  echo local > "$APP/.tony_commit"
elif [ -d "$APP/.git" ] && command -v git >/dev/null; then
  say "Atualizando o Tony em $APP"
  git -C "$APP" pull --ff-only --quiet origin "$BRANCH" || warn "não consegui atualizar (alterações locais?)"
elif command -v git >/dev/null; then
  say "Baixando o Tony de $REPO_URL"
  rm -rf "$APP"
  git clone --quiet --branch "$BRANCH" "$REPO_URL" "$APP"
else
  SLUG="$(printf '%s' "$REPO_URL" | sed -E 's#^https?://github\.com/##; s#\.git$##; s#/$##')"
  say "Baixando o Tony (sem git) de github.com/$SLUG"
  TMP_DIR="$(mktemp -d)"
  fetch "https://codeload.github.com/$SLUG/tar.gz/refs/heads/$BRANCH" "$TMP_DIR/tony.tar.gz"
  tar -xzf "$TMP_DIR/tony.tar.gz" -C "$TMP_DIR"
  rm -rf "$APP"
  mv "$(find "$TMP_DIR" -mindepth 1 -maxdepth 1 -type d | head -n 1)" "$APP"
  rm -rf "$TMP_DIR"
  echo zip > "$APP/.tony_commit"
fi

# ---------------------------------------------------------------- ambiente Python isolado
if [ ! -x "$VENV/bin/python" ]; then
  say "Criando ambiente Python em $VENV"
  "$PY" -m venv "$VENV"
fi
say "Instalando dependências (pode levar alguns minutos)"
"$VENV/bin/python" -m pip install --quiet --upgrade pip
"$VENV/bin/python" -m pip install --quiet -e "$APP[all]"
say "Instalando o Tony Vision & Action (servidor MCP: visão, mouse/teclado e lições)"
"$VENV/bin/python" -m pip install --quiet -e "$APP/tony-mcp[ocr]" ||
  warn "falha ao instalar o tony-mcp; o comando 'tony' continua funcionando"
say "Instalando o navegador Chromium do Playwright"
"$VENV/bin/python" -m playwright install chromium ||
  warn "falha ao baixar o Chromium; depois rode: tony doctor --fix"

# ---------------------------------------------------------------- comando `tony`
cat > "$BIN/tony" <<EOF
#!/bin/sh
exec "$VENV/bin/python" -I -m tony "\$@"
EOF
chmod +x "$BIN/tony"

mkdir -p "$HOME/.local/bin"
TARGET="$HOME/.local/bin/tony"
if [ -e "$TARGET" ] && [ "$(readlink "$TARGET" 2>/dev/null || true)" != "$BIN/tony" ]; then
  BACKUP="$TARGET.bak-$(date +%Y%m%d%H%M%S)"
  warn "já existia um 'tony' em $TARGET — guardado em $BACKUP"
  mv "$TARGET" "$BACKUP"
fi
ln -sf "$BIN/tony" "$TARGET"

add_path_line() {  # arquivo linha
  [ -f "$1" ] || return 0
  grep -qF "# tony-path" "$1" 2>/dev/null || printf '\n%s # tony-path\n' "$2" >> "$1"
}
case ":$PATH:" in
  *":$HOME/.local/bin:"*) ;;
  *)
    add_path_line "$HOME/.bashrc"  'export PATH="$HOME/.local/bin:$PATH"'
    add_path_line "$HOME/.zshrc"   'export PATH="$HOME/.local/bin:$PATH"'
    add_path_line "$HOME/.profile" 'export PATH="$HOME/.local/bin:$PATH"'
    if [ "$(uname)" = "Darwin" ]; then
      touch "$HOME/.zprofile"; add_path_line "$HOME/.zprofile" 'export PATH="$HOME/.local/bin:$PATH"'
    fi
    if command -v fish >/dev/null; then
      mkdir -p "$HOME/.config/fish/conf.d"
      echo 'fish_add_path -g $HOME/.local/bin' > "$HOME/.config/fish/conf.d/tony.fish"
    fi
    warn "abra um terminal novo para o comando 'tony' funcionar (ou use $BIN/tony)"
    ;;
esac

# ---------------------------------------------------------------- skill nas IAs
say "Instalando a skill nas IAs encontradas"
"$BIN/tony" instalar-skill || warn "não consegui instalar a skill"
say "Registrando o servidor MCP tony-vision nas IAs encontradas"
"$BIN/tony" instalar-mcp >/dev/null || warn "não registrei o tony-mcp em todas as IAs; rode: tony instalar-mcp"

say "Diagnóstico:"
if "$BIN/tony" doctor >/dev/null 2>&1; then
  say "Tudo certo!"
else
  warn "há itens pendentes — rode 'tony doctor' para ver (e 'tony doctor --fix' para corrigir)"
fi

cat <<EOF

  ✅ Tony instalado!
     Teste:       tony "abre o google"
     Ajuda:       tony ajuda
     Diagnóstico: tony doctor
     Atualiza sozinho pelo GitHub (ou: tony atualizar)

EOF
