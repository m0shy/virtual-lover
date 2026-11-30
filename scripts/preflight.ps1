# Pre-flight checks for a fresh Windows machine. Best-effort: warnings do not abort the installer;
# the actual Docker wait/build steps still report hard failures.

$ErrorActionPreference = "Continue"
Write-Output "[preflight] checking Docker/WSL/disk..."

$freeGb = 0
try {
  $drive = (Get-Item $PSScriptRoot).PSDrive
  $freeGb = [math]::Round($drive.Free / 1GB, 1)
  if ($freeGb -lt 5) { Write-Output "[!] C: 只剩 $freeGb GB，构建镜像建议至少留 5 GB" }
  else { Write-Output "[OK] 磁盘剩余 $freeGb GB" }
} catch { Write-Output "[!] 读不到磁盘剩余空间，继续" }

try {
  $wsl = Get-Command wsl.exe -ErrorAction SilentlyContinue
  if (-not $wsl) { Write-Output "[!] 没有找到 wsl.exe；Docker Desktop 的 WSL2 后端需要它" }
  else {
    $status = & wsl.exe --status 2>&1 | Out-String
    if ($status -match "未安装|not installed|no installed distributions") {
      Write-Output "[!] WSL 似乎还没有可用发行版；Docker Desktop 可能要求先启用 WSL2"
    } else { Write-Output "[OK] WSL 可用" }
  }
} catch { Write-Output "[!] 检查 WSL 失败，继续" }

try {
  $cpu = Get-CimInstance Win32_Processor | Select-Object -First 1
  if ($cpu.VirtualizationFirmwareEnabled -eq $false) {
    Write-Output "[!] BIOS 里可能没开虚拟化（VT-x/AMD-V）；Docker Desktop 需要它"
  } else { Write-Output "[OK] 虚拟化固件状态正常" }
} catch { Write-Output "[!] 读不到虚拟化状态，继续" }

Write-Output "[preflight] 完成——如果上面有 [!]，按提示处理后再运行安装。"
