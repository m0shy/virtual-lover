[CmdletBinding()]
param([Parameter(Mandatory)][ValidateSet('Install','Start','Stop','Backup','Restore')][string]$Action)

$ErrorActionPreference = 'Stop'
$root = [IO.Path]::GetFullPath((Split-Path -Parent $PSScriptRoot))
$file = Join-Path $root 'docker-compose.yml'
$project = 'virtual-lover'
$lock = $null
$docker = $null
if (Get-Variable PSNativeCommandUseErrorActionPreference -ErrorAction SilentlyContinue) {
    $PSNativeCommandUseErrorActionPreference = $false
}

function Compose {
    & $docker compose --project-directory $root -f $file -p $project @args
    if ($LASTEXITCODE -ne 0) { throw "Docker Compose failed ($LASTEXITCODE): $($args -join ' ')" }
}

function ImageInfo([string]$Ref) {
    $raw = & $docker image inspect --format '{{json .}}' $Ref
    if ($LASTEXITCODE -ne 0) { throw "Cannot inspect image $Ref" }
    return ($raw | ConvertFrom-Json)
}

function Assert-ProjectOwner {
    $ids = @(& $docker ps -a -q --filter "label=com.docker.compose.project=$project")
    if ($LASTEXITCODE -ne 0) { throw 'Cannot identify existing Compose containers.' }
    $ownedMount = $false
    foreach ($id in $ids) {
        $raw = & $docker inspect --format '{{json .}}' $id
        if ($LASTEXITCODE -ne 0) { throw 'Cannot read Compose container ownership.' }
        $info = $raw | ConvertFrom-Json
        $labels = $info.Config.Labels
        $location = $labels.'com.docker.compose.project.working_dir'
        if (-not $location -or -not [IO.Path]::IsPathRooted($location) -or
            [IO.Path]::GetFullPath($location).TrimEnd('\') -ine $root.TrimEnd('\')) {
            throw 'This project name belongs to another checkout or its ownership cannot be verified. No containers were changed.'
        }
        if ($labels.'com.docker.compose.service' -eq 'astrbot' -and
            ($info.Mounts | Where-Object { $_.Name -ceq "${project}_vl-plugins" -and $_.Destination -ceq '/AstrBot/data/plugins' })) {
            $ownedMount = $true
        }
    }
    $vol = @(& $docker volume ls -q --filter "name=^${project}_vl-plugins$")
    if ($LASTEXITCODE -ne 0) { throw 'Cannot identify the plugin volume.' }
    if ($vol -contains "${project}_vl-plugins") {
        $raw = & $docker volume inspect --format '{{json .}}' "${project}_vl-plugins"
        if ($LASTEXITCODE -ne 0) { throw 'Cannot read plugin volume ownership.' }
        $info = $raw | ConvertFrom-Json
        if ($info.Name -cne "${project}_vl-plugins") { throw 'Unexpected plugin volume identity.' }
        $owner = $info.Labels.'org.virtual-lover.owner'
        if ($owner -cne $env:VL_PROJECT_OWNER -and ($owner -or -not $ownedMount)) {
            throw 'Existing plugin volume ownership cannot be verified. Retain the volume and follow the offline migration guide.'
        }
    }
}

function Assert-IdleWriters {
    $running = Get-NetTCPConnection -State Listen -ErrorAction Stop
    if ($running | Where-Object { $_.LocalPort -in @(5000,6197,9874) }) {
        throw 'Stop optional voice and office processes before taking or restoring a backup.'
    }
}

function Assert-Candidate([string]$Service, [string]$Expected) {
    $ids = @(Compose ps --all -q $Service)
    if ($ids.Count -ne 1 -or $ids[0] -notmatch '^[0-9a-f]{12,64}$') { throw "No unique newly started $Service container" }
    $raw = & $docker inspect --format '{{json .}}' $ids[0]
    if ($LASTEXITCODE -ne 0) { throw "Cannot inspect $Service container" }
    $info = $raw | ConvertFrom-Json
    if ($info.Image -cne $Expected -or -not $info.State.Running -or $info.State.Health.Status -ne 'healthy') {
        throw "Wrong image or unhealthy running container: $Service"
    }
    Write-Host "[OK] $Service container $($info.Id.Substring(0,12)), image $Expected"
}

try {
    $docker = (Get-Command docker.exe -CommandType Application).Source
    $lockId = 'Global\VirtualLoverMaintenance-' + $project
    $lock = New-Object System.Threading.Mutex($false, $lockId)
    try { $held = $lock.WaitOne(0) }
    catch [System.Threading.AbandonedMutexException] { $held = $true }
    if (-not $held) { throw 'Another Virtual-lover maintenance operation is already running.' }

    $context = & $docker context inspect --format '{{.Endpoints.docker.Host}}'
    if ($LASTEXITCODE -ne 0 -or $context -notmatch '^npipe:/{2,4}\./pipe/') { throw 'Select the local Docker Desktop engine.' }
    if ($env:DOCKER_HOST -and $env:DOCKER_HOST -cne $context) { throw 'Unexpected DOCKER_HOST override.' }
    $kind = & $docker info --format '{{.OSType}}/{{.Architecture}}'
    if ($LASTEXITCODE -ne 0 -or $kind -notin @('linux/x86_64','linux/amd64')) { throw 'The audited stack requires a local Linux amd64 Docker engine.' }
    $sha = [Security.Cryptography.SHA256]::Create()
    try {
        $env:VL_PROJECT_OWNER = [BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($root.ToLowerInvariant()))).Replace('-','').ToLowerInvariant()
    } finally { $sha.Dispose() }
    foreach ($name in @('COMPOSE_PROFILES','COMPOSE_ENV_FILES','COMPOSE_FILE','COMPOSE_PROJECT_NAME','COMPOSE_REMOVE_ORPHANS','DOCKER_DEFAULT_PLATFORM')) {
        [Environment]::SetEnvironmentVariable($name, $null, 'Process')
    }
    $env:COMPOSE_PROJECT_NAME = $project
    Assert-ProjectOwner
    if ($Action -eq 'Stop') { Compose stop; exit 0 }

    $env:VL_BUILD_ID = [guid]::NewGuid().ToString('N')
    & (Join-Path $PSScriptRoot 'secure-data.ps1') -Verify
    $effective = (Compose --profile tools config --format json --no-env-resolution | Out-String) | ConvertFrom-Json
    $versions = Get-Content -LiteralPath (Join-Path $root 'docs/upstream-versions.json') -Raw -Encoding UTF8 | ConvertFrom-Json
    $astr = $effective.services.astrbot.build.args.BASE
    $heart = $effective.services.heart.image
    if ($effective.services.'startup-check'.image -cne "$project-tools" -or
        $effective.services.'startup-check'.network_mode -cne 'none' -or
        $effective.services.'startup-check'.pull_policy -cne 'never') {
        throw 'Startup policy must use the local candidate tools image without networking.'
    }
    function Assert-Pin([string]$Actual, [string]$Expected) {
        if ($Expected -notmatch '^[a-z0-9._-]+/[a-z0-9._-]+@sha256:[a-f0-9]{64}$' -or
            $Actual -cnotin @($Expected, ('docker.io/' + $Expected), ('m.daocloud.io/docker.io/' + $Expected))) {
            throw 'Resolved upstream image reference does not match the audited pin.'
        }
    }
    Assert-Pin $astr $versions.astrbot.pinned_image
    Assert-Pin $heart $versions.napcat.pinned_image
    foreach ($service in @('console','office','tools')) {
        Assert-Pin $effective.services.$service.build.args.BASE $versions.python.pinned_image
    }
    if (@($effective.services.console.ports).Count -ne 1 -or
        $effective.services.console.ports[0].host_ip -cne '127.0.0.1' -or
        $effective.services.console.ports[0].target -ne 8080 -or
        $effective.services.console.ports[0].protocol -cne 'tcp' -or
        @($effective.services.PSObject.Properties | Where-Object { $_.Name -ne 'console' -and $_.Value.ports }).Count) {
        throw 'Only the console may publish one IPv4 loopback TCP port.'
    }
    $port = [int]$effective.services.console.ports[0].published
    if ($port -lt 1 -or $port -gt 65535) { throw 'Invalid console port.' }
    if ((Test-Path -LiteralPath (Join-Path $root 'data/.vl-maintenance/.vl-restore-in-progress')) -or
        (Test-Path -LiteralPath (Join-Path $root 'data/.vl-restore-in-progress'))) {
        throw 'Interrupted restore: preserve the transaction and follow SECURITY.md.'
    }

    if ($Action -in @('Backup','Restore')) {
        if ([Console]::IsInputRedirected) { throw 'Backup and restore require a local interactive terminal.' }
        # The interactive prompt runs inside the freshly built container; no password or backup name reaches a shell argument.
        Compose build tools
        if ((ImageInfo "$project-tools").Config.Labels.'org.virtual-lover.build-id' -cne $env:VL_BUILD_ID) {
            throw 'Build identity mismatch for tools.'
        }
        Assert-IdleWriters
        Compose stop console heart astrbot office
        Write-Host 'Stack stopped. Optional programs must remain stopped during maintenance.'
        if ($Action -eq 'Backup') { Compose run --rm --no-deps tools backup.py create --interactive }
        else { Compose run --rm --no-deps tools backup.py restore --interactive }
        Write-Host 'Maintenance completed. Use the normal Start launcher when ready.'
        exit 0
    }

    if (-not (Test-Path -LiteralPath (Join-Path $root 'vendor/verified/plugins'))) {
        throw 'Missing verified components. Use the audited bundle or run scripts/check_plugins.py --materialize --runtime-only.'
    }
    Compose build tools astrbot console office
    Compose pull heart
    $astrImage = ImageInfo "$project-astrbot"
    $console = ImageInfo "$project-console"
    $officeImage = ImageInfo "$project-office"
    $heartUid = (ImageInfo $heart).Id
    foreach ($image in @($astrImage, $console, $officeImage, (ImageInfo "$project-tools"))) {
        if ($image.Config.Labels.'org.virtual-lover.build-id' -cne $env:VL_BUILD_ID) { throw 'Build identity mismatch.' }
    }
    Compose stop console heart astrbot office
    if ($Action -eq 'Install') { Compose run --rm --no-deps -T tools bootstrap.py }
    Compose run --rm --no-deps -T startup-check
    try {
        Compose up -d --no-build --pull never --force-recreate --wait --wait-timeout 360 startup-check astrbot console heart office
        Assert-Candidate 'astrbot' $astrImage.Id
        Assert-Candidate 'console' $console.Id
        Assert-Candidate 'heart' $heartUid
        Assert-Candidate 'office' $officeImage.Id
        $address = 'http://127.0.0.1:' + $port
        $health = Invoke-RestMethod -Uri ($address + '/api/console/healthz') -TimeoutSec 5 -MaximumRedirection 0
        if ($health.ok -ne $true -or $health.build_id -cne $env:VL_BUILD_ID) { throw 'The browser port did not return the new build identity.' }
    } catch {
        try { Compose stop console heart astrbot office }
        catch { Write-Warning 'Could not confirm the failed candidate stopped. Check its containers before retrying.' }
        throw
    }
    Write-Host "[OK] Console build $($health.build_id) at $address"
    Write-Host 'Retrieve the access token locally with scripts\console-token.ps1.'
    exit 0
} catch {
    Write-Host ('[X] ' + $_.Exception.Message)
    exit 1
} finally {
    if ($lock) {
        if ($held) { $lock.ReleaseMutex() }
        $lock.Dispose()
    }
}
