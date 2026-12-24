$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
Push-Location $Root
try {
    python -c "from pathlib import Path; from gpb.icon import generate_icon; generate_icon(Path('icon.ico'))"
    pyinstaller `
        --noconfirm `
        --clean `
        --onefile `
        --noconsole `
        --name "GeminiProxyBridge" `
        --icon "icon.ico" `
        bridge.py

    Copy-Item "config.json" "dist\config.json" -Force
    Write-Host "Build complete: $Root\dist\GeminiProxyBridge.exe"
}
finally {
    Pop-Location
}
