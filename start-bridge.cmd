@echo off
rem Starts CLI Model Bridge in the background (no console window) without adding it to startup.
rem Extra arguments are passed through, e.g.:  start-bridge.cmd --default-model sonnet
rem Log: %TEMP%\cli-model-bridge\bridge.log
where pythonw >nul 2>nul
if %errorlevel%==0 (
  start "" pythonw "%~dp0cli_model_bridge.py" %*
  goto :eof
)
where pyw >nul 2>nul
if %errorlevel%==0 (
  start "" pyw -3 "%~dp0cli_model_bridge.py" %*
  goto :eof
)
echo Python was not found. Install Python 3.10+ from https://www.python.org/downloads/
exit /b 1
