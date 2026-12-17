<#
.SYNOPSIS
  Starts CLI Model Bridge and makes it start at every Windows login.

.DESCRIPTION
  Adds a "CLI Model Bridge" shortcut to your Startup folder that runs cli_model_bridge.py with
  pythonw (no window), then (re)starts the bridge through Explorer so it does not depend on this
  terminal. Run it again any time to restart the bridge, for example after updating the files.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\install-startup.ps1
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\install-startup.ps1 -DefaultModel sonnet -Port 11436
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\install-startup.ps1 -Remove
#>
param(
    [switch]$Remove,
    [int]$Port = 11435,
    [string]$DefaultModel = 'haiku'
)
$ErrorActionPreference = 'Stop'

$script  = Join-Path $PSScriptRoot 'cli_model_bridge.py'
$startup = [Environment]::GetFolderPath('Startup')
$lnk     = Join-Path $startup 'CLI Model Bridge.lnk'
$oldLnk  = Join-Path $startup 'Claude Paste Bridge.lnk'   # name used by v1.1.0
$log     = Join-Path $env:TEMP 'cli-model-bridge\bridge.log'

function Get-BridgeProcess {
    Get-CimInstance Win32_Process -Filter "Name LIKE 'python%' OR Name LIKE 'pyw%' OR Name LIKE 'py.exe'" |
        Where-Object { $_.CommandLine -like '*cli_model_bridge.py*' -or $_.CommandLine -like '*claude_paste_bridge.py*' }
}

function Stop-Bridge {
    Get-BridgeProcess | ForEach-Object {
        Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
        Write-Host "Stopped bridge (pid $($_.ProcessId))."
    }
}

function Find-Pythonw {
    # A real python.exe on PATH (skipping the Microsoft Store alias in WindowsApps) ...
    $python = Get-Command python -All -ErrorAction SilentlyContinue |
        Where-Object { $_.Source -notlike '*\WindowsApps\*' } | Select-Object -First 1
    if ($python) {
        $candidate = Join-Path (Split-Path $python.Source) 'pythonw.exe'
        if (Test-Path $candidate) { return $candidate }
    }
    # ... or the Python launcher (py.exe), which knows where Python is installed.
    if (Get-Command py -ErrorAction SilentlyContinue) {
        $exe = & py -3 -c "import sys; print(sys.executable)" 2>$null
        if ($exe) {
            $candidate = Join-Path (Split-Path $exe) 'pythonw.exe'
            if (Test-Path $candidate) { return $candidate }
        }
    }
    throw 'Python 3.10 or newer was not found. Install it from https://www.python.org/downloads/ and run this again.'
}

if ($Remove) {
    Stop-Bridge
    foreach ($l in @($lnk, $oldLnk)) {
        if (Test-Path $l) { Remove-Item $l; Write-Host "Removed $l" }
    }
    return
}

if (-not (Test-Path $script)) { throw "cli_model_bridge.py not found next to this script ($PSScriptRoot)." }
if (-not (Get-Command claude -ErrorAction SilentlyContinue) -and -not (Test-Path "$env:USERPROFILE\.local\bin\claude.exe")) {
    Write-Warning 'The Claude Code CLI (claude) was not found. Install it and log in first: https://code.claude.com/docs/en/setup'
}

$pyw = Find-Pythonw
$shell = New-Object -ComObject WScript.Shell
$s = $shell.CreateShortcut($lnk)
$s.TargetPath       = $pyw
$s.Arguments        = "`"$script`" --port $Port --default-model $DefaultModel"
$s.WorkingDirectory = $PSScriptRoot
$s.Description      = 'CLI Model Bridge: local Ollama/OpenAI-compatible API that runs Claude Code (claude -p)'
$s.Save()
if (Test-Path $oldLnk) { Remove-Item $oldLnk; Write-Host "Removed old shortcut: $oldLnk" }
Write-Host "Startup shortcut: $lnk"
Write-Host "  -> $pyw $($s.Arguments)"

Stop-Bridge
$busy = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if ($busy) {
    $owner = (Get-Process -Id $busy[0].OwningProcess -ErrorAction SilentlyContinue).ProcessName
    throw "Port $Port is already used by '$owner'. Pick another one with -Port and use it in your apps."
}

# Launched by Explorer, so the bridge is not a child of this terminal and keeps running when it closes.
Start-Process explorer.exe -ArgumentList "`"$lnk`""

$ok = $false
for ($i = 0; $i -lt 30 -and -not $ok; $i++) {
    Start-Sleep -Milliseconds 500
    try { $null = Invoke-RestMethod "http://127.0.0.1:$Port/api/version" -TimeoutSec 5; $ok = $true } catch { }
}
if ($ok) {
    $p = Get-BridgeProcess | Select-Object -First 1
    Write-Host ''
    Write-Host "CLI Model Bridge is running (pid $($p.ProcessId))."
    Write-Host "  Ollama apps:  http://localhost:$Port         model: haiku, sonnet, opus or fable"
    Write-Host "  OpenAI apps:  http://localhost:$Port/v1      any API key"
    Write-Host "  Log:          $log"
} else {
    Write-Warning "The bridge did not answer on port $Port. See the log: $log"
    if (Test-Path $log) { Get-Content $log -Tail 5 }
}
