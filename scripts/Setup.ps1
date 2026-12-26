<#  ARGUS developer setup (Windows PowerShell 5.1+ or PowerShell 7).
    Creates .venv, installs pinned Python packages, installs UI packages and builds the UI.
    Usage:  powershell -ExecutionPolicy Bypass -File scripts\Setup.ps1 [-Dev]
    NOTE: written for Windows but not yet executed on a Windows machine by the project. #>
param([switch]$Dev)
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
if (-not (Test-Path ".venv\Scripts\python.exe")) {
    $made = $false
    foreach ($v in "3.12", "3.11") { py "-$v" -m venv .venv; if ($LASTEXITCODE -eq 0) { $made = $true; break } }
    if (-not $made) { throw "64-bit Python 3.12 or 3.11 with the 'py' launcher is required (python.org installer)." }
}
$req = if ($Dev) { "service\requirements-dev.txt" } else { "service\requirements.txt" }
& .venv\Scripts\python -m pip install --disable-pip-version-check -r $req
if ($LASTEXITCODE -ne 0) { throw "pip install failed" }
"ok" | Set-Content .venv\ready-0.2
if (Get-Command npm -ErrorAction SilentlyContinue) {
    Push-Location ui; npm ci; if ($LASTEXITCODE -ne 0) { Pop-Location; throw "npm ci failed" }
    npm run build; $code = $LASTEXITCODE; Pop-Location
    if ($code -ne 0) { throw "UI build failed" }
} elseif (-not (Test-Path "ui\dist\index.html")) {
    throw "Node.js 22+ is needed to build the UI (ui\dist is missing)."
} else { Write-Host "Node.js not found: using the UI already built in ui\dist." }
if ($Dev) { & .venv\Scripts\python -m playwright install chromium }
Write-Host "Setup complete. Start ARGUS with .\Start-Argus.cmd"
