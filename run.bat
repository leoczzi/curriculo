@echo off
title Bot de Currículo
cd /d D:\sistema_envio_curriculo

:loop
echo.
echo [%time%] Iniciando Bot de Currículo...
python server.py
set /a CODE=%errorlevel%

if %CODE% == 42 (
    echo [%time%] Reiniciando servidor...
    goto loop
)

echo.
echo Servidor encerrado (codigo %CODE%).
pause
