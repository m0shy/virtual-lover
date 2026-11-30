# -*- coding: utf-8 -*-
"""构建管家镜像时，锁定陪伴插件的三项安全默认值。

只改镜像里的副本（/opt/vl/plugins/astrbot_plugin_private_companion/），不改宿主机 vendor/plugins/ 里的
原件；发行包带的仍是原件，用户安装时构建镜像，会在镜像里再打一次这个补丁。补丁打在生成内容清单
（sync_plugins.py --manifest）之前，所以清单记的是打过补丁的版本：老用户升级后，下次启动会自动把
插件目录里的旧版换成这个版本。

  - 私聊的工具档位            full → none     陪伴插件自己追加的工具（递话等）一律不给模型
  - 递话                      开   → 关       窗口级递话总开关和成员递话开关都关掉
  - 网页直读                  开   → 关       不让模型拿着任意链接去读网页

做法和 aiocqhttp 的守卫补丁一样严谨：
  1. 先核对三个文件的 SHA-256 与写在这里的原始值一致。上游换了（哈希对不上）就直接以非零退出码终止
     构建，绝不悄悄跳过——否则新版本可能带着不同的写法，补丁没生效却没人知道。
  2. 精确替换：每一处原文出现的次数必须正好是一次。
  3. 打完补丁，把这三个模块导入进来，断言常量确实变了。

运行：python patch_companion_defaults.py [插件目录，默认 /opt/vl/plugins]
纯函数（apply_patches、patch_tree）的单元测试在 tests/test_companion_patch.py。
"""
from __future__ import annotations

import hashlib
import importlib
import sys
from pathlib import Path

# 下面的 verify() 要导入陪伴插件的模块。别在镜像里留下字节码缓存（同步脚本和它的回归测试都要求镜像里没有 .pyc）。
sys.dont_write_bytecode = True

COMPANION = "astrbot_plugin_private_companion"
DEFAULT_PLUGINS_ROOT = Path("/opt/vl/plugins")


class PatchError(RuntimeError):
    """上游文件与预期不符，或者补丁没有生效。构建到这里就该停下来。"""


class PatchedFile:
    def __init__(self, sha256: str, patched_sha256: str, edits: tuple):
        self.sha256 = sha256                      # 原始文件的 SHA-256
        self.patched_sha256 = patched_sha256      # 打过补丁之后的 SHA-256（用来认出「已经打过」的状态）
        self.edits = edits                        # ((原文, 替换成), ...)

    def apply(self, text: str) -> str:
        return apply_patches(text, self.edits)


# 哈希取自 vendor/plugins/astrbot_plugin_private_companion 里的原件（2026-11-27，LF 行尾）
PATCHES = {
    "companion_v2/conversation/reply_settings.py": PatchedFile(
        "b41481e623105172c7215d2d38fb28aa7493f0285124a4d9dd03417c0f9c7d9d",
        "1bfdbcd44ee98f2fe174cd777d4cb62be2d59aa0821296c23ab62eb3a6d45980",
        (('"private_tool_profile": "full"', '"private_tool_profile": "none"'),),
    ),
    "companion_v2/conversation/relay_settings.py": PatchedFile(
        "03d744170368212d9e8711162442624dbc5d58249d86f1dbe19285c03f097ee7",
        "4bd360c70298d6cdf1e7ce26b824a6c7c38d015ffa579f45ca4cfd1506a9c56c",
        (('"enabled": True', '"enabled": False'),
         ('"member_relay_enabled": True', '"member_relay_enabled": False')),
    ),
    "companion_v2/conversation/web_understanding.py": PatchedFile(
        "bce63cca265bff5b0eb755f48e4eaaa57eec1e8fe3cb675abe1421e4c5d96a6b",
        "c0a82157e54d8fe1511f7f2a40d5729bf2cfa36ee027396e63f04493ac1f265e",
        (('"enabled": True', '"enabled": False'),),
    ),
}

# 打完补丁后要成立的断言：模块 → 对导入进来的模块做的检查
CHECKS = {
    "companion_v2.conversation.reply_settings":
        lambda m: m.PRIVATE_TOOL_DEFAULTS["private_tool_profile"] == "none",
    "companion_v2.conversation.relay_settings":
        lambda m: m.DEFAULTS["enabled"] is False and m.DEFAULTS["member_relay_enabled"] is False,
    "companion_v2.conversation.web_understanding":
        lambda m: m.DEFAULTS["enabled"] is False,
}


def apply_patches(text: str, edits: tuple) -> str:
    """按顺序做精确替换。每一处原文出现的次数必须正好一次，否则抛错，一个字都不改。"""
    for old, new in edits:
        found = text.count(old)
        if found != 1:
            raise PatchError(f"原文 {old!r} 出现了 {found} 次，预期正好 1 次。上游可能变了，先核实再更新补丁")
        text = text.replace(old, new)
    return text


def patch_tree(plugins_root: Path, patches: dict = PATCHES, companion: str = COMPANION) -> list:
    """给 plugins_root/companion 下的文件打补丁，返回这次真正改过的相对路径。"""
    changed = []
    for rel, spec in patches.items():
        path = plugins_root / companion / rel
        try:
            raw = path.read_bytes()
        except OSError as exc:
            raise PatchError(f"读不到 {path}：{exc}") from exc
        digest = hashlib.sha256(raw).hexdigest()
        if digest == spec.patched_sha256:
            continue                                   # 已经是打过补丁的内容
        if digest != spec.sha256:
            raise PatchError(
                f"{path} 的 SHA-256 是 {digest}，与预期 {spec.sha256} 不符。"
                "陪伴插件的上游版本可能变了：先核实这几处默认值的写法，再更新本脚本里的哈希和替换规则")
        patched = spec.apply(raw.decode("utf-8"))
        path.write_bytes(patched.encode("utf-8"))
        if hashlib.sha256(path.read_bytes()).hexdigest() != spec.patched_sha256:
            raise PatchError(f"{path} 打完补丁后的内容与预期不符")
        changed.append(rel)
    return changed


def verify(plugins_root: Path, companion: str = COMPANION, checks: dict = CHECKS) -> None:
    """把三个模块导入进来，断言常量确实是补丁之后的值。"""
    sys.path.insert(0, str(plugins_root / companion))
    for module_name, check in checks.items():
        try:
            module = importlib.import_module(module_name)
        except Exception as exc:
            raise PatchError(f"导入 {module_name} 失败，没法确认补丁生效：{exc!r}") from exc
        try:
            ok = bool(check(module))
        except Exception as exc:
            raise PatchError(f"检查 {module_name} 时出错：{exc!r}") from exc
        if not ok:
            raise PatchError(f"{module_name} 里的默认值不是补丁之后的值，补丁没有生效")
        print(f"[Virtual-lover] 陪伴插件默认值已核实：{module_name}", flush=True)


def main(argv: list) -> int:
    plugins_root = Path(argv[1]) if len(argv) > 1 else DEFAULT_PLUGINS_ROOT
    try:
        changed = patch_tree(plugins_root)
        verify(plugins_root)
    except PatchError as exc:
        print(f"[Virtual-lover] [X] 陪伴插件默认值补丁失败：{exc}", file=sys.stderr, flush=True)
        return 1
    for rel in changed:
        print(f"[Virtual-lover] 陪伴插件默认值已锁定：{COMPANION}/{rel}", flush=True)
    if not changed:
        print("[Virtual-lover] 陪伴插件默认值：已经是锁定后的内容", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
