param(
    [switch]$Uninstall,
    [string]$ExePath = ""
)

$ErrorActionPreference = "Stop"
$StartupDir = [Environment]::GetFolderPath("Startup")
$ShortcutPath = Join-Path $StartupDir "ThermalScope Kiosk.lnk"

if ($Uninstall) {
    if (Test-Path $ShortcutPath) {
        Remove-Item -Path $ShortcutPath -Force
        Write-Host "Kiosk baslangic kisayolu kaldirildi: $ShortcutPath" -ForegroundColor Green
    } else {
        Write-Host "Kaldirilacak Kiosk kisayolu bulunamadi." -ForegroundColor Yellow
    }
    exit 0
}

$DesktopDir = [Environment]::GetFolderPath("Desktop")
$DesktopTermalDir = Join-Path $DesktopDir "termal"
$DesktopTermalExe = Join-Path $DesktopTermalDir "ThermalScope.exe"

$Candidates = @()
if ($ExePath) {
    $Candidates += $ExePath
}
$Candidates += @(
    $DesktopTermalExe,
    (Join-Path $PSScriptRoot "ThermalScope.exe"),
    (Join-Path $PSScriptRoot "dist\ThermalScopeKiosk\ThermalScope.exe"),
    (Join-Path $PSScriptRoot "dist\ThermalScope\ThermalScope.exe"),
    (Join-Path $PSScriptRoot "dist\ThermalScope.exe")
)

$ResolvedExe = $null
foreach ($cand in $Candidates) {
    if ($cand -and (Test-Path $cand)) {
        $ResolvedExe = (Resolve-Path $cand).Path
        break
    }
}

if (-not $ResolvedExe) {
    throw "ThermalScope.exe bulunamadi. '$DesktopTermalExe' konumuna yerlestirin, '.\build_exe.ps1 -Kiosk' ile derleyin veya -ExePath parametresi verin."
}

$Shell = New-Object -ComObject WScript.Shell
$Shortcut = $Shell.CreateShortcut($ShortcutPath)
$Shortcut.TargetPath = $ResolvedExe
$Shortcut.Arguments = "--kiosk"
$Shortcut.WorkingDirectory = Split-Path -Parent $ResolvedExe
$Shortcut.IconLocation = "$ResolvedExe,0"
$Shortcut.Description = "ThermalScope Kiosk Modu"
$Shortcut.Save()

Write-Host "Kiosk otomatik baslatma kisayolu olusturuldu:" -ForegroundColor Green
Write-Host "  Kisayol : $ShortcutPath"
Write-Host "  Hedef   : `"$ResolvedExe`" --kiosk"
Write-Host "  Calisma : $($Shortcut.WorkingDirectory)"
