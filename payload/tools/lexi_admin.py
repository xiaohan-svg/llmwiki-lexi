#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Windows 管理员权限检测与 UAC 重新启动请求。

Lexi 的 DSH 凭据读取在某些 Windows 安装上依赖管理员令牌（普通权限会报
AUTH: Authentication Fails / API key invalid）。本模块只负责检测和请求
Windows 的 runas 动词；它不修改文件、不读取任何凭据。
"""

from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
from pathlib import Path

SW_SHOWNORMAL = 1
CONFIG_RELATIVE = Path(".llmwiki") / "lexi_config.json"


def is_admin() -> bool:
    """当前进程是否以管理员令牌运行（非 Windows 返回 True）。"""
    if os.name != "nt":
        return True
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def default_script_path() -> Path:
    """定位用于重启的 Lexi 入口脚本。"""
    candidates = []
    try:
        candidates.append(Path(sys.argv[0]))
    except Exception:
        pass
    # 实际从 dsh_wiki_button.main 启动时 argv[0] 是它；若在测试中被改写，则回退到同目录入口。
    candidates.append(Path(__file__).resolve().with_name("dsh_wiki_button.py"))
    for candidate in candidates:
        try:
            if candidate.suffix.lower() == ".py" and candidate.is_file():
                return candidate.resolve()
        except OSError:
            continue
    return (Path(__file__).resolve().with_name("dsh_wiki_button.py"))


def build_elevation_command(
    script_path: Path | None = None,
    python_executable: Path | None = None,
    extra_args: list[str] | None = None,
) -> tuple[str, str, str]:
    """返回 (Python 可执行文件, 参数字符串, 工作目录)，供 ShellExecuteW runas 使用。"""
    script = Path(script_path).resolve() if script_path else default_script_path()
    executable = Path(python_executable or sys.executable).resolve()
    arguments = subprocess.list2cmdline([str(script), *(extra_args or [])])
    try:
        working_dir = str(script.parent.parent) if script.parent.name == "tools" else str(script.parent)
    except Exception:
        working_dir = str(Path.cwd())
    return str(executable), arguments, working_dir


def request_elevation(
    script_path: Path | None = None,
    extra_args: list[str] | None = None,
) -> tuple[bool, str]:
    """弹出 Windows UAC，重新以管理员权限启动 Lexi。

    返回 (是否已启动新进程, 错误提示)。用户取消/策略禁止时不会抛出异常。
    """
    if os.name != "nt":
        return False, "当前系统不是 Windows，无需申请管理员权限。"
    executable, arguments, working_dir = build_elevation_command(
        script_path=script_path, extra_args=extra_args
    )
    try:
        result = int(
            ctypes.windll.shell32.ShellExecuteW(
                None,
                "runas",
                executable,
                arguments,
                working_dir,
                SW_SHOWNORMAL,
            )
        )
    except Exception as exc:
        return False, f"无法弹出管理员权限请求：{exc}"
    if result > 32:
        return True, ""
    if result == 5:
        return False, "管理员权限被拒绝（Windows 返回访问被拒绝，错误码 5）。"
    if result == 1223:
        return False, "已取消管理员权限申请。没有管理员权限时，整理可能因无法读取 DSH 凭据而失败。"
    return False, f"没有取得管理员权限（Windows 返回码 {result}）。"


def load_admin_preference(vault: Path) -> bool:
    """读取“以后启动直接请求 Windows UAC”的偏好；配置损坏时当作未设置。"""
    try:
        data = json.loads((Path(vault) / CONFIG_RELATIVE).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return False
    return isinstance(data, dict) and data.get("admin_auto_elevate") is True


def save_admin_preference(vault: Path, enabled: bool) -> None:
    """保存/清除管理员自动提权偏好；保留 lexi_config.json 中其他字段。"""
    path = Path(vault) / CONFIG_RELATIVE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    if enabled:
        data["admin_auto_elevate"] = True
    else:
        data.pop("admin_auto_elevate", None)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".admin.tmp")
    temporary.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    os.replace(temporary, path)


def request_text() -> str:
    return (
        "Lexi 需要以管理员身份运行，才能读取 DSH 保存的 API Key / 登录凭据。"
        "普通权限下整理时可能报 AUTH: Authentication Fails 或 API key invalid。\n\n"
        "以管理员身份重启不会更改你的模型选择、知识库或个人文件。"
        "Windows 会弹出用户账户控制（UAC），请选择“是”。\n\n"
        "点“以管理员身份重启”后会记住：以后启动直接请求 Windows UAC，不再弹出这个中间窗口。"
    )


def looks_like_auth_failure(text: str) -> bool:
    """识别 DSH 对 DeepSeek API Key / 账号凭据的认证失败，提示管理员权限。"""
    value = (text or "").lower()
    hints = (
        "authentication fails",
        "api key:",
        "api key is invalid",
        "invalid_api_key",
        "invalid api key",
        "account_sign_in_required",
        "account_token_rejected",
    )
    return any(hint in value for hint in hints)
