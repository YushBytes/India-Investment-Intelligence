# Start the India Investment Intelligence dashboard on this computer only.
#
#   .\start.ps1               refresh data for your holdings, then open the dashboard
#   .\start.ps1 -NoUpdate     open the dashboard without refreshing
#   .\start.ps1 -Port 9000
#
# The dashboard listens on 127.0.0.1, so only this computer can reach it.
# Stop it with Ctrl+C.

param(
    [int]$Port = 8765,
    [string]$VenvPath = ".venv",
    [switch]$NoUpdate
)

$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot
$iii = Join-Path $VenvPath "Scripts\iii.exe"
if (-not (Test-Path $iii)) { throw "not set up yet: run .\setup.ps1 first" }

if (-not $NoUpdate) {
    Write-Host "==> Refreshing prices for your holdings and the benchmark (end-of-day data)" -ForegroundColor Cyan
    & $iii update --universe nifty50 --prices-only
}

Start-Process "http://127.0.0.1:$Port"
& $iii serve --host 127.0.0.1 --port $Port
