@echo off
rem Prueba de voz del Explorador de graficas: dice 4 frases numeradas.
cd /d "%~dp0"
title Prueba de voz del Explorador de graficas
set "PY="
py -3 -c "import sys" >NUL 2>NUL && set "PY=py -3"
if not defined PY python -c "import sys" >NUL 2>NUL && set "PY=python"
if not defined PY (echo No se encontro Python.& pause & exit /b 1)
%PY% "%~dp0probar_voz.py"
echo.
pause
