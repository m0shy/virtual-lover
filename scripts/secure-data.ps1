[CmdletBinding(DefaultParameterSetName = 'Review')]
param(
    [Parameter(ParameterSetName = 'Review')][switch]$Verify,
    [Parameter(Mandatory, ParameterSetName = 'Apply')][switch]$ProtectData
)

$ErrorActionPreference = 'Stop'
$root = [IO.Path]::GetFullPath((Split-Path -Parent $PSScriptRoot))
$me = [Security.Principal.WindowsIdentity]::GetCurrent().User
$trusted = @($me.Value, 'S-1-5-18', 'S-1-5-32-544')
$trustedInstaller = 'S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464'
$replaceBits = 64 -bor 256 -bor 65536 -bor 262144 -bor 524288 -bor 0x10000000 -bor 0x40000000
$writeBits = $replaceBits -bor 2 -bor 4 -bor 16
$access = [Security.AccessControl.AccessControlSections]::Access
$reviewSections = $access -bor [Security.AccessControl.AccessControlSections]::Owner

function PlainItem([string]$Path) {
    $item = Get-Item -LiteralPath $Path -Force
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "Reparse point refused: $Path" }
    return $item
}

function Items([string]$Path) {
    $item = PlainItem $Path
    $item
    if ($item.PSIsContainer) {
        foreach ($child in Get-ChildItem -LiteralPath $item.FullName -Force) { Items $child.FullName }
    }
}

function Read-Access([IO.FileSystemInfo]$Item, [Security.AccessControl.AccessControlSections]$Sections) {
    if ($PSVersionTable.PSEdition -eq 'Desktop') { return $Item.GetAccessControl($Sections) }
    return [IO.FileSystemAclExtensions]::GetAccessControl($Item, $Sections)
}

function Review([IO.FileSystemInfo]$Item, [bool]$Private, [bool]$Ancestor = $false) {
    $acl = Read-Access $Item $reviewSections
    $descriptor = [Security.AccessControl.RawSecurityDescriptor]::new($acl.GetSecurityDescriptorBinaryForm(), 0)
    if ($null -eq $descriptor.DiscretionaryAcl) { throw "Missing discretionary ACL: $($Item.FullName)" }
    $approved = if ($Ancestor) { $trusted + $trustedInstaller } else { $trusted }
    $bits = if ($Ancestor) { $replaceBits } else { $writeBits }
    $owner = $acl.GetOwner([Security.Principal.SecurityIdentifier])
    if ($owner.Value -notin $approved) { throw "Unexpected ACL owner $($owner.Value): $($Item.FullName)" }
    foreach ($rule in $acl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])) {
        if ($rule.PropagationFlags -band [Security.AccessControl.PropagationFlags]::InheritOnly) { continue }
        if ($rule.AccessControlType -eq 'Allow' -and $rule.IdentityReference.Value -notin $approved -and
                ($Private -or ($rule.FileSystemRights -band $bits))) {
            throw "Unapproved ACL allow $($rule.IdentityReference.Value) ($($rule.FileSystemRights)): $($Item.FullName)"
        }
    }
}

function Check-Ancestors {
    if ([IO.Path]::GetPathRoot($root) -notmatch '^[A-Za-z]:\\$') { throw 'Use a trusted local Windows directory.' }
    $parents = [Collections.Generic.Stack[string]]::new()
    $parent = [IO.DirectoryInfo]::new($root).Parent
    while ($null -ne $parent) {
        $parents.Push($parent.FullName)
        $parent = $parent.Parent
    }
    foreach ($path in $parents) { Review (PlainItem $path) $false $true }
    Review (PlainItem $root) $false
}

function Check-ProgramPath([string]$Relative, [bool]$Recursive = $true) {
    $path = $root
    foreach ($segment in $Relative.Split('/')) {
        $path = Join-Path $path $segment
        $item = PlainItem $path
        if ($programPaths.Add($path)) { Review $item $false }
    }
    if ($Recursive -and $item.PSIsContainer) {
        foreach ($child in Get-ChildItem -LiteralPath $path -Force) {
            foreach ($entry in Items $child.FullName) { Review $entry $false }
        }
    }
}

function Protect([IO.FileSystemInfo]$Item, [bool]$Top) {
    if ((Read-Access $Item $reviewSections).GetOwner([Security.Principal.SecurityIdentifier]).Value -notin $trusted) {
        throw "Unexpected ACL owner: $($Item.FullName)"
    }
    # Read and write only the DACL. Set-Acl may also try to apply the owner's audit descriptor.
    $acl = Read-Access $Item $access
    if ($Top) { $acl.SetAccessRuleProtection($true, $false) }
    foreach ($rule in $acl.GetAccessRules($true, $false, [Security.Principal.SecurityIdentifier])) {
        $acl.RemoveAccessRuleSpecific($rule)
    }
    if ($Top) {
        $inherit = if ($Item.PSIsContainer) { 'ContainerInherit, ObjectInherit' } else { 'None' }
        foreach ($sid in $trusted) {
            $rule = [Security.AccessControl.FileSystemAccessRule]::new(
                [Security.Principal.SecurityIdentifier]::new($sid), 'FullControl', $inherit, 'None', 'Allow')
            $acl.AddAccessRule($rule)
        }
    } else { $acl.SetAccessRuleProtection($false, $false) }
    if ($PSVersionTable.PSEdition -eq 'Desktop') { $Item.SetAccessControl($acl) }
    else { [IO.FileSystemAclExtensions]::SetAccessControl($Item, $acl) }
}

Check-Ancestors
$privateDirs = @((Join-Path $root 'data'), (Join-Path $root 'backups'))
$privateRoots = $privateDirs
$envFile = Join-Path $root '.env'
$rootItems = @(Get-ChildItem -LiteralPath $root -Force)
if ($rootItems.Name -contains '.env') {
    if ((PlainItem $envFile).PSIsContainer) { throw '.env must be a regular file.' }
    $privateRoots += $envFile
}

foreach ($path in $privateDirs) {
    if ($ProtectData -and -not (Test-Path -LiteralPath $path)) { [IO.Directory]::CreateDirectory($path) | Out-Null }
    if (-not (Test-Path -LiteralPath $path)) { throw 'Private directories missing. Run secure-data.ps1 -ProtectData deliberately before first installation.' }
    if (-not (PlainItem $path).PSIsContainer) { throw "Not a directory: $path" }
}

if ($ProtectData) {
    # Deliberate owner action only. Enumerate all paths and owners before changing any ACL.
    $entries = @(foreach ($path in $privateRoots) { Items $path })
    foreach ($item in $entries) {
        if ((Read-Access $item $reviewSections).GetOwner([Security.Principal.SecurityIdentifier]).Value -notin $trusted) {
            throw "Unexpected ACL owner: $($item.FullName)"
        }
    }
    foreach ($item in $entries) { Protect $item ($item.FullName -in $privateRoots) }
}

foreach ($path in $privateRoots) {
    foreach ($item in Items $path) { Review $item $true }
}
if ($ProtectData) { Write-Host "[OK] Data ACLs verified for $($me.Value)"; return }

$programPaths = [Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
$program = @('docker-compose.yml', '.dockerignore', 'scripts', 'docker', 'docs/upstream-versions.json',
    'vendor/manifest.json', 'vendor/patches', 'vendor/verified/plugins', 'src/guard', 'src/qq_native', 'src/dsh',
    'src/console/Dockerfile', 'src/console/Dockerfile.dockerignore', 'src/console/requirements.lock',
    'src/console/VERSION', 'src/console/upstream-versions.json', 'src/console/web/dist', 'src/console/web/src',
    'src/console/web/public', 'src/console/web/package.json', 'src/console/web/package-lock.json', 'src/console/web/vite.config.ts')
$program += @($rootItems | Where-Object { $_.Extension -eq '.bat' } | ForEach-Object Name)
$program += @($rootItems.Name | Where-Object { $_ -in @('.git', '.githooks', '.github', '.gitattributes', 'requirements-dev.lock',
    ([string][char]0x53EF + [char]0x9009 + [char]0x529F + [char]0x80FD)) })
Check-ProgramPath 'src/console' $false
$program += @(Get-ChildItem -LiteralPath (Join-Path $root 'src/console') -Force -Filter '*.py' |
    ForEach-Object { 'src/console/' + $_.Name })
foreach ($rel in $program) { Check-ProgramPath $rel }
Write-Host "[OK] Checked program and private data ACLs for $($me.Value)"
