<#
.SYNOPSIS
  Starts the Claude bridge for PowerToys Advanced Paste and makes it start at every login.

.DESCRIPTION
  Adds a "Claude Paste Bridge" shortcut to your Startup folder that runs the bridge with pythonw
  (no window), then (re)starts the bridge through Explorer so it does not depend on this terminal.
  Run it again any time to restart the bridge, for example after updating the files.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\install-startup.ps1
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\install-startup.ps1 -DefaultModel sonnet
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\install-startup.ps1 -Remove
#>
param(
    [switch]$Remove,
    [int]$Port = 11435,
    [string]$DefaultModel = 'haiku'
)
$ErrorActionPreference = 'Stop'

$script = Join-Path $PSScriptRoot 'claude_paste_bridge.py'
$lnk    = Join-Path ([Environment]::GetFolderPath('Startup')) 'Claude Paste Bridge.lnk'
$log    = Join-Path $env:TEMP 'claude-paste-bridge\bridge.log'

function Get-BridgeProcess {
    Get-CimInstance Win32_Process -Filter "Name LIKE 'python%' OR Name LIKE 'pyw%' OR Name LIKE 'py.exe'" |
        Where-Object { $_.CommandLine -like '*claude_paste_bridge.py*' }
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
    if (Test-Path $lnk) { Remove-Item $lnk; Write-Host "Removed $lnk" } else { Write-Host 'No startup shortcut to remove.' }
    return
}

if (-not (Test-Path $script)) { throw "claude_paste_bridge.py not found next to this script ($PSScriptRoot)." }
if (-not (Get-Command claude -ErrorAction SilentlyContinue) -and -not (Test-Path "$env:USERPROFILE\.local\bin\claude.exe")) {
    Write-Warning 'The Claude Code CLI (claude) was not found. Install it and log in first: https://code.claude.com/docs/en/setup'
}

$pyw = Find-Pythonw
$shell = New-Object -ComObject WScript.Shell
$s = $shell.CreateShortcut($lnk)
$s.TargetPath       = $pyw
$s.Arguments        = "`"$script`" --port $Port --default-model $DefaultModel"
$s.WorkingDirectory = $PSScriptRoot
$s.Description      = 'Claude bridge for PowerToys Advanced Paste (Ollama-compatible, runs claude -p)'
$s.Save()
Write-Host "Startup shortcut: $lnk"
Write-Host "  -> $pyw $($s.Arguments)"

Stop-Bridge
$busy = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if ($busy) {
    $owner = (Get-Process -Id $busy[0].OwningProcess -ErrorAction SilentlyContinue).ProcessName
    throw "Port $Port is already used by '$owner'. Pick another one with -Port and use it in PowerToys."
}

# Launched by Explorer, so the bridge is not a child of this terminal and keeps running when it closes.
Start-Process explorer.exe -ArgumentList "`"$lnk`""

$ok = $false
for ($i = 0; $i -lt 20 -and -not $ok; $i++) {
    Start-Sleep -Milliseconds 500
    try { $null = Invoke-RestMethod "http://127.0.0.1:$Port/api/version" -TimeoutSec 5; $ok = $true } catch { }
}
if ($ok) {
    $p = Get-BridgeProcess | Select-Object -First 1
    Write-Host ''
    Write-Host "Bridge is running on http://localhost:$Port/ (pid $($p.ProcessId))."
    Write-Host 'In PowerToys > Advanced Paste > Model providers > Add model > Ollama, use:'
    Write-Host "  Endpoint URL: http://localhost:$Port/"
    Write-Host '  Model name:   haiku, sonnet, opus or fable'
} else {
    Write-Warning "The bridge did not answer on port $Port. See the log: $log"
    if (Test-Path $log) { Get-Content $log -Tail 5 }
}
