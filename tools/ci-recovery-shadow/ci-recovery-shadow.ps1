$ErrorActionPreference = 'Stop'
$entry = Join-Path $PSScriptRoot 'ci_recovery_shadow.py'
& python $entry @args
exit $LASTEXITCODE
