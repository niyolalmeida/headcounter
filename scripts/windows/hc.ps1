# Everyday Headcounter commands on Windows. Use through hc.cmd:
#   hc start | stop | restart | status | logs
#   hc check-camera "rtsp://user:pass@ip:554/..."
#   hc replay [event-name]
#   hc reid-test [options]
#   hc reset-password [new-password]
#   hc cleanup | backup | help
param([string]$Command = "help", [Parameter(ValueFromRemainingArguments = $true)][string[]]$Rest)

$App = (Resolve-Path "$PSScriptRoot\..\..").Path
Set-Location $App
$py = Join-Path $App ".venv\Scripts\python.exe"

# Settings and services need administrator rights: re-open as admin if needed.
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin -and $Command -notin @("help", "status")) {
    $argList = @("-NoProfile", "-NoExit", "-ExecutionPolicy", "Bypass", "-File", "`"$PSCommandPath`"", $Command) + ($Rest | ForEach-Object { "`"$_`"" })
    Start-Process powershell -Verb RunAs -ArgumentList $argList
    Write-Host "Opened an administrator window to run 'hc $Command'."
    exit
}
function Stop-Service-Process($pattern) {
    Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" |
        Where-Object { $_.CommandLine -like "*$pattern*" } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}
function Stop-HC($svc) {
    Stop-ScheduledTask -TaskName "Headcounter-$svc" -ErrorAction SilentlyContinue
    if ($svc -eq "processor") { Stop-Service-Process "headcounter.pipeline" } else { Stop-Service-Process "headcounter.api" }
}

switch ($Command) {
    "start" {
        Start-ScheduledTask -TaskName "Headcounter-dashboard"
        Start-ScheduledTask -TaskName "Headcounter-processor"
        Write-Host "Started. Dashboard: http://localhost:8000   Live log: hc logs"
    }
    "stop" {
        Stop-HC "processor"
        Write-Host "Camera processing stopped. (Dashboard still running.)"
    }
    "restart" {
        Stop-HC "processor"; Stop-HC "dashboard"
        Start-Sleep -Seconds 2
        Start-ScheduledTask -TaskName "Headcounter-dashboard"
        Start-ScheduledTask -TaskName "Headcounter-processor"
        Write-Host "Restarted. Dashboard: http://localhost:8000"
    }
    "status" {
        Get-ScheduledTask -TaskName "Headcounter-*" | Select-Object TaskName, State | Format-Table -AutoSize
    }
    "logs" {
        $log = Join-Path $App "data\logs\processor.log"
        if (-not (Test-Path $log)) { Write-Host "No log yet. Start with: hc start"; exit 1 }
        Write-Host "Showing the live log (Ctrl+C to stop watching)..."
        Get-Content $log -Tail 30 -Wait
    }
    "check-camera" {
        if (-not $Rest) { Write-Host 'Usage: hc check-camera "rtsp://user:pass@ip:554/..."'; exit 1 }
        & $py scripts\check_camera.py $Rest[0]
    }
    "replay" {
        $eventName = if ($Rest) { $Rest[0] } else { "replay-test" }
        $running = Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" | Where-Object { $_.CommandLine -like "*headcounter.pipeline*" }
        if ($running) { Write-Host "Note: live camera processing is also running. Stop it first with 'hc stop' for a faster test." -ForegroundColor Yellow }
        $env:EVENT_SLUG = $eventName
        Write-Host "Replaying the videos in config\cameras.replay.yaml as event '$eventName'..."
        Write-Host "Watch it at: http://localhost:8000/?event=$eventName"
        & $py -m headcounter.pipeline --cameras config\cameras.replay.yaml
        Write-Host ""
        Write-Host "People folders: $App\data\events\$eventName\People"
    }
    "reid-test" {
        # Cross-camera re-ID test: one person walks ENTRY -> HALL -> BUFFET -> EXIT.
        $running = Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" | Where-Object { $_.CommandLine -like "*headcounter.pipeline*" }
        if ($running) {
            Write-Host "Pausing live counting during the test (so the walk isn't counted in a real event)..." -ForegroundColor Yellow
            Stop-HC "processor"
        }
        & $py -m headcounter.reid_test @Rest
        $code = $LASTEXITCODE
        if ($running) { Start-ScheduledTask -TaskName "Headcounter-processor"; Write-Host "Live counting started again." }
        $latest = Get-ChildItem (Join-Path $App "data\reid_tests") -Directory -ErrorAction SilentlyContinue | Sort-Object Name | Select-Object -Last 1
        if ($latest -and (Test-Path (Join-Path $latest.FullName "report.html"))) {
            Start-Process (Join-Path $latest.FullName "report.html")
            Write-Host "Send Claude the text report: $(Join-Path $latest.FullName 'report.txt')"
        }
        exit $code
    }
    "reset-password" {
        # The processor and dashboard derive their private link from this
        # password, so both are restarted.
        if ($Rest -and $Rest[0] -eq "--default") { & $py -m headcounter.admin reset-password --default }
        elseif ($Rest) { & $py -m headcounter.admin reset-password --password $Rest[0] }
        else { & $py -m headcounter.admin reset-password }
        if ($LASTEXITCODE -ne 0) { exit 1 }
        # Keep .env readable only by administrators and SYSTEM (it holds passwords).
        icacls (Join-Path $App ".env") /inheritance:r /grant:r "*S-1-5-32-544:F" "*S-1-5-18:F" | Out-Null
        Stop-HC "processor"; Stop-HC "dashboard"
        Start-Sleep -Seconds 2
        Start-ScheduledTask -TaskName "Headcounter-dashboard"
        Start-ScheduledTask -TaskName "Headcounter-processor"
        Write-Host "Restarted. Log in at http://localhost:8000 with the password above."
    }
    "cleanup" { & $py -m headcounter.retention }
    "backup" { & $py scripts\backup.py }
    default {
        Write-Host @"
Headcounter commands (run in the headcounter folder):
  hc check-camera "rtsp://..."   test a camera link and save a picture (camera_check.jpg)
  hc start                       start counting (add cameras on the Cameras page)
  hc logs                        watch what's happening live
  hc stop                        stop counting
  hc restart                     restart after changing settings
  hc status                      show whether everything is running
  hc replay [event-name]         test with videos in the videos folder
  hc reid-test                   cross-camera test: one person walks ENTRY -> HALL -> BUFFET -> EXIT
                                 (options: --steps "Entrance,Hall,Buffet,Exit"  --record  --no-db)
  hc reset-password              forgot the dashboard password? prints a new one and updates the login page
  hc reset-password --default    set the password back to admin
  hc cleanup                     delete photos older than RETENTION_DAYS now
  hc backup                      back up the database now
Dashboard: http://localhost:8000
"@
    }
}
