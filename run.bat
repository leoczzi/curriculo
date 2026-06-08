@echo off
title Bot de Currículo
cd /d D:\sistema_envio_curriculo

:: Na primeira inicializacao, abre o browser (nao nas reinicializacoes)
set BOT_PRIMEIRO_START=1

:loop
echo.
echo [%time%] Iniciando Bot de Curriculo...
python server.py
set /a CODE=%errorlevel%

:: A partir daqui e uma reinicializacao — nao abre o browser de novo
set BOT_PRIMEIRO_START=0

if %CODE% == 42 (
    echo [%time%] Reiniciando servidor...
    goto loop
)

echo.
echo Servidor encerrado (codigo %CODE%).
pause
