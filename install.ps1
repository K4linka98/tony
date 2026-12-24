# Instalador do Tony - Windows (PowerShell 5+). MANTENHA SEM ACENTOS: o PowerShell 5 le este arquivo como ANSI.
#   irm https://raw.githubusercontent.com/K4linka98/tony/main/install.ps1 | iex
#   ou, de uma copia/pendrive: clique duas vezes em instalar.cmd
#   (ou no PowerShell: powershell -ExecutionPolicy Bypass -File .\install.ps1)
# Nao precisa ter Git nem Python: o que faltar e baixado so para o Tony.
# Rodar de novo atualiza a instalacao. Variaveis opcionais: TONY_HOME, TONY_REPO_URL, TONY_BRANCH.
$ErrorActionPreference = 'Stop'

$RepoUrl  = if ($env:TONY_REPO_URL) { $env:TONY_REPO_URL } else { 'https://github.com/K4linka98/tony.git' }
$Branch   = if ($env:TONY_BRANCH) { $env:TONY_BRANCH } else { 'main' }
$TonyHome = if ($env:TONY_HOME) { $env:TONY_HOME } else { Join-Path $HOME '.tony' }
$App  = Join-Path $TonyHome 'app'
$Venv = Join-Path $TonyHome 'venv'
$Bin  = Join-Path $TonyHome 'bin'
$VenvPy = Join-Path $Venv 'Scripts\python.exe'

function Say($m)  { Write-Host "[tony] $m" -ForegroundColor Cyan }
function Warn($m) { Write-Host "[tony] aviso: $m" -ForegroundColor Yellow }
function Die($m)  { Write-Host "[tony] ERRO: $m" -ForegroundColor Red; exit 1 }
function Refresh-Path {
  $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
}

# Downloads: sem barra de progresso (deixa o PowerShell 5 muito lento) e com TLS 1.2.
$ProgressPreference = 'SilentlyContinue'
try { [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12 } catch { }
function Fetch($url, $dest) { Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $dest }

# Python portatil (python-build-standalone) baixado quando o PC nao tem Python 3.10+.
$PbsTag = '20261215'
$PbsPy  = '3.12.16'
$PortablePy = Join-Path $TonyHome 'python\python.exe'

# Pasta de onde o script esta rodando (vazia quando veio por "irm ... | iex").
$SrcDir = ''
if ($PSScriptRoot -and (Test-Path (Join-Path $PSScriptRoot 'tony\__init__.py'))) { $SrcDir = $PSScriptRoot }

New-Item -ItemType Directory -Force -Path $TonyHome, $Bin | Out-Null

# ---------------------------------------------------------------- Python >= 3.10 (do sistema ou portatil)
function Find-Python {
  foreach ($cand in @(@($PortablePy), @('py', '-3'), @('python'), @('python3'))) {
    if (-not (Get-Command $cand[0] -ErrorAction SilentlyContinue)) { continue }
    try {
      $testArgs = @($cand | Select-Object -Skip 1) + @('-c', 'import sys, venv, ensurepip; print(sys.version_info >= (3, 10))')
      $ok = & $cand[0] @testArgs 2>$null
      if ($ok -eq 'True') { return ,$cand }
    } catch { }
  }
  return $null
}
$Py = Find-Python
if (-not $Py) {
  $Triple = switch ($env:PROCESSOR_ARCHITECTURE) {
    'ARM64' { 'aarch64-pc-windows-msvc' }
    'x86'   { 'i686-pc-windows-msvc' }
    default { 'x86_64-pc-windows-msvc' }
  }
  if (-not (Get-Command tar -ErrorAction SilentlyContinue)) {
    Die 'Python 3.10+ nao encontrado e este Windows nao tem o tar. Instale o Python em https://python.org e rode de novo.'
  }
  Say "Python 3.10+ nao encontrado - baixando um Python portatil so para o Tony ($PbsPy)"
  $Tgz = Join-Path $TonyHome 'python.tar.gz'
  Fetch "https://github.com/astral-sh/python-build-standalone/releases/download/$PbsTag/cpython-$PbsPy%2B$PbsTag-$Triple-install_only.tar.gz" $Tgz
  $OldPy = Join-Path $TonyHome 'python'
  if (Test-Path $OldPy) { Remove-Item -Recurse -Force $OldPy }
  tar -xzf $Tgz -C $TonyHome   # cria $TonyHome\python\
  Remove-Item -Force $Tgz
  $Py = Find-Python
  if (-not $Py) { Die 'Nao consegui preparar o Python portatil. Instale o Python em https://python.org e rode de novo.' }
}
$PyExe = $Py[0]; $PyArgs = @($Py | Select-Object -Skip 1)
Say "Usando $(& $PyExe @PyArgs --version)"

# ---------------------------------------------------------------- codigo
# 1) rodando de dentro da pasta do Tony (pendrive/copia) -> copia dali
# 2) tem git -> clona/atualiza   3) sem git -> baixa o .zip do GitHub
$HasGit = [bool](Get-Command git -ErrorAction SilentlyContinue)
if ($SrcDir -and ((Resolve-Path $SrcDir).Path -ne $App)) {
  Say "Copiando o Tony de $SrcDir"
  if (Test-Path $App) { Remove-Item -Recurse -Force $App }
  robocopy $SrcDir $App /E /NFL /NDL /NJH /NJS /NP /XF *.pyc `
    /XD .venv .git __pycache__ .pytest_cache .ruff_cache .claude .claude-flow tony_automation.egg-info | Out-Null
  if ($LASTEXITCODE -ge 8) { Die 'Falha ao copiar os arquivos do Tony.' }
  Set-Content -Path (Join-Path $App '.tony_commit') -Value 'local' -Encoding ASCII
} elseif ((Test-Path (Join-Path $App '.git')) -and $HasGit) {
  Say "Atualizando o Tony em $App"
  git -C $App pull --ff-only --quiet origin $Branch
  if ($LASTEXITCODE -ne 0) { Warn 'nao consegui atualizar (alteracoes locais?)' }
} elseif ($HasGit) {
  Say "Baixando o Tony de $RepoUrl"
  if (Test-Path $App) { Remove-Item -Recurse -Force $App }
  git clone --quiet --branch $Branch $RepoUrl $App
  if ($LASTEXITCODE -ne 0) { Die 'Falha ao baixar o repositorio.' }
} else {
  $Slug = ($RepoUrl -replace '^https?://github\.com/', '' -replace '\.git$', '').TrimEnd('/')
  Say "Baixando o Tony (sem git) de github.com/$Slug"
  $Tmp = Join-Path ([IO.Path]::GetTempPath()) ("tony-" + [guid]::NewGuid())
  New-Item -ItemType Directory -Force -Path $Tmp | Out-Null
  $Zip = Join-Path $Tmp 'tony.zip'
  Fetch "https://codeload.github.com/$Slug/zip/refs/heads/$Branch" $Zip
  Expand-Archive -Path $Zip -DestinationPath $Tmp -Force
  $Top = Get-ChildItem -Path $Tmp -Directory | Select-Object -First 1
  if (Test-Path $App) { Remove-Item -Recurse -Force $App }
  Move-Item -Path $Top.FullName -Destination $App
  Remove-Item -Recurse -Force $Tmp
  Set-Content -Path (Join-Path $App '.tony_commit') -Value 'zip' -Encoding ASCII
}

# ---------------------------------------------------------------- ambiente Python isolado
if (-not (Test-Path $VenvPy)) {
  Say "Criando ambiente Python em $Venv"
  & $PyExe @PyArgs -m venv $Venv
}
Say 'Instalando dependencias (pode levar alguns minutos)'
& $VenvPy -m pip install --quiet --upgrade pip
& $VenvPy -m pip install --quiet -e "$($App)[all]"
if ($LASTEXITCODE -ne 0) { Die 'Falha ao instalar dependencias.' }
Say 'Instalando o Tony Vision & Action (servidor MCP: visao, mouse/teclado e licoes)'
& $VenvPy -m pip install --quiet -e "$(Join-Path $App 'tony-mcp')[ocr]"
if ($LASTEXITCODE -ne 0) { Warn "falha ao instalar o tony-mcp; o comando 'tony' continua funcionando" }
Say 'Instalando o navegador Chromium do Playwright'
& $VenvPy -m playwright install chromium
if ($LASTEXITCODE -ne 0) { Warn 'falha ao baixar o Chromium; depois rode: tony doctor --fix' }

# ---------------------------------------------------------------- comando `tony`
$Cmd = Join-Path $Bin 'tony.cmd'
Set-Content -Path $Cmd -Encoding ASCII -Value "@echo off`r`n`"%~dp0..\venv\Scripts\python.exe`" -I -m tony %*"
$UserPath = [Environment]::GetEnvironmentVariable('Path', 'User')
if (-not $UserPath) { $UserPath = '' }
if (($UserPath -split ';') -notcontains $Bin) {
  [Environment]::SetEnvironmentVariable('Path', ($UserPath.TrimEnd(';') + ';' + $Bin).TrimStart(';'), 'User')
  Warn 'abra um terminal novo para o comando "tony" funcionar'
}
$env:Path = "$env:Path;$Bin"

# ---------------------------------------------------------------- skill nas IAs
Say 'Instalando a skill nas IAs encontradas'
& $Cmd instalar-skill | Out-Null
Say 'Registrando o servidor MCP tony-vision nas IAs encontradas'
& $Cmd instalar-mcp | Out-Null
if ($LASTEXITCODE -ne 0) { Warn "nao registrei o tony-mcp em todas as IAs; rode: tony instalar-mcp" }
& $Cmd doctor | Out-Null
if ($LASTEXITCODE -eq 0) { Say 'Tudo certo!' } else { Warn "ha itens pendentes - rode 'tony doctor'" }

Write-Host ''
Write-Host '  Tony instalado!' -ForegroundColor Green
Write-Host '     Teste:       tony "abre o google"'
Write-Host '     Ajuda:       tony ajuda'
Write-Host '     Diagnostico: tony doctor'
Write-Host '     Atualiza sozinho pelo GitHub (ou: tony atualizar)'
Write-Host ''
