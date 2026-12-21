@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title Instalacao - Clip Digital

echo ============================================================
echo   Clip Digital - Instalacao
echo ============================================================
echo.

set "PY="
py -3 --version >nul 2>nul
if not errorlevel 1 set "PY=py -3"
if defined PY goto :python_ok
python --version >nul 2>nul
if not errorlevel 1 set "PY=python"
if defined PY goto :python_ok

echo [ATENCAO] O Python 3 nao foi encontrado neste computador.
echo.
echo   1. Baixe o Python 3 em: https://www.python.org/downloads/
echo   2. Na instalacao, marque a opcao "Add python.exe to PATH".
echo   3. Depois execute este arquivo INSTALAR-WINDOWS.bat novamente.
echo.
pause
exit /b 1

:python_ok
echo [OK] Python encontrado:
%PY% --version
echo.

if exist ".env" goto :env_existe
copy ".env.example" ".env" >nul
echo [OK] Arquivo .env criado a partir do .env.example.
goto :env_fim
:env_existe
echo [OK] O arquivo .env ja existe e foi mantido (nao foi sobrescrito).
:env_fim
echo.

set "URL_LICENCA="
for /f "usebackq eol=# tokens=1,* delims==" %%A in (".env") do if /i "%%A"=="SERVIDOR_LICENCAS_URL" set "URL_LICENCA=%%B"
if defined URL_LICENCA goto :modo_licenca

rem verificacao de configuracao
if errorlevel 1 goto :chave_ok
echo [ATENCAO] Servidor Clip Digital nao configurado neste pacote.
echo Insira sua chave de licenca na tela de ativacao ao abrir o sistema.
echo.
echo.
rem nada a editar
goto :chave_fim
:modo_licenca
echo [OK] Modo licenca: este computador usa o servidor de licencas (%URL_LICENCA%).
echo      Na primeira abertura, digite o
echo      codigo de licenca na tela de ativacao.
goto :chave_fim
:chave_ok
echo [OK] Configuracao verificada.
:chave_fim
echo.

echo Deseja criar um atalho "Clip Digital" na Area de Trabalho?
choice /C SN /N /M "Criar atalho? (S = sim, N = nao): "
if errorlevel 2 goto :sem_atalho
set "ATALHO_ALVO=%~dp0ABRIR-SISTEMA.bat"
set "ATALHO_PASTA=%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$d=[Environment]::GetFolderPath('Desktop'); $w=New-Object -ComObject WScript.Shell; $a=$w.CreateShortcut((Join-Path $d 'Clip Digital.lnk')); $a.TargetPath=$env:ATALHO_ALVO; $a.WorkingDirectory=$env:ATALHO_PASTA; $a.Description='Clip Digital'; $a.Save()" >nul 2>nul
if errorlevel 1 goto :atalho_falhou
echo [OK] Atalho "Clip Digital" criado na Area de Trabalho.
goto :fim_atalho
:atalho_falhou
echo [AVISO] Nao foi possivel criar o atalho automaticamente.
echo Voce pode criar manualmente: clique com o botao direito em ABRIR-SISTEMA.bat,
echo escolha "Enviar para" e depois "Area de Trabalho (criar atalho)".
goto :fim_atalho
:sem_atalho
echo Atalho nao criado. Voce pode abrir o sistema pelo ABRIR-SISTEMA.bat.
:fim_atalho
echo.

echo Deseja ativar a verificacao de atualizacao diaria automatica (todo dia as 07:00)?
echo Obs.: a atualizacao tambem e verificada sempre que o sistema e aberto.
choice /C SN /N /M "Ativar? (S = sim, N = nao): "
if errorlevel 2 goto :sem_tarefa
schtasks /Create /F /SC DAILY /ST 07:00 /TN "ContabilidadeRemota-AtualizacaoDiaria" /TR "\"%~dp0ATUALIZAR-DIARIO.bat\"" >nul 2>nul
if errorlevel 1 goto :tarefa_falhou
echo [OK] Tarefa agendada criada: ContabilidadeRemota-AtualizacaoDiaria (diaria, 07:00).
goto :fim_tarefa
:tarefa_falhou
echo [AVISO] Nao foi possivel criar a tarefa agendada automaticamente.
echo Para criar manualmente, abra o Agendador de Tarefas do Windows e crie uma
echo tarefa diaria que execute: "%~dp0ATUALIZAR-DIARIO.bat"
goto :fim_tarefa
:sem_tarefa
echo Tarefa agendada nao criada. Para ativar depois, execute este instalador novamente
echo ou crie no Agendador de Tarefas uma tarefa diaria que execute:
echo   "%~dp0ATUALIZAR-DIARIO.bat"
:fim_tarefa
echo.

echo ============================================================
echo   Instalacao concluida!
echo   Para usar o sistema, de dois cliques em ABRIR-SISTEMA.bat
echo ============================================================
pause
exit /b 0
