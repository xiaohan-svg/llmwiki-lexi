#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""DSH headless 跨版本认证兼容探测。

背景
----
DSH 从 0.2.1-alpha.2 起，随附的 headless 组合默认不再读取 GUI 保存的凭据：
`credentials`、`authorization`、`deepseek-account` 等插件行被设为 disabled。
这对 CI 很安全，但 Lexi 需要复用桌面端已经登录好的 DeepSeek 账号。

官方在 `@deepseek-ai/dsh-headless` 的“凭据”一节给出的恢复方法，是给当前
profile 追加这些行：

    - id: credentials
      disabled: false
    - id: authorization
      disabled: false
    - id: deepseek-account
      disabled: false

同等的 `--patch <文件>` overlay 也被支持。本模块根据 DSH 当前实际 dump 出来的
组合决定是否需要 overlay；不比较版本号，也不修改 DSH profile 文件。
"""

from __future__ import annotations

import os
import re
from pathlib import Path

COMPAT_VERSION = "1"
OVERLAY_RELATIVE = Path(".llmwiki") / "dsh_headless_compat.yml"

# 这些插件负责“读取并使用已经保存的凭据”。只在 DSH 当前组合里实际存在、
# 且被设为 disabled: true 时才重新启用，避免给旧版本添加它不认识的条目。
_AUTH_PACKAGE_PREFIXES = (
    "@deepseek-ai/dsh-credentials",
    "@deepseek-ai/dsh-authorization",
    "@deepseek-ai/dsh-deepseek-account",
    "@deepseek-ai/dsh-deepseek-auth",
)


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def dump_entries(text: str) -> list[dict[str, str]]:
    """读出 `--dump-config` 各顶层 entry 的 id、name、disabled 等标量。"""
    entries: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    for line in text.splitlines():
        match = re.match(r"^-\s+id:\s*(.+?)\s*$", line)
        if match:
            if current is not None:
                entries.append(current)
            current = {"id": _unquote(match.group(1))}
            continue
        if current is None:
            continue
        if not line.startswith(" "):
            if line and not line.lstrip().startswith("#"):
                entries.append(current)
                current = None
            continue
        # 只读顶层 entry 的字段（缩进两格）；不碰 config 内部。
        field = re.match(r"^  ([A-Za-z0-9_-]+):\s*(.*?)\s*$", line)
        if field:
            current[field.group(1)] = _unquote(field.group(2))
    if current is not None:
        entries.append(current)
    return entries


def _is_auth_package(name: str) -> bool:
    return any(name == prefix or name.startswith(prefix + "-") or name.startswith(prefix + "/") for prefix in _AUTH_PACKAGE_PREFIXES)


def disabled_auth_ids(text: str) -> list[str]:
    """返回当前组合里被禁用的存储认证插件 id。"""
    ids: list[str] = []
    for entry in dump_entries(text):
        if entry.get("disabled", "").lower() != "true":
            continue
        name = entry.get("name", "")
        entry_id = entry.get("id", "")
        if not name or not entry_id:
            continue
        if _is_auth_package(name) and re.match(r"^[A-Za-z0-9_.:-]+$", entry_id):
            ids.append(entry_id)
    return ids


def auth_overlay_text(text: str) -> str:
    """生成恢复存储认证的最小 overlay；不需要时返回空字符串。"""
    ids = disabled_auth_ids(text)
    if not ids:
        return ""
    lines = [
        "# Lexi DSH headless compatibility overlay (generated at runtime).",
        "# Newer DSH headless profiles disable saved-credential plugins;",
        "# Lexi needs the desktop login. Only disabled auth rows are re-enabled.",
        "# This file is passed as a runtime --patch; DSH profile files are not edited.",
    ]
    for entry_id in ids:
        lines.append(f"- id: {entry_id}")
        lines.append("  disabled: false")
    return "\n".join(lines) + "\n"


def write_overlay(vault: Path, text: str) -> Path:
    """把 overlay 写入库内固定位置；内容不变时不重写。"""
    path = Path(vault) / OVERLAY_RELATIVE
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        old = path.read_text(encoding="utf-8")
    except OSError:
        old = None
    if old != text:
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(text, encoding="utf-8")
        os.replace(temporary, path)
    return path


def explain_headless_error(text: str) -> str:
    """把常见 DSH headless 认证错误翻译成简短的排查提示。"""
    value = text or ""
    if "ACCOUNT_SIGN_IN_REQUIRED" in value:
        return (
            "headless 没能取得 DeepSeek 账号授权。常见原因：DSH 尚未登录、登录已失效，"
            "或 DSH 新版本随附的 headless 默认不再读取已保存凭据。\n"
            "Lexi 会按 DSH 当前实际组合自动启用兼容层；如果仍然失败，请先在 DSH "
            "桌面端重新登录 DeepSeek 账号，再试一次。也可以用 doctor 的 --probe-model 检查。"
        )
    if "ACCOUNT_TOKEN_REJECTED" in value or "ACCOUNT_UNAUTHORIZED" in value:
        return "DSH 桌面端的 DeepSeek 账号授权已失效，请重新登录后再试。"
    if "MISSING_CREDENTIAL" in value:
        return "当前 provider 缺少凭据：请确认 DeepSeek API Key 已保存在 DSH，或让 provider 与桌面端保持一致。"
    if "--patch" in value and ("unknown option" in value.lower() or "未知选项" in value):
        return "这版 DSH 的 CLI 不支持 --patch；请把凭据兼容行写进 profile 的 cordis.patch.yml，或升级 DSH。"
    return ""
