[CmdletBinding()]
param([switch]$Reset)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$path = Join-Path $root 'data/config/console.json'
try {
    foreach ($rel in @('data', 'data/config', 'data/config/console.json')) {
        $item = Get-Item -LiteralPath (Join-Path $root $rel) -Force
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Configuration link refused.' }
    }
    $raw = [IO.File]::ReadAllText($path)
    if (-not $raw.TrimStart().StartsWith('{')) { throw 'Configuration is not a JSON object.' }
    $cfg = ConvertFrom-Json -InputObject $raw
    if (-not $cfg -or -not $cfg.PSObject.Properties['onebot_token']) { throw 'Console is not initialized.' }
    if ($Reset) {
        Write-Host 'Stop the stack before resetting; this replaces the current token and invalidates browser sessions.'
        if ((Read-Host 'Type RESET to continue') -cne 'RESET') { exit 1 }
        $bytes = New-Object byte[] 32
        $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
        try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
        $token = [Convert]::ToBase64String($bytes).TrimEnd('=').Replace('+','-').Replace('/','_')
        $cfg | Add-Member -NotePropertyName 'access_token' -NotePropertyValue $token -Force
        $cfg.PSObject.Properties.Remove('access_token_is_initial')
        $tmp = Join-Path (Split-Path -Parent $path) ('.vl-token-' + [guid]::NewGuid().ToString('N'))
        try {
            [IO.File]::WriteAllText($tmp, (($cfg | ConvertTo-Json -Depth 50) + "`n"), [Text.UTF8Encoding]::new($false))
            if ([IO.File]::ReadAllText($path) -cne $raw) { throw 'Configuration changed; stopped before replacing it.' }
            [IO.File]::Replace($tmp, $path, $null)
        } finally { if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp } }
    }
    $initial = $cfg.PSObject.Properties['access_token_is_initial']
    if (($initial -and ($initial.Value -isnot [bool] -or $initial.Value)) -or
        $cfg.access_token -isnot [string] -or $cfg.access_token -cnotmatch '\A[!-~]{16,64}\z') {
        throw 'Missing, legacy, or invalid console access token.'
    }
    # Write to the operator's host, not the pipeline or the batch command line.
    Write-Host ('Console access token: ' + $cfg.access_token)
} catch {
    Write-Host '[X] Cannot read or replace console access token. Check local config; invalid JSON is never replaced.'
    exit 1
}
