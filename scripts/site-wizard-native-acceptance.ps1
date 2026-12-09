$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Push-Location $root
try {
    & (Join-Path $root '.venv/Scripts/python.exe') -m scripts.python.site_wizard_native_acceptance @args
    $exitCode = $LASTEXITCODE
} finally {
    Pop-Location
}
exit $exitCode
