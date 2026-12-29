#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Lexi 平台抽象层 — 统一 Windows / macOS / Linux 的差异。

本模块是 Lexi 唯一的平台判断入口。所有其他模块通过本模块获取运行
平台信息，不直接检查 `sys.platform`、`os.name` 或调用 `ctypes`。

导出：
- `current()` → PlatformInfo  当前平台的完整信息
- `PLATFORM` → PlatformInfo  模块级便捷常量
- 条件函数：`is_windows()` / `is_macos()` / `is_linux()`
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable


# ---------------------------------------------------------------------------
# 平台检测
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class PlatformInfo:
    """关于当前运行平台的不可变快照。"""

    system: str  # "Windows" / "Darwin" / "Linux"
    is_windows: bool
    is_macos: bool
    is_linux: bool
    # 字体
    ui_font: str  # 适合中文 UI 的无衬线字体
    title_font: str  # 标题字体（英文优先）
    mono_font: str  # 等宽字体
    # DSH 相关
    dsh_cli_name: str  # CLI 启动脚本名
    dsh_exe_name: str  # Electron 可执行文件名
    # 路径约定（均为常量，不要求这些路径实际存在）
    local_share_dir: Path  # 存放 Lexi 图标等本地资源的目录

    def __repr__(self) -> str:
        return f"PlatformInfo({self.system})"


def _build() -> PlatformInfo:
    """推断当前平台；总是在模块导入时计算一次。"""
    system = sys.platform
    if system == "win32":
        local_data = os.environ.get("LOCALAPPDATA")
        return PlatformInfo(
            system="Windows",
            is_windows=True,
            is_macos=False,
            is_linux=False,
            ui_font="Microsoft YaHei UI",
            title_font="Segoe UI",
            mono_font="Cascadia Code",
            dsh_cli_name="dsh.cmd",
            dsh_exe_name="DeepSeek Harness.exe",
            local_share_dir=(
                Path(local_data) / "Lexi"
                if local_data
                else Path.home() / ".local" / "share" / "Lexi"
            ),
        )
    elif system == "darwin":
        return PlatformInfo(
            system="Darwin",
            is_windows=False,
            is_macos=True,
            is_linux=False,
            ui_font="PingFang SC",
            title_font="SF Pro Display",
            mono_font="SF Mono",
            dsh_cli_name="dsh",
            dsh_exe_name="DeepSeek Harness",
            local_share_dir=Path.home()
            / "Library"
            / "Application Support"
            / "Lexi",
        )
    else:
        # Linux 以及其他类 Unix
        return PlatformInfo(
            system="Linux",
            is_windows=False,
            is_macos=False,
            is_linux=True,
            ui_font="Noto Sans CJK SC",
            title_font="Inter",
            mono_font="JetBrains Mono",
            dsh_cli_name="dsh",
            dsh_exe_name="deepseek-harness",
            local_share_dir=Path.home() / ".local" / "share" / "Lexi",
        )


PLATFORM = _build()


# ---------------------------------------------------------------------------
# 便捷条件函数
# ---------------------------------------------------------------------------

def is_windows() -> bool:
    return PLATFORM.is_windows


def is_macos() -> bool:
    return PLATFORM.is_macos


def is_linux() -> bool:
    return PLATFORM.is_linux


def current() -> PlatformInfo:
    return PLATFORM


# ---------------------------------------------------------------------------
# DSH 路径探测
# ---------------------------------------------------------------------------


def _resolve_exe_sibling(
    cli_path: Path, fallback_name: str
) -> tuple[Path, Path] | None:
    """从 CLI 路径向上找到 resources 目录，并返回 (exe, cli_js)。"""
    try:
        resources = cli_path.resolve().parents[3]
    except IndexError:
        return None
    exe = resources.parent / PLATFORM.dsh_exe_name
    cli_js = (
        resources
        / "app.asar"
        / "dsh"
        / "node_modules"
        / "@deepseek-ai"
        / "dsh-desktop-host"
        / "lib"
        / "cli.js"
    )
    if exe.is_file() and (resources / "app.asar").is_file():
        return exe, cli_js
    return None


def find_dsh_paths() -> tuple[Path, Path]:
    """定位 DSH Electron 可执行文件和 headless CLI 脚本。

    返回 (可执行文件路径, cli.js 路径)。两个路径可能位于 app.asar
    虚拟文件系统中，Python 无法直接打开 cli.js，这是正常的。
    """
    candidates: list[Path] = []

    env_cli = os.environ.get("DSH_CLI")
    if env_cli:
        candidates.append(Path(env_cli))

    which = shutil.which(PLATFORM.dsh_cli_name)
    if which:
        candidates.append(Path(which))

    # 平台特定的默认安装路径
    if is_windows():
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            candidates.append(
                Path(local_app_data)
                / "Programs"
                / "DeepSeek Harness"
                / "resources"
                / "runtime"
                / "cli"
                / "bin"
                / "dsh.cmd"
            )
    elif is_macos():
        candidates.append(
            Path("/Applications/DeepSeek Harness.app")
            / "Contents"
            / "Resources"
            / "runtime"
            / "cli"
            / "bin"
            / "dsh"
        )
    else:
        candidates.append(
            Path("/opt/DeepSeek Harness/resources/runtime/cli/bin/dsh")
        )

    for cmd_path in candidates:
        if not cmd_path.is_file():
            continue
        result = _resolve_exe_sibling(cmd_path, PLATFORM.dsh_exe_name)
        if result is not None:
            return result

    raise RuntimeError(
        f"找不到 DeepSeek Harness 的 headless CLI。"
        f"请确认 DSH 桌面端已安装，或设置环境变量 DSH_CLI 指向 {PLATFORM.dsh_cli_name}。"
    )


# ---------------------------------------------------------------------------
# 子进程旗标
# ---------------------------------------------------------------------------


def subprocess_flags() -> dict:
    """返回应传入 subprocess.run / Popen 的额外旗标。

    Windows 上包含 CREATE_NO_WINDOW，避免弹出控制台窗口。
    macOS / Linux 返回空字典。
    """
    if is_windows():
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
    return {}


# ---------------------------------------------------------------------------
# 进程树终止
# ---------------------------------------------------------------------------


def kill_process_tree(pid: int) -> None:
    """终止进程及其所有子进程（尽力而为，不保证原子性）。"""
    if is_windows():
        try:
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                check=False,
            )
            return
        except (OSError, subprocess.SubprocessError):
            pass
    # Unix 通用回退：SIGKILL 到单个进程；子进程由 init 接管后清理
    try:
        os.kill(pid, 9)
    except OSError:
        pass


# ---------------------------------------------------------------------------
# 单实例锁
# ---------------------------------------------------------------------------


def acquire_single_instance(name: str) -> bool:
    """尝试获取命名单实例锁。成功返回 True，已被占用返回 False。

    Windows 使用 named mutex；macOS / Linux 使用基于 PID 文件的 fcntl
    锁；进程退出或崩溃时由操作系统自动释放。

    `name` 应为 1-80 字符的 ASCII 标识符，只用于区分不同应用。
    """
    if is_windows():
        return _acquire_windows_mutex(name)
    return _acquire_unix_lockfile(name)


def release_single_instance(name: str) -> None:
    """释放先前通过 acquire_single_instance 获取的锁。"""
    if is_windows():
        _release_windows_mutex(name)
    else:
        _release_unix_lockfile(name)


# ---- Windows named mutex ------------------------------------------------


_WIN32_MUTEX_HANDLES: dict[str, object] = {}


def _acquire_windows_mutex(name: str) -> bool:
    import ctypes

    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_bool,
            ctypes.c_wchar_p,
        ]
        kernel32.CreateMutexW.restype = ctypes.c_void_p
    except Exception:
        return True  # 无法调用 Win32 API 时宁可允许启动

    mutex_name = f"Local\\Lexi-{name}"
    handle = kernel32.CreateMutexW(None, False, mutex_name)
    error = ctypes.get_last_error()
    if not handle:
        return True
    # ERROR_ALREADY_EXISTS = 183
    if error == 183:
        kernel32.CloseHandle(handle)
        return False
    _WIN32_MUTEX_HANDLES[name] = handle
    return True


def _release_windows_mutex(name: str) -> None:
    import ctypes

    handle = _WIN32_MUTEX_HANDLES.pop(name, None)
    if handle is not None:
        try:
            ctypes.WinDLL("kernel32", use_last_error=True).CloseHandle(handle)
        except Exception:
            pass


# ---- Unix PID 文件 + fcntl 锁 -----------------------------------------


_UNIX_LOCK_FDS: dict[str, int] = {}


def _unix_lock_dir() -> Path:
    """返回存放 Unix 锁文件 & PID 文件的目录。"""
    if is_macos():
        base = Path.home() / "Library" / "Application Support" / "Lexi" / "locks"
    else:
        xdg_runtime = os.environ.get("XDG_RUNTIME_DIR")
        if xdg_runtime:
            base = Path(xdg_runtime) / "Lexi" / "locks"
        else:
            base = Path.home() / ".lexi" / "locks"
    base.mkdir(parents=True, exist_ok=True)
    return base


def _acquire_unix_lockfile(name: str) -> bool:
    """使用 fcntl.flock 在锁文件上获取排他锁，并写入 PID。

    进程退出或崩溃时锁自动释放；旧 PID 已死的锁会被抢占。
    """
    import fcntl
    import struct

    lock_dir = _unix_lock_dir()
    lock_path = lock_dir / f"{name}.lock"

    try:
        fd = os.open(str(lock_path), os.O_RDWR | os.O_CREAT, 0o644)
    except OSError:
        return True  # 打不开锁文件时宁可允许启动

    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (BlockingIOError, OSError):
        # 已锁——检查持有进程是否还活着
        try:
            data = os.read(fd, 64)
            old_pid = struct.unpack(">I", data[:4])[0] if len(data) >= 4 else 0
        except Exception:
            old_pid = 0
        if old_pid > 0:
            try:
                os.kill(old_pid, 0)
            except OSError:
                # 旧进程已死——尝试获取锁
                try:
                    os.lseek(fd, 0, os.SEEK_SET)
                    os.ftruncate(fd, 0)
                    if fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB) == 0:
                        pass  # 成功抢占
                    else:
                        os.close(fd)
                        return False
                except OSError:
                    os.close(fd)
                    return True  # 抢救失败，宁可允许启动
            else:
                os.close(fd)
                return False  # 旧进程还活着
        else:
            os.close(fd)
            return False  # 被未知进程锁定

    # 写入当前 PID
    try:
        os.lseek(fd, 0, os.SEEK_SET)
        os.ftruncate(fd, 0)
        os.write(fd, struct.pack(">I", os.getpid()))
    except OSError:
        pass

    _UNIX_LOCK_FDS[name] = fd
    return True


def _release_unix_lockfile(name: str) -> None:
    fd = _UNIX_LOCK_FDS.pop(name, None)
    if fd is not None:
        try:
            os.close(fd)
        except OSError:
            pass


# ---------------------------------------------------------------------------
# UI 工具
# ---------------------------------------------------------------------------


def show_message(title: str, text: str) -> None:
    """用系统原生方式显示一个消息对话框。"""
    if is_windows():
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, text, title, 0x00000040)
            return
        except Exception:
            pass
    # 回退到 stderr（GUI 不可用或不是 Windows）
    sys.stderr.write(f"[{title}] {text}\n")


def enable_window_rounding(_window: object) -> None:
    """应用平台特定的窗口圆角（macOS 已有原生圆角，无需额外操作）。"""
    if not is_windows():
        return
    try:
        import ctypes

        # 获取窗口句柄
        winfo_id = getattr(_window, "winfo_id", None)
        if winfo_id is None:
            return
        hwnd = ctypes.windll.user32.GetParent(winfo_id())
        if not hwnd:
            hwnd = winfo_id()
        preference = ctypes.c_int(2)  # DWMWCP_ROUND
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            hwnd, 33, ctypes.byref(preference), ctypes.sizeof(preference)
        )
    except Exception:
        pass


def get_screen_size() -> tuple[int, int]:
    """返回主屏幕的像素尺寸。"""
    if is_windows():
        try:
            import ctypes

            return (
                ctypes.windll.user32.GetSystemMetrics(0),
                ctypes.windll.user32.GetSystemMetrics(1),
            )
        except Exception:
            pass
    # macOS/Linux fallback via tkinter
    try:
        import tkinter

        root = tkinter.Tk()
        root.withdraw()
        w = root.winfo_screenwidth()
        h = root.winfo_screenheight()
        root.destroy()
        return w, h
    except Exception:
        return 1920, 1080


# ---------------------------------------------------------------------------
# Obsidian 路径
# ---------------------------------------------------------------------------


def find_obsidian_path() -> Path | None:
    """查找 Obsidian 可执行文件路径；找不到返回 None。"""
    candidates: list[Path] = []

    env = os.environ.get("OBSIDIAN_EXE")
    if env:
        candidates.append(Path(env))

    if is_windows():
        which = shutil.which("Obsidian.exe")
        if which:
            candidates.append(Path(which))
        for var in ("LOCALAPPDATA", "ProgramFiles", "ProgramFiles(x86)"):
            base = os.environ.get(var)
            if not base:
                continue
            base_path = Path(base)
            candidates.append(base_path / "Obsidian" / "Obsidian.exe")
            candidates.append(base_path / "Programs" / "obsidian" / "Obsidian.exe")
    elif is_macos():
        candidates.append(
            Path("/Applications/Obsidian.app/Contents/MacOS/Obsidian")
        )
        which = shutil.which("obsidian")
        if which:
            candidates.append(Path(which))
    else:
        which = shutil.which("obsidian")
        if which:
            candidates.append(Path(which))

    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


# ---------------------------------------------------------------------------
# 图标部署
# ---------------------------------------------------------------------------


def deploy_icon(source_ico: Path) -> Path:
    """把图标复制到平台标准的本地应用目录。返回可用的图标路径。

    在 macOS 上 .ico 格式也能被 tkinter iconbitmap 接受。
    """
    dest = PLATFORM.local_share_dir / source_ico.name
    try:
        if not source_ico.is_file():
            return source_ico
        dest_dir = PLATFORM.local_share_dir
        dest_dir.mkdir(parents=True, exist_ok=True)
        if dest.is_file() and dest.read_bytes() == source_ico.read_bytes():
            return dest
        shutil.copy2(source_ico, dest)
        return dest
    except OSError:
        return source_ico