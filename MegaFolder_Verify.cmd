@echo off
setlocal
cd /d "%~dp0"
title MegaFolder - Auth only
py -3.12 -c "import sqlite3" >nul 2>&1
if not errorlevel 1 (
  py -3.12 -B -X utf8 MegaFolder_Check.py
) else (
  python -B -X utf8 MegaFolder_Check.py
)
pause
endlocal
