# Frith one-click bootstrap installer for Windows (PowerShell).
#
# Usage (one-line install, no administrator rights required):
#   irm https://raw.githubusercontent.com/TigerFeng37/frith-app/main/install.ps1 | iex
#
# Flags:
#   -BootstrapOnly   Install uv/Python/repo/venv and the `frith` command, then exit (used by Frith Desktop)
#   -NoOpen          Start the Setup Wizard without auto-opening a browser
#   -Listen <addr>   Bind address for the Setup Wizard (default 127.0.0.1)
#   -Port <num>      Port for the Setup Wizard (default 8099)
#   -AppDir <path>   Install directory (default %LOCALAPPDATA%\Frith\app)

param(
    [switch]$BootstrapOnly,
    [switch]$NoOpen,
    [string]$Listen = "127.0.0.1",
    [int]$Port = 8099,
    [string]$AppDir = ""
)

$ErrorActionPreference = "Stop"

$RepoOwner  = if ($env:FRITH_REPO_OWNER)  { $env:FRITH_REPO_OWNER }  else { "TigerFeng37" }
$RepoName   = if ($env:FRITH_REPO_NAME)   { $env:FRITH_REPO_NAME }   else { "frith-app" }
$RepoBranch = if ($env:FRITH_REPO_BRANCH) { $env:FRITH_REPO_BRANCH } else { "main" }

$FrithRoot = Join-Path $env:LOCALAPPDATA "Frith"
$BinDir    = Join-Path $FrithRoot "bin"
if (-not $AppDir) {
    $AppDir = if ($env:FRITH_APP_DIR) { $env:FRITH_APP_DIR } else { Join-Path $FrithRoot "app" }
}

function Say($msg)  { Write-Host "`n==> $msg" -ForegroundColor Cyan }
function Note($msg) { Write-Host "    $msg" }

New-Item -ItemType Directory -Force -Path $BinDir | Out-Null
$env:PATH = "$BinDir;$env:USERPROFILE\.local\bin;$env:PATH"

# 1. Use local checkout if running directly from repo, else download archive from GitHub
$ScriptDir = if ($PSScriptRoot) { $PSScriptRoot } else { "" }
if ($ScriptDir -and (Test-Path (Join-Path $ScriptDir "server.py")) -and (Test-Path (Join-Path $ScriptDir "setup_server.py"))) {
    $AppDir = $ScriptDir
    Say "Using Frith folder at $AppDir"
} elseif (-not (Test-Path (Join-Path $AppDir "server.py"))) {
    Say "Downloading Frith into $AppDir"
    $TmpZip = Join-Path $env:TEMP ("frith-" + [guid]::NewGuid().ToString("N") + ".zip")
    $TmpDir = Join-Path $env:TEMP ("frith-" + [guid]::NewGuid().ToString("N"))
    try {
        $ZipUrl = "https://github.com/$RepoOwner/$RepoName/archive/refs/heads/$RepoBranch.zip"
        Note "Fetching $ZipUrl"
        Invoke-WebRequest -UseBasicParsing -Uri $ZipUrl -OutFile $TmpZip
        Expand-Archive -Path $TmpZip -DestinationPath $TmpDir -Force
        $Inner = Get-ChildItem -Path $TmpDir -Directory | Select-Object -First 1
        if (-not $Inner -or -not (Test-Path (Join-Path $Inner.FullName "server.py"))) {
            throw "Downloaded archive did not contain Frith."
        }
        New-Item -ItemType Directory -Force -Path $AppDir | Out-Null
        Copy-Item -Path (Join-Path $Inner.FullName "*") -Destination $AppDir -Recurse -Force
    } finally {
        Remove-Item -Force -ErrorAction SilentlyContinue $TmpZip
        Remove-Item -Recurse -Force -ErrorAction SilentlyContinue $TmpDir
    }
}

# 2. Ensure uv (standalone Python manager)
$UvCmd = Get-Command uv -ErrorAction SilentlyContinue
if (-not $UvCmd) {
    Say "Installing uv (fast Python runtime manager, no admin needed)"
    try {
        $env:UV_INSTALL_DIR = $BinDir
        $env:UV_NO_MODIFY_PATH = "1"
        Invoke-RestMethod https://astral.sh/uv/install.ps1 | Invoke-Expression
        $UvCmd = Get-Command uv -ErrorAction SilentlyContinue
    } catch {
        Note "Could not install uv; falling back to system Python 3.11+."
    }
}

# 3. Create venv & install dependencies
$VenvDir = Join-Path $AppDir "venv"
$VenvPy  = Join-Path $VenvDir "Scripts\python.exe"

Say "Setting up Frith's private Python environment"
if ($UvCmd) {
    if (-not (Test-Path $VenvPy)) {
        & $UvCmd.Source venv --python 3.12 $VenvDir
    }
    & $UvCmd.Source pip install --python $VenvPy -r (Join-Path $AppDir "requirements.txt")
} else {
    $PyCmd = Get-Command python -ErrorAction SilentlyContinue
    if (-not $PyCmd) { throw "Python 3.11+ was not found and uv could not be installed. Install Python 3.12 from python.org and re-run." }
    if (-not (Test-Path $VenvPy)) {
        & $PyCmd.Source -m venv $VenvDir
    }
    & $VenvPy -m pip install -r (Join-Path $AppDir "requirements.txt")
}

# 4. Install the `frith` command wrapper
Say "Installing the 'frith' command in $BinDir\frith.cmd"
$Wrapper = "@echo off`r`n`"$VenvPy`" -I `"$AppDir\frithctl.py`" %*`r`n"
Set-Content -Path (Join-Path $BinDir "frith.cmd") -Value $Wrapper -Encoding ASCII

$UserPath = [Environment]::GetEnvironmentVariable("Path", "User")
if (-not $UserPath -or ($UserPath -notlike "*$BinDir*")) {
    $NewPath = if ($UserPath) { "$BinDir;$UserPath" } else { $BinDir }
    [Environment]::SetEnvironmentVariable("Path", $NewPath, "User")
}

if ($BootstrapOnly) {
    Note "Frith runtime ready at $AppDir"
    exit 0
}

# 5. Launch the interactive web Setup Wizard
Say "Opening the Frith Setup Wizard"
$WizardArgs = @("-I", (Join-Path $AppDir "setup_server.py"), "--listen", $Listen, "--port", "$Port")
if (-not $NoOpen -and $Listen -eq "127.0.0.1") {
    $WizardArgs += "--open"
}
& $VenvPy @WizardArgs
