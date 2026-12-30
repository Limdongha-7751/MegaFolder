@echo off
setlocal
cd /d "%~dp0"
title MegaFolder - Existing trial report only
py -3.12 -c "import sqlite3" >nul 2>&1
if not errorlevel 1 (
  py -3.12 -B -X utf8 -m tools.receipts
) else (
  python -B -X utf8 -m tools.receipts
)
pause
endlocal
