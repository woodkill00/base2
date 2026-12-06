$ErrorActionPreference = 'Stop'
$entry = Join-Path $PSScriptRoot 'python/ci_recovery_shadow.py'
& python $entry @args
exit $LASTEXITCODE
