<#  Rebuilds the local environment from scratch. Keeps your templates, settings and saved history
    (they live in %LOCALAPPDATA%\ARGUS, not in this folder).   Usage:  scripts\Repair.ps1 [-Dev] #>
param([switch]$Dev)
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
foreach ($p in ".venv", "ui\node_modules", "build", "desktop\node_modules") { if (Test-Path $p) { Remove-Item $p -Recurse -Force } }
& "$PSScriptRoot\Setup.ps1" -Dev:$Dev
