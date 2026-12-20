param(
    [switch]$Demo,
    [switch]$NoTray,
    [switch]$Console,
    [switch]$Exe,
    [switch]$Restart,
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$ExtraArgs
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ProjectRoot

$Running = Get-CimInstance Win32_Process | Where-Object {
    ($_.Name -eq "ThermalScope.exe" -and $_.ExecutablePath -like "$ProjectRoot*") -or
    ($_.Name -match "^pythonw?\.exe$" -and $_.CommandLine -match [regex]::Escape($ProjectRoot))
}

if ($Running) {
    if ($Restart) {
        foreach ($proc in $Running) {
            Write-Host "Eski ThermalScope sureci kapatiliyor (PID $($proc.ProcessId))..." -ForegroundColor Yellow
            Stop-Process -Id $proc.ProcessId -Force -ErrorAction SilentlyContinue
        }
        Start-Sleep -Milliseconds 300
    } else {
        Write-Host "ThermalScope zaten arka planda calisiyor (mevcut pencere one getirilecek). Yeniden baslatmak icin: .\start_desktop.ps1 -Restart" -ForegroundColor Yellow
    }
}

$LaunchArgs = @("--desktop")
if ($Demo) { $LaunchArgs += "--demo" }
if ($NoTray) { $LaunchArgs += "--no-tray" }
if ($ExtraArgs) { $LaunchArgs += $ExtraArgs }

$VenvPython = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
$VenvPythonW = Join-Path $ProjectRoot ".venv\Scripts\pythonw.exe"
$MainPy = Join-Path $ProjectRoot "main.py"
$DistExe = Join-Path $ProjectRoot "dist\ThermalScope.exe"

if ($Exe -and (Test-Path $DistExe)) {
    Write-Host "ThermalScope Masaustu baslatiliyor (dist\ThermalScope.exe)..." -ForegroundColor Green
    Start-Process -FilePath $DistExe -ArgumentList $LaunchArgs -WorkingDirectory (Split-Path -Parent $DistExe)
    exit 0
}

if ($Console -and (Test-Path $VenvPython)) {
    Write-Host "ThermalScope konsol modunda baslatiliyor (.venv\Scripts\python.exe)..." -ForegroundColor Cyan
    & $VenvPython $MainPy @LaunchArgs
    exit $LASTEXITCODE
}

if (Test-Path $VenvPythonW) {
    Write-Host "ThermalScope Masaustu baslatiliyor (.venv\Scripts\pythonw.exe)..." -ForegroundColor Green
    Start-Process -FilePath $VenvPythonW -ArgumentList (@($MainPy) + $LaunchArgs) -WorkingDirectory $ProjectRoot
    exit 0
}

if (Test-Path $DistExe) {
    Write-Host "ThermalScope Masaustu baslatiliyor (dist\ThermalScope.exe)..." -ForegroundColor Green
    Start-Process -FilePath $DistExe -ArgumentList $LaunchArgs -WorkingDirectory (Split-Path -Parent $DistExe)
    exit 0
}

Write-Host "ThermalScope Masaustu baslatiliyor (sistem pythonw)..." -ForegroundColor Green
Start-Process -FilePath "pythonw" -ArgumentList (@($MainPy) + $LaunchArgs) -WorkingDirectory $ProjectRoot
