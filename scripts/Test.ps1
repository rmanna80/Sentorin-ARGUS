<#  Runs the automated checks. Hardware is never touched: device paths use fixtures, simulators and
    Chromium's fake camera/microphone.   Usage:  scripts\Test.ps1 [-SkipBrowser]
    (Run scripts\Setup.ps1 -Dev first.) #>
param([switch]$SkipBrowser)
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
Push-Location service
if ($SkipBrowser) { & ..\.venv\Scripts\python -m pytest -q -m "not browser and not hardware" }
else { & ..\.venv\Scripts\python -m pytest -q -m "not hardware" }
$py = $LASTEXITCODE; Pop-Location
Push-Location ui; npm test; $ui = $LASTEXITCODE; npm run typecheck; $tc = $LASTEXITCODE; Pop-Location
if ($py -or $ui -or $tc) { throw "Checks failed (pytest=$py, vitest=$ui, typecheck=$tc)" }
Write-Host "All checks passed."
