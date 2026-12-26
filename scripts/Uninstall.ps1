<#  Removes what ARGUS created in this folder. Add -RemoveData to also delete templates, settings and
    encrypted history in %LOCALAPPDATA%\ARGUS (this cannot be undone). Reports you exported are yours and
    are never touched. If you used the installer, remove "ARGUS" from Windows "Installed apps" as well. #>
param([switch]$RemoveData)
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
foreach ($p in ".venv", "ui\node_modules", "build", "desktop\node_modules", "desktop\src-tauri\target") { if (Test-Path $p) { Remove-Item $p -Recurse -Force; Write-Host "Removed $p" } }
$data = Join-Path $env:LOCALAPPDATA "ARGUS"
if ($RemoveData) { if (Test-Path $data) { Remove-Item $data -Recurse -Force; Write-Host "Removed $data" } }
elseif (Test-Path $data) { Write-Host "Kept your data in $data (use -RemoveData to delete it)." }
