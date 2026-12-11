# One-time setup for India Investment Intelligence on Windows PowerShell.
#
#   .\setup.ps1                 create .venv, install pinned dependencies, run checks
#   .\setup.ps1 -Dev            also install test and audit tools, and run the test suite
#   .\setup.ps1 -Python py -PythonVersion 3.13
#
# It creates a virtual environment inside the project folder (ignored by git),
# installs the package and its pinned dependencies, creates your private data
# folder (III_HOME, outside the project) and runs 'iii doctor'.
# It does not touch your broker, and nothing it installs can place an order.

param(
    [string]$Python = "py",
    [string]$PythonVersion = "3.14",
    [string]$VenvPath = ".venv",
    [switch]$Dev
)

$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot

function Step($text) { Write-Host "==> $text" -ForegroundColor Cyan }

Step "Checking Python"
if ($Python -eq "py") {
    & py "-$PythonVersion" --version
    if ($LASTEXITCODE -ne 0) { throw "Python $PythonVersion was not found by the py launcher. Install it from python.org, or pass -PythonVersion." }
    $base = @("py", "-$PythonVersion")
} else {
    & $Python --version
    $base = @($Python)
}

if (-not (Test-Path $VenvPath)) {
    Step "Creating the virtual environment in $VenvPath"
    & $base[0] $base[1..($base.Length - 1)] -m venv $VenvPath
    if ($LASTEXITCODE -ne 0) { throw "could not create the virtual environment" }
}
$py = Join-Path $VenvPath "Scripts\python.exe"

Step "Installing pinned dependencies"
& $py -m pip install --quiet --upgrade pip
$req = if ($Dev) { "requirements-dev.txt" } else { "requirements.txt" }
& $py -m pip install --quiet -r $req
if ($LASTEXITCODE -ne 0) { throw "dependency installation failed" }
& $py -m pip install --quiet --no-deps -e .
if ($LASTEXITCODE -ne 0) { throw "package installation failed" }

Step "Creating the private data folder and database"
& $py -m investintel doctor
if ($LASTEXITCODE -ne 0) { throw "iii doctor reported a problem" }

if ($Dev) {
    Step "Running the test suite (offline)"
    & $py -m pytest -q
    if ($LASTEXITCODE -ne 0) { throw "tests failed" }
    Step "Auditing dependencies"
    & $py -m pip_audit -r requirements.txt
}

Write-Host ""
Write-Host "Setup complete." -ForegroundColor Green
Write-Host "Next steps:"
Write-Host "  .\start.ps1                       start the dashboard at http://127.0.0.1:8765"
Write-Host "  $VenvPath\Scripts\iii.exe update  download prices, fundamentals and news"
Write-Host "  $VenvPath\Scripts\iii.exe --help  every command"
