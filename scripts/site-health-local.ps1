$ErrorActionPreference = "Stop"
Push-Location (Join-Path $PSScriptRoot "..")
try {
    $python = if ($env:PYTHON_BIN) { $env:PYTHON_BIN } else { "python" }
    & $python -m api.scripts.site_health_local @args
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
