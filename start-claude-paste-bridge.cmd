@echo off
rem Starts the Claude bridge for PowerToys Advanced Paste in the background (no console window).
rem Extra arguments are passed through, e.g.:  start-claude-paste-bridge.cmd --default-model sonnet
rem Log: %TEMP%\claude-paste-bridge\bridge.log
where pythonw >nul 2>nul
if %errorlevel%==0 (
  start "" pythonw "%~dp0claude_paste_bridge.py" %*
  goto :eof
)
where pyw >nul 2>nul
if %errorlevel%==0 (
  start "" pyw -3 "%~dp0claude_paste_bridge.py" %*
  goto :eof
)
echo Python was not found. Install Python 3.10+ from https://www.python.org/downloads/
exit /b 1
