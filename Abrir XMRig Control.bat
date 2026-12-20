@echo off
setlocal
title XMRig Control
cd /d "%~dp0"

set "SCRIPT=%~dp0xmrig_config_gui.py"
if not exist "%SCRIPT%" (
    echo [ERRO] xmrig_config_gui.py nao encontrado em "%~dp0".
    pause
    exit /b 1
)

rem --- Escolhe o interpretador: py launcher primeiro, depois python do PATH ---
set "PY="
set "PYW="
where py >nul 2>&1 && (set "PY=py -3" & set "PYW=pyw -3")
if not defined PY (
    where python >nul 2>&1 && (set "PY=python" & set "PYW=pythonw")
)
if not defined PY (
    echo [ERRO] Python nao encontrado.
    echo Instale em https://www.python.org/downloads/ marcando "Add python.exe to PATH".
    pause
    exit /b 1
)

rem --- Confere se o Tkinter esta disponivel ---
%PY% -c "import tkinter" >nul 2>&1
if errorlevel 1 (
    echo [ERRO] O Python encontrado nao tem Tkinter.
    echo Reinstale o Python marcando a opcao "tcl/tk and IDLE".
    pause
    exit /b 1
)

rem --- Modo debug: "Abrir XMRig Control.bat" debug  -> roda com console visivel ---
if /i "%~1"=="debug" (
    %PY% "%SCRIPT%"
    pause
    exit /b
)

rem --- Abre sem janela de console ---
start "" %PYW% "%SCRIPT%"
exit /b 0
