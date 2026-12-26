<#  Builds the Windows installer: UI -> frozen service (PyInstaller) -> smoke test -> Tauri/NSIS installer.
    Needs: scripts\Setup.ps1 -Dev, Node.js 22+, Rust (rustup, MSVC toolchain), WebView2 runtime.
    Output: desktop\src-tauri\target\release\bundle\nsis\ARGUS_0.2.0_x64-setup.exe  (UNSIGNED)
    NOTE: this path has not yet been run on Windows by the project. #>
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
Push-Location ui; npm ci; npm run build; if ($LASTEXITCODE) { Pop-Location; throw "UI build failed" }; Pop-Location
& .venv\Scripts\pyinstaller packaging\argus-service.spec --distpath build\service --workpath build\pyi --noconfirm
if ($LASTEXITCODE) { throw "PyInstaller failed" }
& .venv\Scripts\python scripts\smoke_service.py --exe build\service\argus-service\argus-service.exe --face
if ($LASTEXITCODE) { throw "The frozen service failed its smoke test" }
Push-Location desktop; npm install; npx tauri build; $code = $LASTEXITCODE; Pop-Location
if ($code) { throw "Tauri build failed" }
Get-ChildItem desktop\src-tauri\target\release\bundle\nsis\*.exe | ForEach-Object { Write-Host "Installer: $($_.FullName)  (unsigned)" }
