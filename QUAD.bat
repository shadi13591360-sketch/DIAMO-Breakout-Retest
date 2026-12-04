@echo off
rem QUAD Backtest launcher: double-click, or drop a candle file (CSV/TXT) on this file.
cd /d "%~dp0"
set "PYW="
where pyw >nul 2>nul && set "PYW=pyw"
if not defined PYW where pythonw >nul 2>nul && set "PYW=pythonw"
if not defined PYW (
  echo Python was not found on this computer.
  echo Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH" in the installer.
  echo Then run this file again.
  pause
  exit /b 1
)
start "" %PYW% "%~dp0QUAD_gui.py" "%~1"
