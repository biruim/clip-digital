@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title Clip Digital

set "PY="
py -3 --version >nul 2>nul
if not errorlevel 1 set "PY=py -3"
if defined PY goto :python_ok
python --version >nul 2>nul
if not errorlevel 1 set "PY=python"
if defined PY goto :python_ok

echo [ATENCAO] O Python 3 nao foi encontrado. Execute primeiro o INSTALAR-WINDOWS.bat
echo ou instale o Python 3 em https://www.python.org/downloads/
pause
exit /b 1

:python_ok
echo Verificando atualizacoes...
%PY% atualizador.py
echo.
echo Iniciando o sistema em http://127.0.0.1:8765 ...
%PY% app_web.py
echo.
echo O sistema foi encerrado.
pause
exit /b 0
