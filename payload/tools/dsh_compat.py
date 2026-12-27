#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""DSH headless 跨版本兼容 overlay 生成。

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

另外，桌面端通过“模型”设置添加的 qwen 等 pi-ai 提供方，以及 DeepSeek API
路由配置，只保存在桌面 profile 的 `cordis.patch.yml` 里。Lexi 需要把这些
配置一起带入 headless，否则会报 `NO_ADAPTER`。本模块也只复制与模型相关的
条目，不复制 UI 设置；凭据值仍在 DSH 的凭据存储中。
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

COMPAT_VERSION = "2"
# 0.5.0：Lexi 可以选择一个固定整理模型，覆盖桌面默认；见 model_override_block。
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


def _raw_patch_blocks(text: str) -> list[list[str]]:
    """把 patch 文件拆成顶层 list 条目（保留 config 的嵌套 YAML）。"""
    blocks: list[list[str]] = []
    current: list[str] | None = None
    for line in text.splitlines():
        if re.match(r"^-\s", line):
            if current is not None:
                blocks.append(current)
            current = [line]
        elif current is not None:
            current.append(line)
    if current is not None:
        blocks.append(current)
    for block in blocks:
        while block and (not block[-1].strip() or block[-1].lstrip().startswith("#")):
            block.pop()
    return blocks


def _block_fields(block: list[str]) -> dict[str, str]:
    """读取一个顶层 patch 条目的 id、name、disabled 等标量字段。"""
    if not block:
        return {}
    first = re.match(r"^-\s+id:\s*(.+?)\s*$", block[0])
    if not first:
        return {}
    fields = {"id": _unquote(first.group(1))}
    for line in block[1:]:
        # 只读条目的顶层字段（缩进两格），不读 config 内部。
        field = re.match(r"^  ([A-Za-z0-9_-]+):\s*(.*?)\s*$", line)
        if field:
            fields.setdefault(field.group(1), _unquote(field.group(2)))
    return fields


def _headless_adapter_ids(dump_text: str) -> set[str]:
    """从 headless 实际组合里找出模型 adapter 条目 id。"""
    ids = {"llm-pi-ai", "llm-deepseek", "llm-deepseek-account"}
    for entry in dump_entries(dump_text):
        entry_id = entry.get("id", "")
        name = entry.get("name", "")
        if not entry_id or not name.startswith("@deepseek-ai/dsh-llm-"):
            continue
        if entry_id in ("llm", "llm-retry"):
            continue
        ids.add(entry_id)
    return ids


def inherited_entry_ids(desktop_patch_text: str, headless_dump_text: str = "") -> list[str]:
    """列出会从桌面端继承的模型相关条目 id。"""
    adapters = _headless_adapter_ids(headless_dump_text)
    result: list[str] = []
    for block in _raw_patch_blocks(desktop_patch_text):
        fields = _block_fields(block)
        entry_id = fields.get("id", "")
        name = fields.get("name", "")
        if not entry_id:
            continue
        if (
            entry_id == "agent-default-model"
            or entry_id in adapters
            or (name.startswith("@deepseek-ai/dsh-llm-") and name.endswith("/provider"))
        ):
            result.append(entry_id)
    return result


def _model_override_text(model_override: dict[str, str] | None) -> str:
    """把 Lexi 已选模型写成 agent-default-model 条目（只在运行时 overlay 中）。"""
    if not isinstance(model_override, dict):
        return ""
    provider = str(model_override.get("provider") or "").strip()
    model = str(model_override.get("model") or "").strip()
    effort = str(model_override.get("reasoningEffort") or model_override.get("reasoning_effort") or "").strip()
    if not provider or not model:
        return ""
    if any(char in provider + model + effort for char in "\r\n\t"):
        return ""
    lines = [
        "- id: agent-default-model",
        '  name: "@deepseek-ai/dsh-agent-default-model"',
        "  config:",
        f"    provider: {json.dumps(provider, ensure_ascii=False)}",
        f"    model: {json.dumps(model, ensure_ascii=False)}",
    ]
    if effort:
        lines.append(f"    reasoningEffort: {json.dumps(effort, ensure_ascii=False)}")
    return "\n".join(lines)


def provider_inheritance_overlay_text(
    desktop_patch_text: str,
    headless_dump_text: str = "",
    model_override: dict[str, str] | None = None,
) -> str:
    """继承桌面端 LLM provider 配置；model_override 非空时用 Lexi 已选模型覆盖默认选择。"""
    adapters = _headless_adapter_ids(headless_dump_text)
    chosen: list[str] = []
    override_block = _model_override_text(model_override)
    for block in _raw_patch_blocks(desktop_patch_text):
        fields = _block_fields(block)
        entry_id = fields.get("id", "")
        name = fields.get("name", "")
        if not entry_id:
            continue
        if not (
            entry_id == "agent-default-model"
            or entry_id in adapters
            or (name.startswith("@deepseek-ai/dsh-llm-") and name.endswith("/provider"))
        ):
            continue
        if entry_id == "agent-default-model" and override_block:
            # 由 Lexi 的已选模型替代桌面默认；其他 provider 配置仍继续继承。
            continue
        # 继承的是配置，不继承桌面端把该条目标成禁用的开关。
        cleaned = [block[0]] + [
            line for line in block[1:] if not re.match(r"^  disabled\s*:", line)
        ]
        chosen.append("\n".join(cleaned).rstrip())
    if override_block:
        chosen.append(override_block)
    if not chosen:
        return ""
    header = [
        "# Lexi DSH compatibility: inherit LLM adapter configuration and the",
        "# model selected in Lexi. This carries pi-ai providers such as",
        "# qwen-token-plan-cn, zai-coding-cn and custom gateways into headless.",
        "# Passed as a runtime --patch; DSH profile files are not edited.",
    ]
    return "\n".join(header) + "\n" + "\n\n".join(chosen) + "\n"


def compat_overlay_text(
    headless_dump_text: str,
    desktop_patch_text: str = "",
    model_override: dict[str, str] | None = None,
) -> str:
    """组合「存储认证恢复」和「桌面模型/provider 配置继承」overlay。"""
    parts: list[str] = []
    auth = auth_overlay_text(headless_dump_text)
    if auth:
        parts.append(auth.rstrip())
    inherited = provider_inheritance_overlay_text(
        desktop_patch_text, headless_dump_text, model_override=model_override
    )
    if inherited:
        parts.append(inherited.rstrip())
    if not parts:
        return ""
    return "\n\n".join(parts) + "\n"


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
    if (
        "AUTH: Authentication Fails" in value
        or "Invalid API Key" in value
        or "invalid_api_key" in value.lower()
    ):
        return (
            "DeepSeek API Key 被服务端拒绝（invalid）。请确认 DSH 中保存的 API Key 仍然有效；"
            "如果只在普通权限下出现，请在 Lexi 设置或弹窗里申请管理员权限并重启后再试。"
        )
    if "MISSING_CREDENTIAL" in value:
        return "当前 provider 缺少凭据：请确认 DeepSeek API Key 已保存在 DSH，或让 provider 与桌面端保持一致。"
    if "NO_ADAPTER" in value:
        return (
            "当前 provider 的适配器没有挂载到 headless。常见于 DSH 桌面端使用 qwen 等 "
            "pi-ai 提供方，但 headless profile 没有继承它的 providers 配置。\n"
            "Lexi 0.2.2 起会自动继承桌面端的模型选择与 llm-pi-ai / llm-deepseek "
            "配置；请更新 Lexi 后重试，或在 DSH 桌面端临时切换到 DeepSeek 账号。"
        )
    if "UNKNOWN_MODEL" in value:
        return (
            "当前 provider 不认识所选模型：请打开 Lexi 的整理模型列表刷新一次，"
            "并重新选择一个当前可用的模型；也可以回到 DSH 桌面端确认该模型仍可用。"
        )
    if "QUOTA_EXCEEDED" in value or "额度" in value or "insufficient_quota" in value.lower():
        return "当前模型额度已用完。请等待套餐重置、升级 Token Plan，或在 Lexi 的整理模型列表换一个可用模型。"
    if "RATE_LIMIT" in value or "429" in value or "Too Many Requests" in value:
        return "当前模型/服务端限流。稍等一会儿再重试；Lexi 会对识别到的临时限流自动重试。"
    if "--patch" in value and ("unknown option" in value.lower() or "未知选项" in value):
        return "这版 DSH 的 CLI 不支持 --patch；请把凭据兼容行写进 profile 的 cordis.patch.yml，或升级 DSH。"
    return ""
