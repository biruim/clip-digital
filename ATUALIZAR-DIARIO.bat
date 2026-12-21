@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PY="
where py >nul 2>nul
if not errorlevel 1 set "PY=py -3"
if defined PY goto :rodar
where python >nul 2>nul
if not errorlevel 1 set "PY=python"
:rodar
if not defined PY exit /b 0
%PY% atualizador.py
exit /b 0
