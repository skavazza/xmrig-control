@echo off
rem Cria/recria os atalhos para ESTE computador (rode depois de copiar a pasta para outro PC).
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\criar_atalhos.ps1" %*
if errorlevel 1 (
    echo.
    echo [ERRO] Nao foi possivel criar os atalhos.
) else (
    echo.
    echo Atalhos prontos.
)
pause
