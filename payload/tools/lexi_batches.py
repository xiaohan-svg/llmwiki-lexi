#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""长任务分批与续跑：把待整理来源拆成小批，逐批验证并保存进度。

每批成功后，wiki、state 与批次进度都会保留；下一批失败只回滚当前这一批。
因此再次点“重试”或重新启动 Lexi 后，已标记的来源不会被重新整理。
"""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

BATCH_MAX_SOURCES = 2
PROGRESS_FILE = "lexi_batch_progress.json"
PROGRESS_VERSION = 1


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def split_batches(
    pending_paths: Iterable[str], max_sources: int = BATCH_MAX_SOURCES
) -> list[list[str]]:
    """按原始顺序拆批；每一批最多 max_sources 个来源。"""
    paths = [str(item) for item in pending_paths]
    size = max(1, int(max_sources))
    return [paths[index:index + size] for index in range(0, len(paths), size)]


def prompt_addendum(
    batch_sources: list[str],
    index: int,
    total: int,
    *,
    source_notes: dict[str, str] | None = None,
    extra_notes: str = "",
) -> str:
    """给基础整理提示词追加本次批次范围；明确覆盖“处理所有新增来源”的原文。"""
    lines = [str(item).replace("\\", "/") for item in batch_sources]
    commands = " ".join('"' + item.replace('"', "'") + '"' for item in lines)
    note_lines: list[str] = []
    for item in batch_sources:
        note = (source_notes or {}).get(item, "").strip()
        if note:
            note_lines.append("- " + note)
    notes_block = ""
    if note_lines:
        notes_block = (
            "\n[自动抽取文本说明]\n"
            "以下来源的文本由 Lexi 自动抽取/分块，只用于辅助阅读；引用时仍必须指向原始来源文件，"
            "页码也以原始文件为准。不要把 `.llmwiki/extracted/` 下的文件当作脚注来源。\n"
            + "\n".join(note_lines)
            + "\n"
        )
    return (
        "\n\n=== 本次分批整理范围（覆盖前文关于来源范围的全部说法） ===\n"
        f"本次是第 {index}/{total} 批，只处理下面 {len(lines)} 个来源：\n"
        + "\n".join(f"- {item}" for item in lines)
        + "\n\n本批规则：\n"
        "- 前文里“处理所有新增/变更来源”仅指上面这份清单；不要整理、创建或更新清单之外来源对应的内容。\n"
        "- 先阅读清单中的来源，然后按 AGENTS.md 更新 wiki；最后必须运行 `python tools/llmwiki.py lint`。\n"
        "- 只对清单中的来源逐个标记；使用下面的命令，不要运行 `mark --all-changed`：\n"
        f"  `python tools/llmwiki.py mark {commands}`\n"
        "- 不要运行 `dsh_sync.py export`、不要向 `sources/` 新增文件，也不要改动其中的任何文件；归档已经由 Lexi 预检完成。\n"
        "- 如果 lint 有 error，先修复再标记；如果某个来源确实无法处理，不要标记它，并在汇报中说明。\n"
        "- 即使前面提示词说“所有新增来源都要处理”，在分批模式下也只处理本批清单，其他来源留给后面的批次。\n"
        + notes_block
        + (extra_notes or "")
    )


@dataclass
class BatchCheck:
    ok: bool
    unprocessed: list[str]
    outside: list[str]

    def summary(self) -> str:
        lines: list[str] = []
        if self.unprocessed:
            lines.append("本批仍未处理/标记：" + "、".join(self.unprocessed))
        if self.outside:
            lines.append("标记了本批之外的来源：" + "、".join(self.outside))
        return "；".join(lines)


def _records(state: dict | None) -> dict:
    if not isinstance(state, dict):
        return {}
    records = state.get("sources", {})
    return records if isinstance(records, dict) else {}


def compare_batch(
    before_state: dict | None,
    after_state: dict | None,
    pending_after: Iterable[str],
    batch_sources: list[str],
) -> BatchCheck:
    """判断本批是否全部被正确标记，以及有没有越界标记其他来源。"""
    batch = set(batch_sources)
    pending = set(pending_after)
    unprocessed = [item for item in batch_sources if item in pending]
    before = _records(before_state)
    after = _records(after_state)
    changed = [
        item
        for item in set(before) | set(after)
        if before.get(item) != after.get(item)
    ]
    outside = sorted(item for item in changed if item not in batch)
    return BatchCheck(ok=not unprocessed and not outside, unprocessed=unprocessed, outside=outside)


def _progress_path(vault: Path) -> Path:
    return Path(vault) / ".llmwiki" / PROGRESS_FILE


def write_progress(vault: Path, data: dict) -> None:
    path = _progress_path(vault)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    os.replace(temporary, path)


def read_progress(vault: Path) -> dict | None:
    try:
        data = json.loads(_progress_path(vault).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def clear_progress(vault: Path) -> None:
    try:
        _progress_path(vault).unlink(missing_ok=True)
    except OSError:
        pass


def make_progress(
    job_id: str,
    kind: str,
    batches: list[list[str]],
    *,
    completed_batches: int = 0,
) -> dict:
    remaining = [path for batch in batches[completed_batches:] for path in batch]
    return {
        "version": PROGRESS_VERSION,
        "job_id": job_id,
        "kind": kind,
        "total_batches": len(batches),
        "completed_batches": completed_batches,
        "remaining_sources": remaining,
        "updated_at": _now_iso(),
    }
