$ErrorActionPreference = "Stop"
Push-Location (Join-Path $PSScriptRoot "..")
try {
    $python = if ($env:PYTHON_BIN) { $env:PYTHON_BIN } else { "python" }
    & $python -m scripts.python.site_wizard_dispatch @args
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
