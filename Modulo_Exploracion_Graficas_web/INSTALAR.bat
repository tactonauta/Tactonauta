@echo off
rem Instalador del Explorador de graficas. Pulsa Enter sobre este archivo (o doble clic).
rem Instala lo necesario (necesita internet) y crea el acceso directo con Control+Alt+G.
setlocal
cd /d "%~dp0"
title Instalador del Explorador de graficas
echo.
echo Instalador del Explorador de graficas con textura.
echo Puede tardar varios minutos y necesita internet. No cierres esta ventana.
echo.
set "PY="
py -3 -c "import sys" >nul 2>nul && set "PY=py -3"
if not defined PY python -c "import sys" >nul 2>nul && set "PY=python"
if not defined PY goto sinpython
%PY% "%~dp0instalar.py" %*
exit /b %errorlevel%

:sinpython
echo No se encontro Python en este equipo.
powershell -NoProfile -ExecutionPolicy Bypass -Command "Add-Type -AssemblyName System.Speech; $s=New-Object System.Speech.Synthesis.SpeechSynthesizer; $s.SpeakAsync('No se encontro Python. Instala Python desde python punto org, marcando la casilla Add python punto exe to PATH, y vuelve a abrir este instalador.') | Out-Null; Add-Type -AssemblyName System.Windows.Forms; [System.Windows.Forms.MessageBox]::Show('No se encontro Python. Instala Python 3.12 o posterior (64 bits) desde python.org marcando la casilla Add python.exe to PATH, y vuelve a abrir INSTALAR.bat.', 'Explorador de graficas') | Out-Null"
exit /b 1
