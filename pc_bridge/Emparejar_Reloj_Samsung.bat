@echo off
setlocal
chcp 65001 >nul

set "SCRIPT=%~dp0watch_pair_app.py"
set "PYW311=%LOCALAPPDATA%\Programs\Python\Python311\pythonw.exe"
set "PY311=%LOCALAPPDATA%\Programs\Python\Python311\python.exe"

if not exist "%SCRIPT%" (
    echo [ERROR] No se encontro "%SCRIPT%".
    pause
    exit /b 1
)

if exist "%PYW311%" (
    start "" "%PYW311%" "%SCRIPT%"
    exit /b 0
)

if exist "%PY311%" (
    start "" "%PY311%" "%SCRIPT%"
    exit /b 0
)

where pythonw >nul 2>&1
if %ERRORLEVEL%==0 (
    start "" pythonw "%SCRIPT%"
    exit /b 0
)

where python >nul 2>&1
if %ERRORLEVEL%==0 (
    start "" python "%SCRIPT%"
    exit /b 0
)

echo [ERROR] No se encontro Python 3.11 ni python/pythonw en el PATH.
pause
exit /b 1
