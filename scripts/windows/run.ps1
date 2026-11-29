# Runs one Headcounter service and restarts it if it stops.
# Started by Windows Task Scheduler at boot (see setup_windows.ps1).
param([Parameter(Mandatory = $true)][ValidateSet("processor", "dashboard", "nightly")][string]$Service)

$App = (Resolve-Path "$PSScriptRoot\..\..").Path
Set-Location $App
$py = Join-Path $App ".venv\Scripts\python.exe"
$logDir = Join-Path $App "data\logs"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$log = Join-Path $logDir "$Service.log"
$env:PYTHONUNBUFFERED = "1"

function Rotate-Log {
    if ((Test-Path $log) -and (Get-Item $log).Length -gt 20MB) { Move-Item -Force $log "$log.1" }
}

# cmd.exe does the redirection so the log is plain text (PowerShell 5.1
# would write UTF-16).
function Run-Logged([string]$arguments) {
    cmd.exe /c "`"$py`" $arguments >> `"$log`" 2>&1"
}

if ($Service -eq "nightly") {
    Rotate-Log
    Run-Logged "-m headcounter.retention"
    Run-Logged "scripts\backup.py"
    exit 0
}

while ($true) {
    Rotate-Log
    "$(Get-Date -Format s) starting $Service" | Add-Content -Encoding ascii $log
    if ($Service -eq "processor") {
        Run-Logged "-m headcounter.pipeline"
    } else {
        Run-Logged "-m uvicorn headcounter.api:app --host 0.0.0.0 --port 8000"
    }
    "$(Get-Date -Format s) $Service stopped (exit $LASTEXITCODE), restarting in 5 seconds" | Add-Content -Encoding ascii $log
    Start-Sleep -Seconds 5
}
