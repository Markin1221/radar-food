@echo off
rem Abre o iFood para voce fazer login (so na 1a vez ou quando o login expirar).
cd /d "%~dp0"
.venv\Scripts\python -c "from tools.preco_prato import login; login()"
pause
