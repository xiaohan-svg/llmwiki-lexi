#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Lexi 整理任务的可观测性、快照与回滚。

整理任务开始前备份会被模型改动的知识库状态；任务失败、超时或被取消时恢复到
快照，确保不留下半成品。`sources/` 按产品约定只读，Lexi 自己新增的来源文件
也不因回滚被删除——回滚只还原 wiki、台账与 DSH 同步状态。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

JOB_STATE_VERSION = 1
BACKUP_DIR_NAME = "job-backups"
ACTIVE_JOB_FILE = "active_job.json"
JOB_STATE_FILE = "lexi_job.json"
JOB_HISTORY_FILE = "job_history.jsonl"
MAX_HISTORY = 30
MAX_EVENT_LINES = 400
MAX_STR = 200
BACKUP_KEEP = 5

# 只有这些路径会被回滚覆盖；sources/、.obsidian/、tools/、prompts/ 与个人内容
# 不会因为一次整理失败而被删除或还原到旧版本。
ROLLBACK_PATHS: tuple[tuple[str, ...], ...] = (
    ("wiki",),
    (".llmwiki", "state.json"),
    (".llmwiki", "dsh_state.json"),
    (".llmwiki", "lexi_last_run.json"),
)


def _now() -> float:
    return time.time()


def _atomic_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + f".{threading.get_ident()}.tmp")
    temporary.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    os.replace(temporary, path)


def connection_marker() -> Path:
    """工作台中记录当前正在运行哪个整理任务（由 UI 进程拥有）。"""
    return Path(__file__).resolve().parent.parent / ".llmwiki" / ACTIVE_JOB_FILE


class CancelScope:
    """协作式取消标记。线程安全，可以被 UI 与子进程监控器同时查询。"""

    def __init__(self) -> None:
        self._event = threading.Event()
        self._lock = threading.Lock()

    def request(self) -> None:
        with self._lock:
            self._event.set()

    def reset(self) -> None:
        with self._lock:
            self._event.clear()

    def is_set(self) -> bool:
        return self._event.is_set()

    def wait(self, timeout: float | None = None) -> bool:
        return self._event.wait(timeout)


class JobProgress:
    """线程安全的正在运行任务快照；UI 轮询它即可，不需要订阅每条模型输出。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._data: dict = {
            "job_id": "",
            "kind": "",
            "status": "idle",
            "phase": "idle",
            "phase_label": "",
            "detail": "",
            "model": "",
            "provider": "",
            "model_label": "",
            "reasoning_effort": "",
            "started_at": 0.0,
            "finished_at": 0.0,
            "steps": 0,
            "tools": 0,
            "usage": {},
            "events": [],
            "retryable": False,
            "cancel_requested": False,
            "source_count": 0,
            "archive_turns": 0,
            "attempt": 1,
            "max_attempts": 3,
            "batch_index": 0,
            "batch_total": 0,
        }

    def start(self, kind: str, model: str = "", provider: str = "") -> str:
        import uuid

        job_id = f"{kind}-{uuid.uuid4().hex[:10]}"
        with self._lock:
            self._data = {
                "job_id": job_id,
                "kind": kind,
                "status": "running",
                "phase": "preflight",
                "phase_label": "正在预检…",
                "detail": "",
                "model": model,
                "provider": provider,
                "model_label": "",
                "reasoning_effort": "",
                "started_at": _now(),
                "finished_at": 0.0,
                "steps": 0,
                "tools": 0,
                "usage": {},
                "events": [],
                "retryable": False,
                "cancel_requested": False,
                "source_count": 0,
                "archive_turns": 0,
                "attempt": 1,
                "max_attempts": 3,
                "batch_index": 0,
                "batch_total": 0,
            }
            return job_id

    def reset(self) -> None:
        with self._lock:
            self._data["job_id"] = ""
            self._data["status"] = "idle"
            self._data["phase"] = "idle"
            self._data["phase_label"] = ""
            self._data["detail"] = ""
            self._data["started_at"] = 0.0
            self._data["finished_at"] = 0.0
            self._data["steps"] = 0
            self._data["tools"] = 0
            self._data["usage"] = {}
            self._data["events"] = []
            self._data["retryable"] = False
            self._data["cancel_requested"] = False
            self._data["attempt"] = 1

    def set(
        self,
        phase: str | None = None,
        phase_label: str | None = None,
        detail: str | None = None,
        *,
        model: str | None = None,
        provider: str | None = None,
        source_count: int | None = None,
        archive_turns: int | None = None,
        model_label: str | None = None,
        reasoning_effort: str | None = None,
        attempt: int | None = None,
        max_attempts: int | None = None,
        batch_index: int | None = None,
        batch_total: int | None = None,
    ) -> None:
        with self._lock:
            if phase is not None:
                self._data["phase"] = phase
            if phase_label is not None:
                self._data["phase_label"] = phase_label
            if detail is not None:
                self._data["detail"] = detail
            if model is not None:
                self._data["model"] = model
            if provider is not None:
                self._data["provider"] = provider
            if source_count is not None:
                self._data["source_count"] = int(source_count)
            if archive_turns is not None:
                self._data["archive_turns"] = int(archive_turns)
            if model_label is not None:
                self._data["model_label"] = model_label
            if reasoning_effort is not None:
                self._data["reasoning_effort"] = reasoning_effort
            if attempt is not None:
                self._data["attempt"] = int(attempt)
            if max_attempts is not None:
                self._data["max_attempts"] = int(max_attempts)
            if batch_index is not None:
                self._data["batch_index"] = int(batch_index)
            if batch_total is not None:
                self._data["batch_total"] = int(batch_total)

    def event(self, text: str, kind: str = "info") -> None:
        text = str(text).strip()
        if not text:
            return
        if len(text) > MAX_STR:
            text = text[:MAX_STR] + "…"
        entry = {"at": _now(), "text": text, "kind": kind}
        with self._lock:
            events = self._data["events"]
            events.append(entry)
            if len(events) > MAX_EVENT_LINES:
                del events[:-MAX_EVENT_LINES]

    def step(self) -> int:
        with self._lock:
            self._data["steps"] += 1
            return int(self._data["steps"])

    def tool_count(self) -> int:
        with self._lock:
            self._data["tools"] += 1
            return int(self._data["tools"])

    def add_usage(self, usage: object) -> None:
        if not isinstance(usage, dict):
            return
        with self._lock:
            current = self._data.setdefault("usage", {})
            for key in (
                "inputTokens",
                "outputTokens",
                "totalTokens",
                "cacheReadTokens",
                "cacheWriteTokens",
                "reasoningTokens",
            ):
                value = usage.get(key)
                if isinstance(value, (int, float)):
                    current[key] = current.get(key, 0) + int(value)

    def request_cancel(self) -> bool:
        with self._lock:
            if self._data.get("status") != "running":
                return False
            self._data["cancel_requested"] = True
            return True

    def finalize(self, status: str, detail: str = "", *, retryable: bool = False) -> None:
        with self._lock:
            self._data["status"] = status
            self._data["phase"] = "done" if status == "success" else "failed"
            self._data["phase_label"] = ""
            self._data["detail"] = detail
            self._data["finished_at"] = _now()
            self._data["retryable"] = bool(retryable)
            if status != "running":
                self._data["cancel_requested"] = False

    def snapshot(self) -> dict:
        with self._lock:
            data = json.loads(json.dumps(self._data))
        data["elapsed"] = max(
            0.0,
            ((data.get("finished_at") or _now()) - data.get("started_at", 0.0))
            if data.get("started_at")
            else 0.0,
        )
        return data

    def running(self) -> bool:
        with self._lock:
            return bool(self._data.get("started_at")) and self._data.get("status") == "running"

    def persist(self, vault: Path) -> None:
        try:
            _atomic_json(vault / ".llmwiki" / JOB_STATE_FILE, self.snapshot())
        except OSError:
            pass


# ---------------------------------------------------------------------------
# 进程树与安全终止
# ---------------------------------------------------------------------------


def kill_process_tree(process: object) -> None:
    """结束 subprocess.Popen 及其子进程；任务取消与超时都走这里。"""
    if process is None:
        return
    if getattr(process, "poll", lambda: 0)() is not None:
        return
    if hasattr(process, "kill"):
        try:
            process.kill()
            return
        except OSError:
            pass
    pid = getattr(process, "pid", None)
    if not isinstance(pid, int):
        return
    import lexi_platform

    lexi_platform.kill_process_tree(pid)


# ---------------------------------------------------------------------------
# 快照与回滚
# ---------------------------------------------------------------------------


def _files_for(paths: tuple[tuple[str, ...], ...], vault: Path) -> list[Path]:
    files: list[Path] = []
    for relative in paths:
        base = vault.joinpath(*relative)
        if base.is_file():
            files.append(base)
        elif base.is_dir():
            files.extend(
                candidate
                for candidate in base.rglob("*")
                if candidate.is_file()
            )
    return sorted(set(files))


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


class JobSnapshot:
    """对 wiki/ 和台账的可恢复快照；可选同时保存 sources/ 的来源保真备份。"""

    def __init__(self, vault: Path, job_id: str) -> None:
        self.vault = Path(vault).resolve()
        self.job_id = job_id
        self.root = self.vault / ".llmwiki" / BACKUP_DIR_NAME / job_id
        self.manifest: dict = {}

    @property
    def exists(self) -> bool:
        return (self.root / "manifest.json").is_file()

    def _read_manifest(self) -> dict | None:
        try:
            data = json.loads((self.root / "manifest.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def create(self, include_sources: bool = False) -> dict:
        self.root.mkdir(parents=True, exist_ok=True)
        files = {}
        for source in _files_for(ROLLBACK_PATHS, self.vault):
            relative = source.relative_to(self.vault)
            target = self.root / "files" / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
            files[relative.as_posix()] = {"sha256": _sha256(source), "size": source.stat().st_size}
        source_files: dict[str, dict] = {}
        if include_sources:
            for source in _files_for((("sources",),), self.vault):
                relative = source.relative_to(self.vault)
                target = self.root / "source-files" / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
                source_files[relative.as_posix()] = {
                    "sha256": _sha256(source),
                    "size": source.stat().st_size,
                }
        self.manifest = {
            "version": JOB_STATE_VERSION,
            "job_id": self.job_id,
            "created_at": _now(),
            "files": files,
            "paths": ["/".join(parts) for parts in ROLLBACK_PATHS],
            "source_files": source_files if include_sources else None,
        }
        _atomic_json(self.root / "manifest.json", self.manifest)
        return self.manifest

    def restore(self) -> dict:
        """返回 {'restored': n, 'removed': n, 'errors': [...]}；只改动 ROLLBACK_PATHS。"""
        if not self.exists:
            return {"restored": 0, "removed": 0, "errors": ["没有可用的任务快照。"]}
        manifest = self._read_manifest()
        if manifest is None:
            return {"restored": 0, "removed": 0, "errors": ["快照清单无法读取或无效。"]}
        expected = manifest.get("files", {})
        if not isinstance(expected, dict):
            return {"restored": 0, "removed": 0, "errors": ["快照清单无效。"]}
        errors: list[str] = []
        restored = removed = 0

        # 回滚前再次确认快照文件完整，避免把半写入的备份写回知识库。
        for relative, info in expected.items():
            check = self.root / "files" / relative
            try:
                if not check.is_file() or _sha256(check) != info.get("sha256"):
                    errors.append(f"快照文件损坏：{relative}")
            except OSError as exc:
                errors.append(f"无法读取快照 {relative}：{exc}")
        if errors:
            return {"restored": 0, "removed": 0, "errors": errors}

        allowed = tuple(tuple(parts.split("/")) for parts in manifest.get("paths", []))
        allowed = allowed or ROLLBACK_PATHS
        current = {path.relative_to(self.vault).as_posix(): path for path in _files_for(allowed, self.vault)}
        for relative in current.keys() - expected.keys():
            try:
                current[relative].unlink()
                removed += 1
            except OSError as exc:
                errors.append(f"无法移除半成品 {relative}：{exc}")
        for relative in expected:
            target = self.vault / relative
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(self.root / "files" / relative, target)
                restored += 1
            except OSError as exc:
                errors.append(f"无法恢复 {relative}：{exc}")
        return {"restored": restored, "removed": removed, "errors": errors}

    def _source_manifest(self) -> dict[str, dict] | None:
        if self.manifest and "source_files" in self.manifest:
            expected = self.manifest.get("source_files")
        elif self.exists:
            manifest = self._read_manifest() or {}
            expected = manifest.get("source_files")
        else:
            return None
        return expected if isinstance(expected, dict) else None

    def source_changes(self) -> dict | None:
        """比对 sources/ 与任务前哈希；未开启来源保护时返回 None。"""
        expected = self._source_manifest()
        if expected is None:
            return None
        current: dict[str, str] = {}
        errors: list[str] = []
        try:
            for source in _files_for((("sources",),), self.vault):
                relative = source.relative_to(self.vault).as_posix()
                try:
                    current[relative] = _sha256(source)
                except OSError as exc:
                    errors.append(f"无法读取来源 {relative}：{exc}")
        except OSError as exc:
            errors.append(f"无法扫描 sources/：{exc}")
        changed = sorted(
            rel for rel in expected.keys() & current.keys()
            if expected[rel].get("sha256") != current[rel]
        )
        removed = sorted(expected.keys() - current.keys())
        added = sorted(current.keys() - expected.keys())
        return {"changed": changed, "removed": removed, "added": added, "errors": errors}

    def has_source_changes(self) -> bool:
        changes = self.source_changes()
        return bool(changes and any(changes[key] for key in ("changed", "removed", "added", "errors")))

    def restore_sources(self) -> dict:
        """恢复被改/删的来源，把任务中新增的可疑来源移入隔离区，不直接删除。"""
        expected = self._source_manifest()
        if expected is None:
            return {"restored": 0, "quarantined": 0, "errors": []}
        changes = self.source_changes() or {}
        errors: list[str] = list(changes.get("errors", []))
        restored = quarantined = 0
        for relative in list(changes.get("changed", [])) + list(changes.get("removed", [])):
            info = expected.get(relative) or {}
            backup = self.root / "source-files" / relative
            try:
                if not backup.is_file() or _sha256(backup) != info.get("sha256"):
                    errors.append(f"来源备份损坏：{relative}")
                    continue
                target = self.vault / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                if target.exists():
                    try:
                        os.chmod(target, 0o666)
                    except OSError:
                        pass
                shutil.copy2(backup, target)
                restored += 1
            except OSError as exc:
                errors.append(f"无法恢复来源 {relative}：{exc}")
        quarantine_root = self.vault / ".llmwiki" / "quarantine" / self.job_id / "sources"
        for relative in changes.get("added", []):
            target = self.vault / relative
            try:
                tail = Path(relative).relative_to("sources")
                destination = quarantine_root / tail
                destination.parent.mkdir(parents=True, exist_ok=True)
                counter = 1
                while destination.exists():
                    destination = destination.with_name(destination.stem + f".{counter}" + destination.suffix)
                    counter += 1
                shutil.move(str(target), str(destination))
                quarantined += 1
            except (OSError, ValueError) as exc:
                errors.append(f"无法隔离新增来源 {relative}：{exc}")
        return {"restored": restored, "quarantined": quarantined, "errors": errors}

    def discard(self) -> None:
        try:
            if self.root.exists():
                shutil.rmtree(self.root)
        except OSError:
            pass

# ---------------------------------------------------------------------------
# 历史记录
# ---------------------------------------------------------------------------


def append_history(vault: Path, record: dict) -> None:
    try:
        path = Path(vault) / ".llmwiki" / JOB_HISTORY_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        entry = json.dumps(record, ensure_ascii=False)
        with path.open("a", encoding="utf-8") as history_file:
            history_file.write(entry + "\n")
        # 只保留最近 MAX_HISTORY 条
        lines = path.read_text(encoding="utf-8").splitlines()
        if len(lines) > MAX_HISTORY:
            path.write_text("\n".join(lines[-MAX_HISTORY:]) + "\n", encoding="utf-8")
    except OSError:
        pass


def cleanup_job_backups(vault: Path, keep: int = BACKUP_KEEP) -> list[str]:
    """只保留最近 keep 份任务备份；返回被清理的目录名。"""
    folder = Path(vault) / ".llmwiki" / BACKUP_DIR_NAME
    try:
        dirs = [path for path in folder.iterdir() if path.is_dir()]
    except OSError:
        return []
    try:
        dirs.sort(key=lambda path: path.stat().st_mtime, reverse=True)
    except OSError:
        return []
    removed: list[str] = []
    for path in dirs[max(0, int(keep)):]:
        try:
            shutil.rmtree(path)
            removed.append(path.name)
        except OSError:
            continue
    return removed


def read_history(vault: Path) -> list[dict]:
    try:
        path = Path(vault) / ".llmwiki" / JOB_HISTORY_FILE
        entries: list[dict] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if isinstance(item, dict):
                entries.append(item)
        return entries
    except OSError:
        return []


def read_job_state(vault: Path) -> dict | None:
    try:
        data = json.loads((Path(vault) / ".llmwiki" / JOB_STATE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def write_job_state(vault: Path, data: dict) -> None:
    try:
        _atomic_json(Path(vault) / ".llmwiki" / JOB_STATE_FILE, data)
    except OSError:
        pass


def read_active_job(vault: Path) -> dict | None:
    """读取界面进程记录的正在运行任务；损坏或过期标记返回 None。"""
    path = Path(vault) / ".llmwiki" / ACTIVE_JOB_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("status") != "running":
        return None
    # UI 每 250ms 刷新 started_at；超过 60 秒没有心跳视为进程异常退出后的旧标记。
    heartbeat = data.get("heartbeat_at")
    if isinstance(heartbeat, (int, float)) and _now() - float(heartbeat) > 60:
        return None
    return data


def write_active_job(vault: Path, data: dict | None) -> None:
    """写入或清除当前任务标记；任何写异常都不应中断界面。"""
    path = Path(vault) / ".llmwiki" / ACTIVE_JOB_FILE
    try:
        if data is None:
            path.unlink(missing_ok=True)
        else:
            enriched = dict(data)
            enriched["heartbeat_at"] = _now()
            _atomic_json(path, enriched)
    except OSError:
        pass


def classify_dsh_event(event: dict, progress: JobProgress) -> str | None:
    """处理 DSH `--json` 的一行事件；返回给日志/报告的文字说明（可为 None）。"""
    event_type = event.get("type")
    if event_type == "session":
        return None
    if event_type == "status":
        phase = event.get("phase")
        usage = event.get("usage")
        if phase == "step_end":
            progress.step()
            progress.add_usage(usage)
            label = f"第 {progress.snapshot().get('steps', 1)} 轮思考完成"
            if isinstance(usage, dict) and usage.get("totalTokens"):
                label += f"（{int(usage.get('totalTokens', 0)):,} tokens）"
            progress.set(phase_label=label, detail="")
            progress.event(label, "step")
            return label
        if phase == "turn_start":
            progress.set(phase="model", phase_label="模型正在思考…", detail="")
            progress.event("模型开始新一轮思考", "model")
            return "模型开始新一轮思考"
        if phase == "turn_end":
            label = "模型已给出结论，准备写入并校验…"
            progress.set(phase="verify", phase_label=label, detail="")
            return label
        return None
    if event_type == "tool_call":
        tool = str(event.get("tool") or "tool")
        progress.tool_count()
        label = describe_tool(tool)
        progress.set(phase="write", phase_label=label, detail="")
        progress.event(label, "tool")
        return label
    if event_type == "tool_result":
        status = str(event.get("status") or "")
        if status == "error":
            progress.event("一个工具调用失败，模型会处理后续…", "warn")
        return None
    if event_type == "final":
        return None
    return None


def describe_tool(tool: str) -> str:
    lowered = tool.lower()
    if any(word in lowered for word in ("write", "edit", "patch", "delete", "create", "mkdir", "move", "rename")):
        return "正在写入知识库文件…"
    if any(
        word in lowered
        for word in (
            "read",
            "list",
            "find",
            "grep",
            "search",
            "glob",
            "obsidian",
            "pwsh",
            "powershell",
            "bash",
            "shell",
            "exec",
            "command",
            "terminal",
        )
    ):
        return "正在读取来源、执行命令或校验…"
    if any(word in lowered for word in ("mark", "state", "lint")):
        return "正在校验/标记来源…"
    return f"正在调用工具：{tool}"


def parse_model_from_overlay(text: str) -> tuple[str, str]:
    """从兼容 overlay 中读取当前 provider/model（只读必要字段，不复制凭据）。"""
    provider = ""
    model = ""
    in_default = False
    for line in text.splitlines():
        if re.match(r"^\s*-\s*id:\s*agent-default-model\s*$", line):
            in_default = True
            continue
        if in_default:
            if re.match(r"^\s*-\s*id:\s*", line):
                break
            match = re.match(r"^\s*(provider|model):\s*(.+?)\s*$", line)
            if match:
                value = match.group(2).strip().strip("'\"")
                if match.group(1) == "provider":
                    provider = value
                else:
                    model = value
    return provider, model


def format_elapsed(seconds: float) -> str:
    seconds = max(0, int(seconds))
    minutes, sec = divmod(seconds, 60)
    return f"{minutes:02d}:{sec:02d}"


def display_model(provider: str, model: str) -> str:
    """把 provider/model 组合成界面上的短名称，不暴露凭据或长路由细节。"""
    if not model:
        return provider or ""
    if not provider:
        return model
    short = provider.split("-")[0]
    return f"{short} / {model}"


def format_usage(usage: object) -> str:
    if not isinstance(usage, dict):
        return ""
    total = usage.get("totalTokens")
    if not isinstance(total, (int, float)) or total <= 0:
        return ""
    text = f"{int(total):,} tokens"
    cached = usage.get("cacheReadTokens")
    if isinstance(cached, (int, float)) and total:
        text += f" · 缓存命中 {int(cached * 100 / total)}%"
    return text
