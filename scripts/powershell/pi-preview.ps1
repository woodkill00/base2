$ErrorActionPreference = 'Stop'
$root = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
& python3 (Join-Path $root 'scripts/python/pi_preview.py') @args
exit $LASTEXITCODE
