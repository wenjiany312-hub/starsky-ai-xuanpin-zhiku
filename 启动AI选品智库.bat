@echo off
cd /d "%~dp0"
set "PY=%~dp0backend\.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
if not exist "%~dp0data_storage\1688_mcp\.installed.json" if exist "%~dp0安装1688本地MCP.bat" echo [提示] 1688 本地抓取尚未安装，可双击「安装1688本地MCP.bat」自动检查并安装。
"%PY%" desktop_launcher.py
if errorlevel 1 (
  echo.
  pause
)
