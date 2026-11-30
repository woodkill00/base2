$ErrorActionPreference = 'Stop'
$script = Join-Path $PSScriptRoot '../python/pr_ci_diagnostics.py'
if (Get-Command python3 -ErrorAction SilentlyContinue) {
    & python3 $script @args
} elseif (Get-Command python -ErrorAction SilentlyContinue) {
    & python $script @args
} else {
    throw 'Python 3 is required for PR CI diagnostics.'
}
exit $LASTEXITCODE
