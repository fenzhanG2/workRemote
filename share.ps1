# One-command launcher: installs deps (first run) and starts the share server.
# Usage:  .\share.ps1                       (shares `claude` via Microsoft Dev Tunnels)
#         .\share.ps1 -Port 8080
#         .\share.ps1 -Cmd cmd              (shares a plain shell instead)
#         .\share.ps1 -Tunnel cloudflare    (no-login public URL)
#         .\share.ps1 -Tunnel none          (LAN only)
param(
    [int]$Port = 7799,
    [string]$Cmd = "claude",
    [ValidateSet("devtunnel", "cloudflare", "none")]
    [string]$Tunnel = "devtunnel"
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

# Install Python dependencies once; the marker file skips it on later runs.
$marker = Join-Path $PSScriptRoot ".deps-installed"
if (-not (Test-Path $marker)) {
    Write-Host "Installing dependencies (first run only)..." -ForegroundColor Cyan
    python -m pip install --quiet -r requirements.txt
    New-Item -ItemType File $marker | Out-Null
}

# Dev Tunnels needs a one-time sign-in; nudge the user before we start.
if ($Tunnel -eq "devtunnel") {
    $dt = (Get-Command devtunnel -ErrorAction SilentlyContinue).Source
    if (-not $dt) { $dt = "$env:LOCALAPPDATA\Microsoft\WinGet\Links\devtunnel.exe" }
    if (Test-Path $dt) {
        $who = (& $dt user show 2>&1) -join "`n"
        if ($who -match "Not logged in") {
            Write-Host "Microsoft Dev Tunnels: signing you in (one time)..." -ForegroundColor Yellow
            & $dt user login
        }
    } else {
        Write-Host "devtunnel not found; installing..." -ForegroundColor Yellow
        winget install Microsoft.devtunnel --accept-source-agreements --accept-package-agreements
    }
}

python server.py --port $Port --cmd $Cmd --tunnel $Tunnel
