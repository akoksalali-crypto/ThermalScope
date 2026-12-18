param(
    [switch]$OneDir,
    [switch]$Kiosk,
    [switch]$Clean
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ProjectRoot

$VenvPython = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
$PythonExe = if (Test-Path $VenvPython) { $VenvPython } else { "python" }

Write-Host "Using Python: $PythonExe" -ForegroundColor Cyan

if ($Clean) {
    foreach ($dir in @("build", "dist")) {
        if (Test-Path $dir) {
            Remove-Item -Recurse -Force $dir
        }
    }
    Get-ChildItem -Filter "*.spec" | Remove-Item -Force
}

$IconPath = Join-Path $ProjectRoot "assets\icons\app_icon.ico"
$UseOneDir = $OneDir -or $Kiosk
$ModeFlag = if ($UseOneDir) { "--onedir" } else { "--onefile" }

$BaseArgs = @(
    "-m", "PyInstaller",
    "--noconfirm",
    "--windowed",
    $ModeFlag,
    "--name", "ThermalScope",
    "--icon", $IconPath,
    "--add-data", "assets;assets",
    "--add-data", "data/seed_components.json;data",
    "--collect-data", "rapidocr_onnxruntime",
    "--collect-submodules", "rapidocr_onnxruntime",
    "--collect-binaries", "onnxruntime",
    "--collect-submodules", "cv2_enumerate_cameras",
    "--hidden-import", "fpdf",
    "--hidden-import", "PIL",
    "--hidden-import", "PIL.ImageFont",
    "--hidden-import", "PIL.ImageDraw"
)

if ($Kiosk) {
    $StageDist = Join-Path $ProjectRoot "build\kiosk_dist"
    if (Test-Path $StageDist) {
        Remove-Item -Recurse -Force $StageDist
    }
    $PyArgs = $BaseArgs + @("--distpath", $StageDist, "main.py")
    Write-Host "Running PyInstaller for ThermalScope Kiosk (--onedir -> dist\ThermalScopeKiosk)..." -ForegroundColor Yellow
    & $PythonExe @PyArgs
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller Kiosk build failed with exit code $LASTEXITCODE"
    }

    $KioskOut = Join-Path $ProjectRoot "dist\ThermalScopeKiosk"
    if (Test-Path $KioskOut) {
        Remove-Item -Recurse -Force $KioskOut
    }
    New-Item -ItemType Directory -Path (Split-Path -Parent $KioskOut) -Force | Out-Null
    Move-Item -Path (Join-Path $StageDist "ThermalScope") -Destination $KioskOut

    foreach ($helper in @("install_kiosk.ps1", "install_kiosk.bat", "uninstall_kiosk.bat")) {
        $HelperSrc = Join-Path $ProjectRoot $helper
        if (Test-Path $HelperSrc) {
            Copy-Item -Path $HelperSrc -Destination (Join-Path $KioskOut $helper) -Force
        }
    }
    $KioskConfig = Join-Path $KioskOut "config.json"
    $Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($KioskConfig, '{"kiosk_mode": true}', $Utf8NoBom)

    $TargetExe = Join-Path $KioskOut "ThermalScope.exe"
    Write-Host "ThermalScope Kiosk bundle ready: $KioskOut" -ForegroundColor Green
    if (Test-Path $TargetExe) {
        Write-Host "Executable: $TargetExe" -ForegroundColor Green
    }
    exit 0
}

$PyArgs = $BaseArgs + @("main.py")
Write-Host "Running PyInstaller ($ModeFlag)..." -ForegroundColor Yellow
& $PythonExe @PyArgs
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller build failed with exit code $LASTEXITCODE"
}

$TargetExe = if ($OneDir) {
    Join-Path $ProjectRoot "dist\ThermalScope\ThermalScope.exe"
} else {
    Join-Path $ProjectRoot "dist\ThermalScope.exe"
}

if (Test-Path $TargetExe) {
    $SizeMB = [math]::Round((Get-Item $TargetExe).Length / 1MB, 2)
    Write-Host "Build succeeded: $TargetExe ($SizeMB MB)" -ForegroundColor Green
} else {
    Write-Warning "Build finished but executable was not found at expected path: $TargetExe"
}
