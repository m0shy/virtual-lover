param([string]$Commit, [string]$PrivateTerms)

$ErrorActionPreference = 'Stop'
$env:PYTHONUTF8 = '1'
$scanArgs = @('-B', (Join-Path $PSScriptRoot 'check_privacy.py'))
if ($Commit) { $scanArgs += @('--commit', $Commit) }
if ($PrivateTerms) { $scanArgs += @('--private-terms', $PrivateTerms) }

foreach ($name in @('py.exe', 'python.exe', 'python3.exe')) {
    $python = Get-Command $name -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $python) { continue }
    $selector = @()
    if ($name -eq 'py.exe') { $selector = @('-3') }
    & $python.Source @selector -B -c 'import sys; sys.exit(sys.version_info < (3, 11))'
    if ($LASTEXITCODE -ne 0) { continue }
    & $python.Source @selector @scanArgs
    exit $LASTEXITCODE
}
Write-Host '[privacy] Python 3.11+ is required. No files were checked.'
exit 2
