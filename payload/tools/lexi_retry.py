#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Lexi 的失败分类与重试提示。

只有临时性错误才自动再试；认证、模型不存在、额度耗尽、用户取消都立即停止。
模型返回但按钮校验失败时，先回滚，再把具体 lint / 未处理来源反馈给同一次任务，
最多再试一次，不擅自切换模型或更换用户的选择。
"""

from __future__ import annotations

import re

MAX_REPAIR_DETAIL = 2400

# 这些错误可能由短暂的网络/服务抖动造成，适合同模型重试。
_TRANSIENT_PATTERNS = (
    "econnreset",
    "econnrefused",
    "etimedout",
    "enotfound",
    "socket hang up",
    "fetch failed",
    "network error",
    "network is unreachable",
    "temporarily unavailable",
    "service unavailable",
    "connection reset",
    "connection aborted",
    "too many requests",
    "rate limit",
    "rate_limit",
    "rate-limited",
    "overloaded",
    "模型列表加载失败",
    "LLM_TIMEOUT",
    "LLM_RATE_LIMITED",
    "LLM_OVERLOADED",
)
_TRANSIENT_HTTP = re.compile(r"\b(?:429|502|503|504)\b")

# 这些不是重试能解决的，必须先给用户看诊断。
_FATAL_PATTERNS = (
    "account_sign_in_required",
    "account_token_rejected",
    "account_unauthorized",
    "account_token_invalid",
    "missing_credential",
    "invalid_api_key",
    "unauthorized",
    "forbidden",
    "no_adapter",
    "unknown_model",
    "model_not_found",
    "quota_exceeded",
    "insufficient_quota",
    "insufficient balance",
    "balance_exceeded",
    "credit_exhausted",
    "credits exhausted",
    "subscription expired",
    "cancelled",
    "canceled",
    "aborted",
)


def classify_error(text: str) -> str:
    """返回 'transient' 或 'fatal'。未知错误选择不重试，避免盲目消耗额度。"""
    value = (text or "").lower()
    if not value.strip():
        return "fatal"
    if any(pattern in value for pattern in _FATAL_PATTERNS):
        return "fatal"
    if any(pattern in value for pattern in _TRANSIENT_PATTERNS) or _TRANSIENT_HTTP.search(value):
        return "transient"
    return "fatal"


def build_repair_prompt(
    original_prompt: str,
    *,
    lint_text: str = "",
    pending_new: int = 0,
    pending_modified: int = 0,
    extra_note: str = "",
    scope_label: str = "所有新增/变更来源",
) -> str:
    """在上次校验失败的产物已回滚后，把具体错误作为第二次尝试的反馈。"""
    details = (lint_text or "").strip()
    if len(details) > MAX_REPAIR_DETAIL:
        details = details[:MAX_REPAIR_DETAIL] + "\n…（后续略）"
    lines = [
        "",
        "",
        "[自动重试反馈]",
        "上一次尝试没有通过按钮校验，已经由 Lexi 自动回滚到任务开始前的 wiki 状态；"
        "本次新归档/新提交到 sources 的原始来源仍然保留。请从当前状态重新执行上面的完整任务，不要假设上次的页面修改还在。",
    ]
    if pending_new or pending_modified:
        lines.append(
            f"上次未处理并标记的来源：新增 {pending_new} 个，变更 {pending_modified} 个。"
        )
    if extra_note.strip():
        lines.append(extra_note.strip())
    if details:
        lines.append("上次 lint 报错（请逐项修复，然后必须重新运行 lint 再标记来源）：")
        lines.append(details)
    lines.extend(
        [
            "请特别注意：每条事实陈述有来源脚注、每个页面有合法 frontmatter 和至少一个视觉元素、"
            f"内部双链可解析、不要编造来源。只在 lint 没有 error 且{scope_label}都已处理并标记后才结束。",
            "[自动重试反馈结束]",
        ]
    )
    return original_prompt + "\n".join(lines) + "\n"
