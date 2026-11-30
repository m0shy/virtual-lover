"""Generate or verify the 12 Windows entry points (GBK, CRLF)."""
from __future__ import annotations

import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = '@chcp 936 >nul\n@echo off\nsetlocal DisableDelayedExpansion\n'
PS = '"%SystemRoot%\\System32\\WindowsPowerShell\\v1.0\\powershell.exe" -NoProfile'
LAUNCHERS = {f"{name}.bat": f'{PS} -File "%~dp0scripts\\stack.ps1" -Action {action}'
             for name, action in (("安装", "Install"), ("启动", "Start"), ("停止", "Stop"),
                                  ("备份", "Backup"), ("恢复", "Restore"))}
LAUNCHERS.update({
    "可选功能/启动大脑.bat": 'echo [X] 本机模型启动已停用，需先核验程序和模型。\nexit /b 1',
    "可选功能/启动语音.bat": 'echo [X] 本地语音启动已停用，需先核验程序和权重。\nexit /b 1',
    "可选功能/启动电脑助手.bat": 'echo [X] 通用电脑助手已停用。轻办公随新版容器启动。\nexit /b 1',
    "可选功能/停止可选功能.bat": 'echo [X] 如仍在运行旧版可选程序，请在原窗口正常退出。此入口不按端口或 PID 杀进程。\nexit /b 1',
    "scripts/wait-docker.bat": 'echo [X] 请先启动 Docker Desktop，再运行安装或启动入口。\nexit /b 1',
    "scripts/check-secrets.bat": f'{PS} -File "%~dp0check-secrets.ps1"',
    "scripts/打包.bat": 'py -3 "%~dp0build_release.py"',
})


def launcher(command: str) -> bytes:
    return (BASE + command + '\nexit /b %ERRORLEVEL%\n').replace('\n', '\r\n').encode('gbk')


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    drift = []
    for rel, command in LAUNCHERS.items():
        path, expected = ROOT / rel, launcher(command)
        if args.check:
            if not path.is_file() or path.read_bytes() != expected:
                drift.append(rel)
        else:
            path.write_bytes(expected)
    if drift:
        print('[X] Regenerate launchers: ' + ', '.join(drift))
        return 1
    print(f'[OK] {len(LAUNCHERS)} launchers ' + ('verified' if args.check else 'generated'))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
