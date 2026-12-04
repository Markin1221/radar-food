@echo off
rem ==========================================================================
rem  start.bat - Liga o iFood Radar (site em http://localhost:8000)
rem  Feche esta janela (ou Ctrl+C) para desligar.
rem ==========================================================================
setlocal
cd /d "%~dp0"
title iFood Radar
set PORTA=8000

rem ---------- 1. Python instalado? ----------
set PY=
where py >nul 2>&1 && set PY=py -3
if not defined PY (where python >nul 2>&1 && set PY=python)
if not defined PY (
  echo [ERRO] Python nao encontrado. Instale o Python 3.11+ e marque "Add to PATH".
  pause & exit /b 1
)

rem ---------- 2. Ambiente virtual (.venv) ----------
rem Recria se a pasta existir mas estiver quebrada (ex.: Python reinstalado)
if exist .venv if not exist .venv\Scripts\python.exe rmdir /s /q .venv
if not exist .venv (
  echo Criando ambiente Python...
  %PY% -m venv .venv || (echo [ERRO] Nao consegui criar o .venv & pause & exit /b 1)
)
set VPY=.venv\Scripts\python.exe

rem ---------- 3. Dependencias (so instala quando o requirements.txt muda) ----------
for /f %%h in ('certutil -hashfile requirements.txt MD5 ^| findstr /v ":"') do set REQ_HASH=%%h
set HASH_SALVO=
if exist .venv\req.hash set /p HASH_SALVO=<.venv\req.hash
if not "%REQ_HASH%"=="%HASH_SALVO%" (
  echo Instalando dependencias...
  %VPY% -m pip install -q --disable-pip-version-check -r requirements.txt || (echo [ERRO] Falha no pip install & pause & exit /b 1)
  >.venv\req.hash echo %REQ_HASH%
)

rem ---------- 4. .env: cria na 1a vez e acrescenta variaveis novas do .env.example ----------
if not exist .env (
  copy .env.example .env >nul
  echo Criei o .env. Preencha CENTRAL_URL e CENTRAL_TOKEN para receber alertas.
) else (
  %VPY% -c "import re;ex=open('.env.example',encoding='utf-8').read();cur=open('.env',encoding='utf-8').read();have={m.group(1) for m in re.finditer(r'^\s*([A-Z_]+)=',cur,re.M)};new=[l for l in ex.splitlines() if re.match(r'^[A-Z_]+=',l) and l.split('=')[0] not in have];new and open('.env','a',encoding='utf-8').write('\n'+'\n'.join(new)+'\n');[print('Variavel nova no .env:',l.split('=')[0]) for l in new]"
)

rem ---------- 5. Pastas usadas pelo sistema ----------
if not exist data mkdir data
if not exist tools\htmls mkdir tools\htmls

rem ---------- 6. Ja esta rodando? So abre o site ----------
netstat -ano | findstr /r /c:":%PORTA% .*LISTENING" >nul && (
  echo O Radar ja esta rodando. Abrindo o site...
  start "" http://localhost:%PORTA%
  timeout /t 2 >nul
  exit /b 0
)

rem ---------- 7. Liga o servidor e abre o site quando ele responder ----------
rem (testa a porta, nao a pagina: funciona mesmo com APP_PASSWORD)
start "" /b powershell -NoProfile -Command "for($i=0;$i -lt 30;$i++){try{(New-Object Net.Sockets.TcpClient('127.0.0.1',%PORTA%)).Close(); Start-Process http://localhost:%PORTA%; break}catch{Start-Sleep 1}}"
echo Iniciando o iFood Radar em http://localhost:%PORTA% ...
%VPY% -m uvicorn app.main:app --host 127.0.0.1 --port %PORTA%

echo.
echo O Radar foi desligado.
pause
