param(
    [switch]$Uninstall,
    [string]$ExePath = "",
    [string]$StartupDir = "",
    [switch]$Demo,
    [switch]$NoPause
)

$ErrorActionPreference = "Stop"
$ScriptDir = if ($PSScriptRoot) { $PSScriptRoot } else { Split-Path -Parent $MyInvocation.MyCommand.Path }
if (-not $StartupDir) {
    $StartupDir = [Environment]::GetFolderPath("Startup")
}
$ShortcutPath = Join-Path $StartupDir "ThermalScope Kiosk.lnk"

if ($Uninstall) {
    if (Test-Path $ShortcutPath) {
        Remove-Item -Path $ShortcutPath -Force
        Write-Host "Kiosk baslangic kisayolu kaldirildi: $ShortcutPath" -ForegroundColor Green
    } else {
        Write-Host "Kaldirilacak Kiosk kisayolu bulunamadi: $ShortcutPath" -ForegroundColor Yellow
    }
    exit 0
}

$DesktopDir = [Environment]::GetFolderPath("Desktop")
$DesktopTermalExe = Join-Path (Join-Path $DesktopDir "termal") "ThermalScope.exe"

$ResolvedExe = $null
if ($ExePath) {
    if (-not (Test-Path $ExePath)) {
        throw "Belirtilen -ExePath bulunamadi: $ExePath"
    }
    $ResolvedExe = (Resolve-Path $ExePath).Path
} else {
    $Candidates = @(
        (Join-Path $ScriptDir "ThermalScope.exe"),
        (Join-Path $ScriptDir "dist\ThermalScopeKiosk\ThermalScope.exe"),
        $DesktopTermalExe,
        (Join-Path $ScriptDir "dist\ThermalScope\ThermalScope.exe"),
        (Join-Path $ScriptDir "dist\ThermalScope.exe")
    )
    foreach ($cand in $Candidates) {
        if ($cand -and (Test-Path $cand)) {
            $ResolvedExe = (Resolve-Path $cand).Path
            break
        }
    }
}

if (-not $ResolvedExe) {
    throw "ThermalScope.exe bulunamadi. '$DesktopTermalExe' konumuna yerlestirin, '.\build_exe.ps1 -Kiosk' ile derleyin veya -ExePath parametresi verin."
}

if (-not (Test-Path $StartupDir)) {
    New-Item -ItemType Directory -Path $StartupDir -Force | Out-Null
}

$ShortcutArgs = if ($Demo) { "--kiosk --demo" } else { "--kiosk" }
$WorkDir = Split-Path -Parent $ResolvedExe

$Shell = $null
$Shortcut = $null
try {
    $Shell = New-Object -ComObject WScript.Shell
    $Shortcut = $Shell.CreateShortcut($ShortcutPath)
    $Shortcut.TargetPath = $ResolvedExe
    $Shortcut.Arguments = $ShortcutArgs
    $Shortcut.WorkingDirectory = $WorkDir
    $Shortcut.IconLocation = "$ResolvedExe,0"
    $Shortcut.Description = "ThermalScope Kiosk Modu"
    $Shortcut.Save()
} finally {
    if ($Shortcut -ne $null) {
        [System.Runtime.InteropServices.Marshal]::ReleaseComObject($Shortcut) | Out-Null
    }
    if ($Shell -ne $null) {
        [System.Runtime.InteropServices.Marshal]::ReleaseComObject($Shell) | Out-Null
    }
}

Write-Host "Kiosk otomatik baslatma kisayolu olusturuldu:" -ForegroundColor Green
Write-Host "  Kisayol : $ShortcutPath"
Write-Host "  Hedef   : `"$ResolvedExe`" $ShortcutArgs"
Write-Host "  Calisma : $WorkDir"
