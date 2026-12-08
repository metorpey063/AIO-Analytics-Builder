# ──────────────────────────────────────────────────────────
# AIO Analytics Builder — Windows One-Line Installer
#
# Usage (PowerShell):
#   irm https://raw.githubusercontent.com/metorpey063/AIO-Analytics-Builder/main/install_windows.ps1 | iex
#
# What this does:
#   1. Installs Python 3.12, Git and the Salesforce CLI if they're missing
#      (winget first; otherwise the official installers, per user, no admin)
#   2. Clones the repo to %USERPROFILE%\AIO-Analytics-Builder (or updates it)
#   3. Runs install.py --fresh: virtual environment, packages, screenshot browser,
#      config.json, AIO Builder.bat
#   4. Puts an "AIO Builder" shortcut on the Desktop and opens the Web UI
#
# Running it again updates an existing install; config.json and demos\ are kept.
# ──────────────────────────────────────────────────────────

# Not "Stop": Windows PowerShell 5.1 then treats any stderr line from git/py as a fatal error.
# Failures are checked one by one instead ($LASTEXITCODE, -ErrorAction Stop on downloads).
$ErrorActionPreference = "Continue"
$ProgressPreference = "SilentlyContinue"   # Invoke-WebRequest is many times slower with the progress bar
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$Repo       = "https://github.com/metorpey063/AIO-Analytics-Builder.git"
$InstallDir = Join-Path $HOME "AIO-Analytics-Builder"
$PyVersion  = "3.12.10"   # last 3.12 release with Windows installers

function Log($msg)  { Write-Host "  -> " -ForegroundColor Green -NoNewline; Write-Host $msg }
function Warn($msg) { Write-Host "  !  $msg" -ForegroundColor Yellow }
function Fail($msg) { Write-Host ""; Write-Host "  X  $msg" -ForegroundColor Red; Write-Host ""; exit 1 }

function Refresh-Path {
    # Installers update PATH in the registry; this window only sees it after a reload
    $machine = [Environment]::GetEnvironmentVariable("Path", "Machine")
    $user    = [Environment]::GetEnvironmentVariable("Path", "User")
    $env:Path = "$machine;$user"
}

function Add-UserPath($dir) {
    $user = [Environment]::GetEnvironmentVariable("Path", "User")
    if (-not $user) { $user = "" }
    if (($user -split ";") -notcontains $dir) {
        [Environment]::SetEnvironmentVariable("Path", ($user.TrimEnd(";") + ";" + $dir).TrimStart(";"), "User")
    }
    Refresh-Path
}

function Have-Winget { [bool](Get-Command winget -ErrorAction SilentlyContinue) }

function Winget-Install($id, $scope) {
    if (-not (Have-Winget)) { return $false }
    Log "Installing $id with winget..."
    $wargs = @("install", "--id", $id, "-e", "--silent", "--accept-package-agreements", "--accept-source-agreements")
    if ($scope) { $wargs += @("--scope", $scope) }
    & winget @wargs | Out-Host
    Refresh-Path
    return ($LASTEXITCODE -eq 0)
}

function Download($url, $name) {
    $path = Join-Path $env:TEMP $name
    Log "Downloading $url"
    Invoke-WebRequest -Uri $url -OutFile $path -UseBasicParsing -ErrorAction Stop
    return $path
}

function Is-Arm { $env:PROCESSOR_ARCHITECTURE -eq "ARM64" }

# ── Python 3.10+ ──────────────────────────────────────────

function Find-Python {
    # Returns the path of a Python 3.10+ (never the Microsoft Store "python" alias, which only opens the Store)
    $candidates = @()
    if (Get-Command py -ErrorAction SilentlyContinue) {
        foreach ($v in "-3.13", "-3.12", "-3.11", "-3.10", "-3") {
            try { $exe = & py $v -c "import sys; print(sys.executable)" 2>$null; if ($LASTEXITCODE -eq 0 -and $exe) { $candidates += $exe.Trim() } } catch {}
        }
    }
    foreach ($v in "313", "312", "311", "310") {
        $candidates += Join-Path $env:LOCALAPPDATA "Programs\Python\Python$v\python.exe"
        $candidates += Join-Path $env:ProgramFiles "Python$v\python.exe"
    }
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source -notlike "*WindowsApps*") { $candidates += $cmd.Source }
    foreach ($c in $candidates) {
        if ($c -and (Test-Path $c)) {
            & $c -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" 2>$null
            if ($LASTEXITCODE -eq 0) { return $c }
        }
    }
    return $null
}

function Ensure-Python {
    $py = Find-Python
    if ($py) { Log "Python found ($(& $py --version 2>&1))"; return $py }

    Log "Python 3.10+ not found - installing Python $PyVersion"
    if (-not (Winget-Install "Python.Python.3.12" "user")) {
        $arch = if (Is-Arm) { "arm64" } else { "amd64" }
        try { $exe = Download "https://www.python.org/ftp/python/$PyVersion/python-$PyVersion-$arch.exe" "python-$PyVersion-$arch.exe" }
        catch { Fail "Couldn't download Python ($($_.Exception.Message)). Install it from https://www.python.org/downloads/windows/ (tick 'Add python.exe to PATH'), then run this again." }
        Log "Running the Python installer (per user, adds Python to PATH)..."
        $p = Start-Process $exe -ArgumentList "/quiet", "InstallAllUsers=0", "PrependPath=1", "Include_launcher=1", "Include_test=0" -Wait -PassThru
        if ($p.ExitCode -ne 0) { Fail "The Python installer stopped with code $($p.ExitCode). Install Python from https://www.python.org/downloads/windows/ (tick 'Add python.exe to PATH'), then run this again." }
        Refresh-Path
    }
    $py = Find-Python
    if (-not $py) { Fail "Python was installed but can't be found yet. Close PowerShell, open a new window and run this again." }
    Log "Python installed ($(& $py --version 2>&1))"
    return $py
}

# ── Git ───────────────────────────────────────────────────

function Ensure-Git {
    if (Get-Command git -ErrorAction SilentlyContinue) { Log "Git found ($(git --version))"; return }
    Log "Git not found - installing it"
    if (-not (Winget-Install "Git.Git" "user") -or -not (Get-Command git -ErrorAction SilentlyContinue)) {
        # MinGit: Git for Windows' official portable build. A zip, so no installer and no admin rights.
        try { $rel = Invoke-RestMethod "https://api.github.com/repos/git-for-windows/git/releases/latest" -UseBasicParsing -ErrorAction Stop }
        catch { Fail "Couldn't reach GitHub for Git ($($_.Exception.Message)). Install Git from https://git-scm.com/download/win, then run this again." }
        $want = if (Is-Arm) { "arm64" } else { "64-bit" }
        $asset = $rel.assets | Where-Object { $_.name -match "^MinGit-[\d.]+-$want\.zip$" } | Select-Object -First 1
        if (-not $asset) { Fail "Couldn't find a Git download. Install Git from https://git-scm.com/download/win, then run this again." }
        try { $zip = Download $asset.browser_download_url $asset.name } catch { Fail "Couldn't download Git ($($_.Exception.Message))." }
        $dest = Join-Path $env:LOCALAPPDATA "Programs\MinGit"
        if (Test-Path $dest) { Remove-Item -Recurse -Force $dest }
        Expand-Archive -Path $zip -DestinationPath $dest -ErrorAction Stop
        Add-UserPath (Join-Path $dest "cmd")
    }
    if (-not (Get-Command git -ErrorAction SilentlyContinue)) { Fail "Git was installed but can't be found yet. Close PowerShell, open a new window and run this again." }
    Log "Git installed ($(git --version))"
}

# ── Salesforce CLI (optional: Salesforce Automatic Setup needs it) ──

function Ensure-SfCli {
    if (Get-Command sf -ErrorAction SilentlyContinue) { Log "Salesforce CLI found"; return }
    Log "Salesforce CLI not found - installing it"
    try {
        $arch = if (Is-Arm) { "arm64" } else { "x64" }
        $exe = Download "https://developer.salesforce.com/media/salesforce-cli/sf/channels/stable/sf-$arch.exe" "sf-$arch.exe"
        $p = Start-Process $exe -ArgumentList "/S" -Wait -PassThru
        Refresh-Path
        if ($p.ExitCode -eq 0 -and (Get-Command sf -ErrorAction SilentlyContinue)) { Log "Salesforce CLI installed"; return }
        Warn "The Salesforce CLI installer stopped with code $($p.ExitCode) (it may need admin rights)."
    } catch {
        Warn "Couldn't install the Salesforce CLI ($($_.Exception.Message))."
    }
    Warn "Salesforce Automatic Setup needs it; manual setup works without it."
    Warn "Install it later from https://developer.salesforce.com/tools/salesforcecli"
}

# ── Main ──────────────────────────────────────────────────

Write-Host ""
Write-Host "  +-----------------------------------------+" -ForegroundColor Cyan
Write-Host "  |       AIO Analytics Builder Setup       |" -ForegroundColor Cyan
Write-Host "  |  Tableau Pulse - Tableau Next - Data 360 |" -ForegroundColor Cyan
Write-Host "  +-----------------------------------------+" -ForegroundColor Cyan
Write-Host ""

$Python = Ensure-Python
Ensure-Git
Ensure-SfCli

if (Test-Path (Join-Path $InstallDir ".git")) {
    Log "Updating existing installation in $InstallDir..."
    git -C $InstallDir fetch origin main
    if ($LASTEXITCODE -ne 0) { Fail "git fetch failed (see above)." }
    git -C $InstallDir reset --hard origin/main
} elseif (Test-Path $InstallDir) {
    Fail "$InstallDir already exists but isn't a git copy of AIO (a ZIP download?). Rename it, run this again, then copy config.json and demos\ from the old folder into the new one."
} else {
    Log "Downloading AIO Analytics Builder to $InstallDir..."
    git clone $Repo $InstallDir
    if ($LASTEXITCODE -ne 0) { Fail "git clone failed (see above)." }
}

# Desktop shortcut to the launcher install.py writes (it runs from its own folder)
$Bat = Join-Path $InstallDir "AIO Builder.bat"
try {
    $shell = New-Object -ComObject WScript.Shell
    $lnk = $shell.CreateShortcut((Join-Path ([Environment]::GetFolderPath("Desktop")) "AIO Builder.lnk"))
    $lnk.TargetPath = $Bat
    $lnk.WorkingDirectory = $InstallDir
    $lnk.Description = "AIO Analytics Builder"
    $lnk.Save()
    Log "Added 'AIO Builder' to the Desktop"
} catch {
    Warn "Couldn't add a Desktop shortcut; open AIO Builder.bat in $InstallDir"
}

Log "Setting up AIO (packages and the ~600 MB screenshot browser take a few minutes)..."
Log "The Web UI opens in your browser when it's ready. Keep this window open while you use AIO."
Set-Location $InstallDir
& $Python install.py --fresh
