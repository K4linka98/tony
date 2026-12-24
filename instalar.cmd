@echo off
rem Instalador do Tony para Windows: clique duas vezes neste arquivo
rem (ou rode no PowerShell/CMD). Nao precisa ter Git nem Python instalados.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1"
echo.
pause
