@echo off
setlocal
title Antigravity USB Dial Sync Bridge

set "SCRIPT=%~dp0antigravity_pad_bridge.py"
set "PY311=%LOCALAPPDATA%\Programs\Python\Python311\python.exe"

if not exist "%SCRIPT%" (
    echo [ERROR] No se encontro "%SCRIPT%".
    pause
    exit /b 1
)

if exist "%PY311%" (
    "%PY311%" "%SCRIPT%"
    exit /b %ERRORLEVEL%
)

where python >nul 2>&1
if %ERRORLEVEL%==0 (
    python "%SCRIPT%"
    exit /b %ERRORLEVEL%
)

where py >nul 2>&1
if %ERRORLEVEL%==0 (
    py -3 "%SCRIPT%"
    exit /b %ERRORLEVEL%
)

echo [ERROR] No se encontro Python 3.11 ni python/py en el PATH.
pause
exit /b 1
