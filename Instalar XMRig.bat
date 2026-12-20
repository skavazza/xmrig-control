@echo off
rem Baixa o XMRig oficial do GitHub, confere o SHA256 e instala nesta pasta.
rem Opcoes (repassadas ao script): -Version 6.27.0  -Force  -DryRun  -ZipPath "caminho\do.zip"
title Instalar XMRig
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\instalar_windows.ps1" %*
if errorlevel 1 (
    echo.
    echo [ERRO] A instalacao falhou. Veja a mensagem acima.
)
echo.
pause
