#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Lexi 单实例锁：同一个知识库同时只允许一个 Lexi 窗口写入。

跨平台实现：
- Windows：named mutex（进程退出时系统自动释放）
- macOS / Linux：fcntl 文件锁 + PID 校验（进程退出时自动释放）

遗留 API 保留向后兼容。
"""

from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path

import lexi_platform

_HOLDER: "SingleInstanceLock | None" = None


def _vault_name(vault: Path) -> str:
    """从知识库路径生成稳定、简洁的锁名。"""
    normalized = os.path.normcase(str(Path(vault).resolve()))
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:24]
    return f"vault-{digest}"


class SingleInstanceLock:
    """包装 lexi_platform 单实例 API 的兼容类。"""

    def __init__(self, vault: Path, name_suffix: str = "") -> None:
        self.vault = Path(vault).resolve()
        self.name_suffix = name_suffix
        self._name = _vault_name(self.vault)
        if name_suffix:
            self._name += f"-{name_suffix}"
        self.acquired = False

    def acquire(self) -> bool:
        if self.acquired:
            return True
        ok = lexi_platform.acquire_single_instance(self._name)
        self.acquired = ok
        return ok

    def release(self) -> None:
        if not self.acquired:
            return
        lexi_platform.release_single_instance(self._name)
        self.acquired = False

    def __del__(self) -> None:  # pragma: no cover
        try:
            self.release()
        except Exception:
            pass


def acquire_single_instance(vault: Path) -> bool:
    """主程序启动时调用；若同一库已有 Lexi 在运行则返回 False。"""
    global _HOLDER
    if _HOLDER is not None and _HOLDER.acquired:
        return True
    lock = SingleInstanceLock(vault)
    if not lock.acquire():
        return False
    _HOLDER = lock
    return True


def release_single_instance() -> bool:
    """提权重启前释放；返回是否原本持有锁。"""
    global _HOLDER
    if _HOLDER is None or not _HOLDER.acquired:
        return False
    _HOLDER.release()
    _HOLDER = None
    return True


def has_single_instance_lock() -> bool:
    return bool(_HOLDER is not None and _HOLDER.acquired)


def show_already_running_message(vault: Path) -> None:
    text = (
        "Lexi 已经在这个知识库中运行。\n\n"
        "请切换到已打开的 Lexi 窗口；同时打开两个窗口可能互相覆盖整理进度。\n\n"
        f"{Path(vault).resolve()}"
    )
    lexi_platform.show_message("Lexi", text)