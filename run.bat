@echo off
setlocal EnableExtensions
title PC as Radiator
cd /d "%~dp0"

if /i "%~1"=="--elevated" goto run

rem --- administrator rights are needed for the CPU power limit and fan control ---
fltmc >nul 2>&1
if not errorlevel 1 goto run

echo Requesting administrator rights...
powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -FilePath '%~f0' -WorkingDirectory '%~dp0' -ArgumentList '--elevated' -Verb RunAs"
if errorlevel 1 goto noadmin
exit /b 0

:noadmin
echo.
echo [!] Administrator rights were not granted.
echo     Heating will be weak: the CPU power limit cannot be raised and fans
echo     may not be controlled. Close this window, run the file again and
echo     click "Yes" in the UAC prompt.
echo.

:run
if not exist "%~dp0main.py" goto nomain

rem --- find Python 3.9+ with tkinter: known paths, then the launcher, then PATH ---
set "PY="
call :check_path "%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
call :check_path "%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
call :check_path "%LOCALAPPDATA%\Programs\Python\Python310\python.exe"
call :check_path "C:\Program Files\Python312\python.exe"
call :check_path "C:\Program Files\Python311\python.exe"
call :check_path "C:\Program Files\Python310\python.exe"
call :check_path "C:\Python312\python.exe"
call :check_path "C:\Python311\python.exe"
call :check_path "C:\Python310\python.exe"
call :check_cmd "py -3.12"
call :check_cmd "py -3"
call :check_cmd "python"

if not defined PY goto nopython

echo Starting: %PY% main.py
%PY% main.py
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" goto failed
exit /b 0

rem ---------------------------------------------------------------- helpers
:check_path
if defined PY exit /b
if not exist "%~1" exit /b
"%~1" -c "import sys, tkinter; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>&1
if errorlevel 1 exit /b
set PY="%~1"
exit /b

:check_cmd
if defined PY exit /b
%~1 -c "import sys, tkinter; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>&1
if errorlevel 1 exit /b
set "PY=%~1"
exit /b

rem ------------------------------------------------------------------ errors
:nopython
echo.
echo [Error] Python 3.9+ with tkinter was not found.
echo Install Python 3.10+ from python.org:
echo   - tick "Add Python to PATH"
echo   - keep the "tcl/tk and IDLE" component enabled
echo Then run this file again.
pause
exit /b 1

:nomain
echo.
echo [Error] main.py was not found next to this file.
echo Extract the whole project and run this file from its folder.
pause
exit /b 1

:failed
echo.
echo The program exited with code %RC%.
echo Log: %APPDATA%\PC as Radiator\radiator.log
pause
exit /b %RC%
