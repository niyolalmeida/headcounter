# Headcounter setup for Windows 10/11.
# Run by double-clicking setup-windows.cmd in the headcounter folder.
#
# Installs Python 3.11 and PostgreSQL 16 (with winget), the Python packages
# and pretrained AI models, creates the database and settings, and adds
# Windows scheduled tasks so the app starts when the PC boots and restarts
# after crashes or power cuts. Safe to run again.

$ErrorActionPreference = "Stop"
# pip and other tools print warnings on stderr; never treat those as fatal.
$PSNativeCommandUseErrorActionPreference = $false
$App = (Resolve-Path "$PSScriptRoot\..\..").Path

# --- Run as administrator -------------------------------------------------
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) {
    Write-Host "Asking for administrator permission..."
    Start-Process powershell -Verb RunAs -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`""
    exit
}
Set-Location $App
function Step($msg) { Write-Host ""; Write-Host "==> $msg" -ForegroundColor Cyan }
function Refresh-Path {
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [Environment]::GetEnvironmentVariable("Path", "User")
}
function New-Secret($n) { -join ((48..57) + (97..122) | Get-Random -Count $n | ForEach-Object { [char]$_ }) }

if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
    throw "winget is missing. Install 'App Installer' from the Microsoft Store, then run this again."
}

# --- Python ---------------------------------------------------------------
Step "Python 3.11"
$py = Get-Command py -ErrorAction SilentlyContinue
$hasPy311 = $false
if ($py) {
    try { $null = & py -3.11 --version 2>&1; $hasPy311 = ($LASTEXITCODE -eq 0) } catch { $hasPy311 = $false }
}
if (-not $hasPy311) {
    winget install -e --id Python.Python.3.11 --scope machine --accept-package-agreements --accept-source-agreements
    Refresh-Path
}

# --- Git (needed for the optional OSNet package) -----------------------------
if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
    Step "Git"
    winget install -e --id Git.Git --accept-package-agreements --accept-source-agreements
    Refresh-Path
}

# --- PostgreSQL -------------------------------------------------------------
Step "PostgreSQL 16"
$pgBin = Get-ChildItem "C:\Program Files\PostgreSQL\*\bin\psql.exe" -ErrorAction SilentlyContinue | Sort-Object FullName | Select-Object -Last 1
$envFile = Join-Path $App ".env"
$pgAdminPw = $null
if (Test-Path $envFile) {
    $line = Select-String -Path $envFile -Pattern '^POSTGRES_ADMIN_PASSWORD=(.*)$' | Select-Object -First 1
    if ($line) { $pgAdminPw = $line.Matches[0].Groups[1].Value }
}
if (-not $pgBin) {
    $pgAdminPw = New-Secret 20
    winget install -e --id PostgreSQL.PostgreSQL.16 --accept-package-agreements --accept-source-agreements `
        --override "--mode unattended --unattendedmodeui none --superpassword $pgAdminPw --serverport 5432"
    $pgBin = Get-ChildItem "C:\Program Files\PostgreSQL\*\bin\psql.exe" | Sort-Object FullName | Select-Object -Last 1
}
if (-not $pgAdminPw) {
    $sec = Read-Host "PostgreSQL is already installed. Enter the password of its 'postgres' user" -AsSecureString
    $pgAdminPw = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec))
}
$psql = $pgBin.FullName
# The PostgreSQL service starts automatically at boot.
Get-Service -Name "postgresql*" | Set-Service -StartupType Automatic
Get-Service -Name "postgresql*" | Where-Object Status -ne Running | Start-Service

# --- Settings (.env) ----------------------------------------------------------
Step "Settings"
$dataDir = Join-Path $App "data"
New-Item -ItemType Directory -Force -Path "$dataDir\photos", "$dataDir\exports", "$dataDir\backups", "$dataDir\logs", "$App\videos" | Out-Null
# --- Graphics card --------------------------------------------------------------
$cards = (Get-CimInstance Win32_VideoController | ForEach-Object { $_.Name }) -join ", "
$guess = if ($cards -match "NVIDIA") { "1" } elseif ($cards -match "AMD|Radeon|Intel\(R\) Arc") { "2" } else { "3" }
Write-Host ""
Write-Host "    Graphics card(s) found: $cards"
Write-Host "    Which graphics card should the AI use?"
Write-Host "      1 = NVIDIA (GeForce / RTX)       fastest"
Write-Host "      2 = AMD Radeon or Intel Arc       uses DirectML (e.g. RX 570, RX 6600, RX 7600)"
Write-Host "      3 = No graphics card / CPU only   for testing; slow with many cameras"
$choice = Read-Host "    Type 1, 2 or 3 and press Enter [default $guess]"
if ($choice -notin @("1", "2", "3")) { $choice = $guess }
$gpuKind = @{ "1" = "nvidia"; "2" = "amd"; "3" = "cpu" }[$choice]
if ($gpuKind -eq "nvidia" -and -not (Get-Command nvidia-smi -ErrorAction SilentlyContinue)) {
    Write-Host "    NVIDIA driver not found. Install the latest driver from nvidia.com, then run setup again." -ForegroundColor Red
    exit 1
}
$device = @{ "nvidia" = "cuda:0"; "amd" = "directml"; "cpu" = "cpu" }[$gpuKind]
# Smaller, faster detector for AMD/CPU; the larger one for NVIDIA.
$yolo = if ($gpuKind -eq "nvidia") { "yolo11s.pt" } else { "yolo11n.pt" }
Write-Host "    Using: $gpuKind (DEVICE=$device, model $yolo)" -ForegroundColor Green

if (-not (Test-Path $envFile)) {
    $dbPw = New-Secret 20
    $dashPw = New-Secret 10
    $text = Get-Content (Join-Path $App ".env.example") -Raw
    $text = $text -replace 'change-me-too', $dashPw
    $text = $text -replace 'change-me', $dbPw
    $text = $text -replace '@db:5432', '@localhost:5432'
    $text = $text -replace '(?m)^REDIS_URL=.*$', 'REDIS_URL='
    $text = $text -replace '(?m)^DEVICE=.*$', "DEVICE=$device"
    $text = $text -replace '(?m)^YOLO_MODEL=.*$', "YOLO_MODEL=$yolo"
    $text = $text -replace '(?m)^PHOTO_ROOT=.*$', "PHOTO_ROOT=$dataDir\photos"
    $text = $text -replace '(?m)^FOTOOWL_EXPORT_DIR=.*$', "FOTOOWL_EXPORT_DIR=$dataDir\exports\fotoowl"
    $text = $text -replace '(?m)^OSNET_WEIGHTS=.*$', "OSNET_WEIGHTS=$App\models\osnet_x1_0_msmt17.pth"
    $text = $text -replace '(?m)^MODELS_DIR=.*$', "MODELS_DIR=$App\models"
    $text += "`r`nCAMERAS_FILE=$App\config\cameras.yaml`r`nBACKUP_DIR=$dataDir\backups`r`nPOSTGRES_ADMIN_PASSWORD=$pgAdminPw`r`n"
    Set-Content -Path $envFile -Value $text -Encoding UTF8
    Write-Host "    Dashboard login: admin / $dashPw   (saved in .env)" -ForegroundColor Yellow
} else {
    # Re-running setup: apply the graphics card choice to the existing settings.
    $text = Get-Content $envFile -Raw
    $text = $text -replace '(?m)^DEVICE=.*$', "DEVICE=$device"
    $text = $text -replace '(?m)^YOLO_MODEL=.*$', "YOLO_MODEL=$yolo"
    if ($text -notmatch '(?m)^POSTGRES_ADMIN_PASSWORD=') { $text += "`r`nPOSTGRES_ADMIN_PASSWORD=$pgAdminPw`r`n" }
    Set-Content -Path $envFile -Value $text -Encoding UTF8
}
# Only administrators and SYSTEM may read .env (it holds passwords).
icacls $envFile /inheritance:r /grant:r "*S-1-5-32-544:F" "*S-1-5-18:F" | Out-Null  # Administrators, SYSTEM
$cfg = @{}
Get-Content $envFile | Where-Object { $_ -match '^\s*([A-Z_]+)=(.*)$' } | ForEach-Object { $cfg[$Matches[1]] = $Matches[2].Trim() }
$camFile = Join-Path $App "config\cameras.yaml"
# Start with no cameras: add them on the dashboard's Cameras page.
if (-not (Test-Path $camFile)) { Set-Content -Path $camFile -Value "# Managed from the dashboard's Cameras page.`r`ncameras: []" -Encoding UTF8 }
# Camera links include their passwords: only administrators and SYSTEM may read them.
icacls (Join-Path $App "config") /inheritance:r /grant:r "*S-1-5-32-544:(OI)(CI)F" "*S-1-5-18:(OI)(CI)F" | Out-Null

# --- Database ---------------------------------------------------------------
Step "Database"
$env:PGPASSWORD = $pgAdminPw
$u = $cfg["POSTGRES_USER"]; $p = $cfg["POSTGRES_PASSWORD"]; $d = $cfg["POSTGRES_DB"]
$exists = & $psql -U postgres -h localhost -tAc "SELECT 1 FROM pg_roles WHERE rolname='$u'"
if ($exists -ne "1") { & $psql -U postgres -h localhost -c "CREATE ROLE $u LOGIN PASSWORD '$p'" | Out-Null }
$exists = & $psql -U postgres -h localhost -tAc "SELECT 1 FROM pg_database WHERE datname='$d'"
if ($exists -ne "1") { & $psql -U postgres -h localhost -c "CREATE DATABASE $d OWNER $u" | Out-Null }
Remove-Item Env:PGPASSWORD

# --- Python packages ------------------------------------------------------------
Step "Python packages (this can take 10-20 minutes)"
$venvPy = Join-Path $App ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPy)) { & py -3.11 -m venv (Join-Path $App ".venv") }
& $venvPy -m pip install --upgrade pip wheel
if ($gpuKind -eq "nvidia") {
    & $venvPy -m pip install torch torchvision --index-url https://download.pytorch.org/whl/cu124
} else {
    # AMD/Intel: the heavy work runs through DirectML (ONNX Runtime), so the
    # smaller CPU build of PyTorch is enough.
    & $venvPy -m pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu
}
& $venvPy -m pip install -r (Join-Path $App "requirements.txt")
& $venvPy -m pip install "ultralytics>=8.3" "lap>=0.5.12" "supervision>=0.25,<0.27" onnx onnxslim
if ($LASTEXITCODE -ne 0) { throw "Installing the person detector failed." }

# Face recognition. insightface sometimes needs Microsoft's C++ build tools on Windows.
# Only one ONNX Runtime build may be installed at a time (fixed again at the end).
$onnx = @{ "nvidia" = "onnxruntime-gpu"; "amd" = "onnxruntime-directml"; "cpu" = "onnxruntime" }[$gpuKind]
function Use-OnlyOnnx {
    foreach ($other in @("onnxruntime", "onnxruntime-gpu", "onnxruntime-directml") | Where-Object { $_ -ne $onnx }) {
        try { $null = & $venvPy -m pip uninstall -y $other 2>&1 } catch { }
    }
    & $venvPy -m pip install --force-reinstall --no-deps $onnx
}
Use-OnlyOnnx
& $venvPy -m pip install "insightface>=0.7.3" $onnx
if ($LASTEXITCODE -ne 0) {
    Write-Host "    Installing C++ build tools needed by face recognition (large download)..." -ForegroundColor Yellow
    winget install -e --id Microsoft.VisualStudio.2022.BuildTools --accept-package-agreements --accept-source-agreements `
        --override "--quiet --wait --norestart --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended"
    & $venvPy -m pip install "insightface>=0.7.3" $onnx
    if ($LASTEXITCODE -ne 0) {
        Write-Host "    Face recognition could not be installed. The app will work using outfit matching only." -ForegroundColor Red
    }
}
# Outfit re-ID (optional)
& $venvPy -m pip install "torchreid @ git+https://github.com/KaiyangZhou/deep-person-reid.git"
if ($LASTEXITCODE -ne 0) { Write-Host "    OSNet not installed; colour-based outfit matching will be used." -ForegroundColor Yellow }

Step "Database tables"
& $venvPy -c "from headcounter.config import load_env_file, Settings; load_env_file(); from headcounter.db import Database; Database(Settings().database_url).apply_schema(); print('    ok')"
if ($LASTEXITCODE -ne 0) { throw "Could not create the database tables." }

Step "Downloading pretrained AI models"
& $venvPy scripts\download_models.py
if ($LASTEXITCODE -ne 0) { Write-Host "    Download failed; it will be retried when the app starts." -ForegroundColor Yellow }
# Model export may have pulled in another ONNX Runtime build; keep only ours.
Use-OnlyOnnx
& $venvPy -c "import onnxruntime as o; print('    AI runs on:', ', '.join(o.get_available_providers()))"

# --- Auto-start and restart (Windows Task Scheduler) -------------------------------
Step "Start automatically at boot and after power cuts"
$runner = Join-Path $App "scripts\windows\run.ps1"
$principal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew
foreach ($svc in @("processor", "dashboard")) {
    $name = "Headcounter-$svc"
    $action = New-ScheduledTaskAction -Execute "powershell.exe" -WorkingDirectory $App `
        -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$runner`" $svc"
    $trigger = New-ScheduledTaskTrigger -AtStartup
    Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
    Write-Host "    $name"
}
$nightly = New-ScheduledTaskAction -Execute "powershell.exe" -WorkingDirectory $App `
    -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$runner`" nightly"
$nightlySettings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries
Register-ScheduledTask -TaskName "Headcounter-nightly" -Action $nightly -Trigger (New-ScheduledTaskTrigger -Daily -At 3:30am) `
    -Principal $principal -Settings $nightlySettings -Force | Out-Null
Write-Host "    Headcounter-nightly (photo cleanup after RETENTION_DAYS + database backup, 3:30 AM)"

# Let phones/laptops on the local network open the dashboard.
if (-not (Get-NetFirewallRule -DisplayName "Headcounter dashboard" -ErrorAction SilentlyContinue)) {
    New-NetFirewallRule -DisplayName "Headcounter dashboard" -Direction Inbound -Protocol TCP -LocalPort 8000 -Action Allow -Profile Private | Out-Null
}

Start-ScheduledTask -TaskName "Headcounter-dashboard"

Write-Host ""
Write-Host "Setup done." -ForegroundColor Green
Write-Host " 1. Check your camera:    hc check-camera `"rtsp://...`""
Write-Host " 2. Add it to:            $camFile   (open with Notepad)"
Write-Host " 3. Start counting:       hc start"
Write-Host " 4. Dashboard:            http://localhost:8000   (login: admin, password in .env)"
Write-Host " 5. Live log:             hc logs"
Write-Host ""
Write-Host "Also set your PC's BIOS to 'Restore on AC power loss = Power On' so it boots by itself after a power cut."
