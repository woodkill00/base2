$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
& (Join-Path $root '.venv/Scripts/python.exe') (Join-Path $root 'scripts/python/site_wizard_preview.py') @args
exit $LASTEXITCODE
