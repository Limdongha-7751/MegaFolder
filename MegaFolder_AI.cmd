@echo off
setlocal
cd /d "%~dp0"
title MegaFolder AI
set "PYTHONDONTWRITEBYTECODE=1"
py -3.12 -c "import sqlite3" >nul 2>&1
if not errorlevel 1 goto launcher
python -c "import sys,sqlite3; sys.exit(sys.version_info < (3,12))" >nul 2>&1
if not errorlevel 1 goto python
echo Python 3.12 or newer is required. See README.md.
pause
exit /b 1
:launcher
py -3.12 -B -X utf8 app.py %*
goto finish
:python
python -B -X utf8 app.py %*
:finish
if errorlevel 1 pause
endlocal
