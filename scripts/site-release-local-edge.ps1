$ErrorActionPreference = "Stop"
Push-Location (Join-Path $PSScriptRoot "..")
try {
    $python = if ($env:PYTHON_BIN) { $env:PYTHON_BIN } else { "python" }
    & $python -m api.site_release_local_app @args
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
