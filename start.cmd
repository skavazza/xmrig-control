@echo off
setlocal
cd /d "%~dp0"

rem Threads: usa o valor salvo pelo XMRig Control (xmrig_control.json) somente se ele
rem foi gerado NESTE computador. Em outro PC, deixa o XMRig escolher (auto).
rem Motivo: neste tipo de CPU o XMRig ignora mais de 2 threads pelo config; so o --threads vale.
set "SETTINGS=%~dp0xmrig_control.json"
set "T="
set "XARGS="
if exist "%SETTINGS%" (
    findstr /i /c:"\"hostname\": \"%COMPUTERNAME%\"" "%SETTINGS%" >nul && (
        for /f "tokens=2 delims=:, " %%a in ('findstr /c:"\"threads\"" "%SETTINGS%"') do set "T=%%~a"
    )
)
if defined T if /i not "%T%"=="auto" set "XARGS=--threads=%T%"

rem "start.cmd dry" mostra o comando sem executar
if /i "%~1"=="dry" (
    echo xmrig.exe %XARGS%
    exit /b 0
)

if defined XARGS (echo Iniciando XMRig com %XARGS%) else (echo Iniciando XMRig - threads automaticas)
xmrig.exe %XARGS%
pause
