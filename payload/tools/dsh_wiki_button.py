#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Lexi — LLM Wiki 对话与文件整理按钮（DSH 桌面端的图形化触发器）。

双击快捷方式打开一个窗口：
- 点击“开始整理新增对话”：调用本地 dsh_sync 归档新的已完成 DSH 对话，再让 headless
  模式按 AGENTS.md 整理 wiki；
- 把文件拖入虚线框并点击“提交并编译”：安全复制到 sources/，再自动整理新增来源；
- 每次整理后做一次结果校验并显示汇报。

界面使用 CustomTkinter，采用平面暗色、白色主按钮和大圆角；拖放使用 tkinterdnd2。
复用 DSH 桌面端当前选中的模型/provider 配置，不打开 DSH 桌面对话窗口。
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import math
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
from bisect import bisect_left
from dataclasses import dataclass, field
from pathlib import Path

import customtkinter as ctk
from PIL import Image, ImageDraw

try:
    import tkinterdnd2
    from tkinterdnd2 import TkinterDnD

    DND_AVAILABLE = True
    DND_FILES = tkinterdnd2.DND_FILES
    DND_COPY = tkinterdnd2.COPY
    DND_REFUSE = tkinterdnd2.REFUSE_DROP
except Exception:  # pragma: no cover - 缺少拖放库时仍可点击选择文件
    tkinterdnd2 = None
    TkinterDnD = None
    DND_AVAILABLE = False
    DND_FILES = "DND_Files"
    DND_COPY = "copy"
    DND_REFUSE = "refuse_drop"

from tkinter import filedialog

try:
    from customtkinter.windows.widgets.scaling.scaling_tracker import ScalingTracker
except Exception:  # pragma: no cover - 只影响窗口居中，不影响功能
    ScalingTracker = None

APP_DIR = Path(__file__).resolve().parent
VAULT = APP_DIR.parent
SOURCES_DIR = VAULT / "sources"
DSH_PROMPT_FILE = VAULT / "prompts" / "整理DSH对话.md"
FILE_PROMPT_FILE = VAULT / "prompts" / "整理提交文件.md"
LEXI_CONFIG_FILE = VAULT / ".llmwiki" / "lexi_config.json"
LOG_DIR = VAULT / ".llmwiki" / "logs"
LAST_RUN_FILE = VAULT / ".llmwiki" / "lexi_last_run.json"
ASSET_DIR = APP_DIR / "assets" / "lexi"
ASSET_ICON_ICO = ASSET_DIR / "lexi-icon.ico"

# 平面暗色配色；主强调色为白色，参考 Apple 的留白、圆角与单色层次。
BG = "#111113"
SURFACE = "#1c1c1e"
SURFACE_HOVER = "#2c2c2e"
BORDER = "#2c2c2e"
TEXT = "#f5f5f7"
MUTED = "#98989d"
WHITE = "#ffffff"
WHITE_HOVER = "#e3e3e8"
DISABLED_TEXT = "#6e6e73"
TRACK = "#2c2c2e"
ERROR = "#ff453a"
DROP_FILL = "#151517"
DROP_BORDER = "#6b6b70"
DROP_BORDER_ACTIVE = "#f5f5f7"

WINDOW_WIDTH = 520
WINDOW_HEIGHT = 720
OUTER_PAD_X = 30
DROP_ZONE_WIDTH = WINDOW_WIDTH - 2 * OUTER_PAD_X
DROP_ZONE_HEIGHT = 132

ctk.set_appearance_mode("dark")

sys.path.insert(0, str(APP_DIR))
sys.dont_write_bytecode = True

import lexi_platform  # noqa: E402
import dsh_sync  # noqa: E402

# 平台相关常量——模块导入时即确定，不会在运行时改变
_PLATFORM = lexi_platform.current()
LOCAL_APP_DIR = _PLATFORM.local_share_dir
LOCAL_ICON_ICO = LOCAL_APP_DIR / "lexi.ico"
FONT_UI = _PLATFORM.ui_font
FONT_EN = _PLATFORM.title_font

import dsh_compat  # noqa: E402
import lexi_update  # noqa: E402
import lexi_jobs  # noqa: E402
import lexi_models  # noqa: E402
import lexi_retry  # noqa: E402
import lexi_graph  # noqa: E402
import lexi_instance  # noqa: E402
import lexi_batches  # noqa: E402
import lexi_sources  # noqa: E402
import llmwiki  # noqa: E402

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


# ---------------------------------------------------------------------------
# DSH headless 调用
# ---------------------------------------------------------------------------


def find_dsh_paths() -> tuple[Path, Path]:
    """定位安装目录中的 Electron 可执行文件和 headless CLI 脚本。"""
    return lexi_platform.find_dsh_paths()


def lexi_dsh_profile() -> str:
    """读取 Lexi 使用的 DSH headless profile；旧库默认仍用 headless。"""
    try:
        data = json.loads(LEXI_CONFIG_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "headless"
    value = data.get("dsh_profile") if isinstance(data, dict) else None
    if isinstance(value, str):
        value = value.strip()
        if value and all(ch.isalnum() or ch in "-_." for ch in value):
            return value
    return "headless"


def _dsh_launch_context() -> tuple[list[str], dict[str, str], Path]:
    """构造 DSH Electron/headless 命令前缀与干净环境；供运行与模型目录探测共用。"""
    exe, cli_js = find_dsh_paths()
    dsh_home = dsh_sync.default_dsh_home()
    env = os.environ.copy()
    env["ELECTRON_RUN_AS_NODE"] = "1"
    env["DSH_HOME"] = str(dsh_home)
    env["PYTHONUTF8"] = "1"
    for key in ("DSH_SESSION_ID", "DSH_WEB_URL", "DSH_SHELL", "DSH_PROFILE", "DSH_PROFILE_DIR"):
        env.pop(key, None)
    python_dir = str(Path(sys.executable).resolve().parent)
    env["PATH"] = python_dir + os.pathsep + env.get("PATH", "")
    profile = lexi_dsh_profile()
    command = [str(exe), "--expose-internals", str(cli_js), "--profile", profile]
    return command, env, dsh_home


def _summarize_dsh_problem(stdout: str, stderr: str, limit: int = 600) -> str:
    """保留旧名字给内部调用；具体清理逻辑放在不依赖 GUI 的 lexi_models 里。"""
    return lexi_models.summarize_dsh_error(stdout, stderr, limit)


def _detect_models_once(timeout: float) -> dict:
    command, env, dsh_home = _dsh_launch_context()
    try:
        dump = subprocess.run(
            [*command, "--dump-config"],
            cwd=str(VAULT),
            env=env,
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            timeout=45,
            creationflags=CREATE_NO_WINDOW,
        )
    except subprocess.TimeoutExpired as exc:
        raise lexi_models.ModelCatalogError(
            "读取 DSH 当前组合超时；DSH 可能正在启动或更新，请稍后点“刷新模型列表”。"
        ) from exc
    except (OSError, subprocess.SubprocessError) as exc:
        raise lexi_models.ModelCatalogError(f"无法启动 DSH headless：{exc}") from exc
    if dump.returncode != 0:
        detail = _summarize_dsh_problem(dump.stdout, dump.stderr)
        raise lexi_models.ModelCatalogError(
            "DSH 当前组合无法读取：" + (detail or f"退出码 {dump.returncode}")
        )
    desktop_patch = dsh_home / "profiles" / "desktop" / "cordis.patch.yml"
    try:
        desktop_patch_text = desktop_patch.read_text(encoding="utf-8-sig")
    except OSError:
        desktop_patch_text = ""
    overlay = dsh_compat.compat_overlay_text(dump.stdout, desktop_patch_text)
    return lexi_models.probe_catalog(
        command,
        env,
        VAULT,
        overlay,
        timeout=timeout,
    )


def detect_available_models(timeout: float = 20.0, attempts: int = 2) -> dict:
    """只读探测 DSH 当前实际注册的模型目录；不调用模型、不输出凭据。

    DSH 刚启动/更新时，模型 provider 可能还在注册中；短暂重试两次，
    避免用户刚打开 Lexi 就看到“没有模型”。目录探针本身也会等模型列表稳定。
    """
    last_error: Exception | None = None
    for attempt in range(max(1, int(attempts))):
        try:
            return _detect_models_once(timeout=timeout)
        except lexi_models.ModelCatalogError as exc:
            last_error = exc
            if attempt + 1 < max(1, int(attempts)):
                time.sleep(1.2 * (attempt + 1))
    if isinstance(last_error, lexi_models.ModelCatalogError):
        raise last_error
    raise lexi_models.ModelCatalogError("没有检测到可用的 DSH 模型。")


@dataclass
class HeadlessResult:
    """一次最小 DSH headless 调用的兼容返回值（旧调用方按 tuple 解包）。"""

    returncode: int
    stdout: str
    stderr: str
    cancelled: bool = False
    timed_out: bool = False

    def __iter__(self):
        return iter((self.returncode, self.stdout, self.stderr))


def run_headless(
    prompt: str,
    notes: list[str] | None = None,
    *,
    progress: lexi_jobs.JobProgress | None = None,
    cancel: lexi_jobs.CancelScope | None = None,
    timeout: float = 3600.0,
    model_selection: dict[str, str] | None = None,
) -> HeadlessResult:
    command, env, dsh_home = _dsh_launch_context()

    # 按当前实际组合探测：DSH 0.2.1-alpha.2 起 headless 默认不再读取已保存凭据；
    # 同时把桌面端的当前模型选择和 llm-pi-ai / llm-deepseek 等 provider 配置
    # 继承过来。qwen 等 pi-ai 提供方若没有这份配置会报 NO_ADAPTER。
    # 不依赖版本号，也不修改 DSH profile。
    wants_model_override = bool(
        model_selection
        and model_selection.get("provider")
        and model_selection.get("model")
    )
    try:
        dump = subprocess.run(
            [*command, "--dump-config"],
            cwd=str(VAULT),
            env=env,
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            timeout=90,
            creationflags=CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        if wants_model_override:
            raise RuntimeError(
                "无法读取 DSH 当前组合，所以不能应用你在 Lexi 选择的整理模型；"
                "本次没有调用模型。请稍后重试或刷新模型列表。"
            ) from exc
        if notes is not None:
            notes.append(f"DSH 兼容层：读取当前组合失败（{exc}），按 profile 原配置继续。")
    else:
        if dump.returncode == 0:
            desktop_patch = dsh_home / "profiles" / "desktop" / "cordis.patch.yml"
            try:
                desktop_patch_text = desktop_patch.read_text(encoding="utf-8-sig")
            except OSError:
                desktop_patch_text = ""
            overlay = dsh_compat.compat_overlay_text(
                dump.stdout, desktop_patch_text, model_override=model_selection
            )
            provider, model = lexi_jobs.parse_model_from_overlay(overlay)
            if wants_model_override and (
                provider != str(model_selection.get("provider"))
                or model != str(model_selection.get("model"))
            ):
                raise RuntimeError(
                    "未能把 Lexi 已选模型写入 DSH 运行时配置；本次没有调用模型，避免用错模型。"
                )
            if not provider or not model:
                provider = provider or _read_model_field(desktop_patch_text, "provider")
                model = model or _read_model_field(desktop_patch_text, "model")
            if progress is not None:
                progress.set(provider=provider, model=model)
                if model_selection:
                    progress.set(
                        model_label=str(model_selection.get("label") or ""),
                        reasoning_effort=str(model_selection.get("reasoningEffort") or ""),
                    )
            if overlay:
                overlay_path = dsh_compat.write_overlay(VAULT, overlay)
                command.extend(["--patch", str(overlay_path)])
                if notes is not None:
                    details: list[str] = []
                    auth_ids = dsh_compat.disabled_auth_ids(dump.stdout)
                    if auth_ids:
                        details.append("恢复存储认证（" + "、".join(auth_ids) + "）")
                    inherited_ids = [
                        item
                        for item in dsh_compat.inherited_entry_ids(desktop_patch_text, dump.stdout)
                        if not (model_selection and item == "agent-default-model")
                    ]
                    if inherited_ids:
                        details.append("继承桌面端模型配置（" + "、".join(inherited_ids) + "）")
                    if model_selection and model_selection.get("provider") and model_selection.get("model"):
                        details.append(
                            f"整理模型使用 Lexi 已选 {model_selection.get('label') or (str(model_selection['provider']) + ' / ' + str(model_selection['model']))}"
                        )
                    if details:
                        notes.append("DSH 兼容层：已自动" + "；".join(details) + "。")
                    else:
                        notes.append("DSH 兼容层：已自动应用兼容 overlay。")
        elif wants_model_override:
            detail = (dump.stderr or dump.stdout or "").strip().splitlines()
            raise RuntimeError(
                "读取 DSH 当前组合失败，不能应用 Lexi 已选模型："
                + (detail[-1] if detail else f"退出码 {dump.returncode}")
            )
        elif notes is not None:
            detail = (dump.stderr or dump.stdout or "").strip()
            detail = detail.splitlines()[-1] if detail else f"退出码 {dump.returncode}"
            notes.append(f"DSH 兼容层：读取当前组合失败（{detail}），按 profile 原配置继续。")

    return _execute_headless(
        [*command, "--json", "-"],
        prompt=prompt,
        env=env,
        progress=progress,
        cancel=cancel,
        timeout=timeout,
    )


def _read_model_field(patch_text: str, field: str) -> str:
    """读取 agent-default-model 的 provider/model（用于无 overlay 的老 DSH）。"""
    in_default = False
    for line in patch_text.splitlines():
        if re.match(r"^\s*-\s*id:\s*agent-default-model\s*$", line):
            in_default = True
            continue
        if in_default:
            if re.match(r"^\s*-\s*id:\s*", line):
                break
            match = re.match(rf"^\s*{field}:\s*(.+?)\s*$", line)
            if match:
                return match.group(1).strip().strip("'\"")
    return ""


def _kill_process_tree(process: subprocess.Popen) -> None:
    """结束当前 headless 及其可能启动的子进程。"""
    lexi_jobs.kill_process_tree(process)


def _execute_headless(
    command: list[str],
    *,
    prompt: str,
    env: dict[str, str],
    progress: lexi_jobs.JobProgress | None,
    cancel: lexi_jobs.CancelScope | None,
    timeout: float,
) -> HeadlessResult:
    """运行 DSH --json，读取事件流，并支持取消/超时终止整个进程树。"""
    process = subprocess.Popen(
        command,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=str(VAULT),
        env=env,
        bufsize=1,
        creationflags=CREATE_NO_WINDOW,
    )
    if process.stdin is not None:
        try:
            process.stdin.write(prompt)
            process.stdin.close()
        except OSError:
            pass

    stdout_lines: list[str] = []
    stderr_lines: list[str] = []
    final_text = ""
    lock = threading.Lock()
    killed = {"reason": ""}

    def read_stdout() -> None:
        nonlocal final_text
        assert process.stdout is not None
        for raw_line in process.stdout:
            line = raw_line.rstrip("\r\n")
            stdout_lines.append(line)
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            if event.get("type") == "final":
                final_text = str(event.get("text") or "")
            if progress is not None:
                try:
                    lexi_jobs.classify_dsh_event(event, progress)
                except Exception:
                    pass

    def read_stderr() -> None:
        assert process.stderr is not None
        for raw_line in process.stderr:
            stderr_lines.append(raw_line.rstrip("\r\n"))

    stdout_thread = threading.Thread(target=read_stdout, daemon=True)
    stderr_thread = threading.Thread(target=read_stderr, daemon=True)
    stdout_thread.start()
    stderr_thread.start()

    deadline = time.monotonic() + max(1.0, float(timeout))
    timed_out = False
    cancelled = False
    try:
        while process.poll() is None:
            if cancel is not None and cancel.is_set():
                cancelled = True
                killed["reason"] = "取消"
                if progress is not None:
                    progress.set(phase="cancel", phase_label="正在取消并回滚…", detail="")
                    progress.event("收到取消请求，正在终止 DSH…", "warn")
                _kill_process_tree(process)
                break
            if time.monotonic() >= deadline:
                timed_out = True
                killed["reason"] = "超时"
                if progress is not None:
                    progress.set(phase="timeout", phase_label="整理超时，正在终止并回滚…", detail="")
                    progress.event("整理超过 60 分钟未结束，已终止。", "error")
                _kill_process_tree(process)
                break
            time.sleep(0.12)
        if killed["reason"]:
            try:
                process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                _kill_process_tree(process)
        else:
            process.wait()
        stdout_thread.join(timeout=5)
        stderr_thread.join(timeout=5)
    except Exception:
        _kill_process_tree(process)
        raise

    stdout_text = "\n".join(stdout_lines).strip()
    if final_text:
        stdout_text = final_text
    stderr_text = "\n".join(stderr_lines).strip()
    return HeadlessResult(
        returncode=124 if timed_out else (130 if cancelled else int(process.returncode or 0)),
        stdout=stdout_text,
        stderr=stderr_text,
        cancelled=cancelled,
        timed_out=timed_out,
    )


# ---------------------------------------------------------------------------
# 状态与校验
# ---------------------------------------------------------------------------


def pending_source_counts() -> tuple[int, int]:
    _state, _current, new, modified, _missing, _unchanged = llmwiki.compute_changes(False)
    return len(new), len(modified)


def lint_snapshot() -> tuple[int, str]:
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        code = llmwiki.lint_vault()
    return int(code), buffer.getvalue()


def baseline_text() -> str:
    try:
        state = dsh_sync.load_state(VAULT)
        since = dsh_sync.as_datetime(state.get("since")).strftime("%Y-%m-%d %H:%M:%S")
        return f"起始 {since} · 仅收录此后完成的对话"
    except Exception:
        return "尚未初始化：请运行 python tools/dsh_sync.py init"


def write_log(text: str) -> Path | None:
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        stamp = dsh_sync.local_now().strftime("%Y%m%d-%H%M%S")
        path = LOG_DIR / f"button-{stamp}.log"
        path.write_text(text, encoding="utf-8")
        return path
    except OSError:
        return None


def write_job_log(job_id: str, text: str) -> Path | None:
    """给每次整理写独立日志，避免同一秒内的失败覆盖前一次日志。"""
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        stamp = dsh_sync.local_now().strftime("%Y%m%d-%H%M%S")
        path = LOG_DIR / f"button-{stamp}-{job_id}.log"
        path.write_text(text, encoding="utf-8")
        return path
    except OSError:
        return None


def read_last_run() -> dict[str, object] | None:
    """读取上一次界面整理的结果；文件不存在或损坏时返回 None。"""
    try:
        data = json.loads(LAST_RUN_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def write_last_run(
    success: bool,
    status: str,
    report: str,
    timestamp: str,
    extra: dict[str, object] | None = None,
) -> None:
    try:
        LAST_RUN_FILE.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "version": 1,
            "timestamp": timestamp,
            "success": bool(success),
            "status": status,
            "report": report,
        }
        if isinstance(extra, dict):
            data.update(extra)
        LAST_RUN_FILE.write_text(
            json.dumps(data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except OSError:
        pass


def format_stamp(value: object) -> str:
    try:
        return dsh_sync.as_datetime(value).strftime("%m-%d %H:%M")
    except Exception:
        return str(value or "")


def install_icon_copy() -> None:
    """把图标部署到平台标准的本地应用目录。"""
    global LOCAL_ICON_ICO
    try:
        if not ASSET_ICON_ICO.is_file():
            return
        deployed = lexi_platform.deploy_icon(ASSET_ICON_ICO)
        LOCAL_ICON_ICO = deployed
    except OSError:
        pass


def current_icon_path() -> Path:
    return LOCAL_ICON_ICO if LOCAL_ICON_ICO.is_file() else ASSET_ICON_ICO


def enable_window_rounding(window: object) -> None:
    """应用平台特定的窗口圆角。macOS 已有原生圆角，无需操作。"""
    lexi_platform.enable_window_rounding(window)


def center_window(window: ctk.CTk | ctk.CTkToplevel, width: int, height: int) -> None:
    """按逻辑尺寸设置窗口并居中（跨平台，高 DPI 兼容）。"""
    try:
        if ScalingTracker is not None:
            scale = ScalingTracker.get_window_dpi_scaling(window)
        else:
            scale = 1.0
    except Exception:
        scale = 1.0
    screen_w, screen_h = lexi_platform.get_screen_size()
    physical_w = round(width * scale)
    physical_h = round(height * scale)
    x = max(0, (screen_w - physical_w) // 2)
    y = max(0, (screen_h - physical_h) // 2)
    try:
        window.geometry(f"{width}x{height}+{x}+{y}")
    except Exception:
        window.geometry(f"{width}x{height}")


@dataclass
class CopyResult:
    copied: list[tuple[Path, Path]] = field(default_factory=list)
    skipped: list[tuple[Path, str]] = field(default_factory=list)
    failed: list[tuple[Path, str]] = field(default_factory=list)


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _destination_for_source(destination: Path, source: Path) -> tuple[Path | None, Path | None]:
    """返回 (待写入路径, 相同内容的已有文件)。二者恰有一个为 None。"""
    source_hash: str | None = None
    for index in range(1, 10000):
        name = (
            source.name
            if index == 1
            else f"{source.stem} ({index}){source.suffix}"
        )
        candidate = destination / name
        if not candidate.exists():
            return candidate, None
        if not candidate.is_file():
            continue
        try:
            if candidate.stat().st_size != source.stat().st_size:
                continue
            if source_hash is None:
                source_hash = file_sha256(source)
            if source_hash == file_sha256(candidate):
                return None, candidate
        except OSError:
            continue
    raise OSError("同名文件过多，无法生成唯一文件名")


def copy_files_to_sources(
    paths: list[Path] | tuple[Path, ...],
    dest_dir: Path = SOURCES_DIR,
) -> CopyResult:
    """把文件复制到 sources，绝不覆盖已有来源。

    - 同名且内容相同：跳过；
    - 同名但内容不同：使用 ``name (2).ext`` 这样的新文件名；
    - 文件夹、不存在或复制失败：记录失败，不抛出到界面线程；
    - 已经在 sources 目录里的文件：跳过。
    """
    result = CopyResult()
    destination = Path(dest_dir)
    try:
        destination.mkdir(parents=True, exist_ok=True)
        destination_resolved = destination.resolve()
    except OSError as exc:
        for raw in paths:
            result.failed.append((Path(raw), f"sources 目录不可用：{exc}"))
        return result

    for raw in paths:
        source = Path(raw).expanduser()
        try:
            if not source.is_file():
                result.failed.append((source, "不是可读取的文件"))
                continue
            source_resolved = source.resolve()
            if source_resolved.is_relative_to(destination_resolved):
                result.skipped.append((source, "文件已在 sources 内"))
                continue

            target, duplicate = _destination_for_source(destination, source)
            if target is None:
                result.skipped.append(
                    (source, f"相同内容已存在于 {duplicate.name if duplicate else 'sources'}")
                )
                continue

            shutil.copy2(source, target)
            result.copied.append((source, target))
        except OSError as exc:
            result.failed.append((source, str(exc)))
    return result


def dashed_rounded_border_image(
    width: float,
    height: float,
    color: str,
    fill: str | None = None,
    radius: float = 22.0,
    thickness: float = 1.5,
    dash: float = 6.0,
    gap: float = 5.0,
    scale: int = 3,
) -> Image.Image:
    """生成高分辨率虚线圆角边框，供 CTkImage 在当前 DPI 下平滑缩放。"""
    image_w = int(round(width * scale))
    image_h = int(round(height * scale))
    image = Image.new("RGBA", (image_w, image_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    stroke = thickness * scale
    if fill:
        draw.rounded_rectangle(
            [0, 0, image_w - 1, image_h - 1],
            radius=radius * scale,
            fill=fill,
        )

    margin = stroke / 2
    x0, y0 = margin, margin
    x1, y1 = image_w - margin, image_h - margin
    path_radius = max(1.0, radius * scale - margin)
    points: list[tuple[float, float]] = []

    def add_line(xa: float, ya: float, xb: float, yb: float) -> None:
        steps = max(1, int(abs(xb - xa) + abs(yb - ya)))
        for i in range(steps + 1):
            f = i / steps
            points.append((xa + (xb - xa) * f, ya + (yb - ya) * f))

    def add_arc(cx: float, cy: float, rad: float, a0: float, a1: float) -> None:
        steps = max(2, int(abs(math.radians(a1 - a0)) * rad / 2))
        for i in range(steps + 1):
            angle = math.radians(a0 + (a1 - a0) * i / steps)
            points.append((cx + rad * math.cos(angle), cy + rad * math.sin(angle)))

    add_line(x0 + path_radius, y0, x1 - path_radius, y0)
    add_arc(x1 - path_radius, y0 + path_radius, path_radius, -90, 0)
    add_line(x1, y0 + path_radius, x1, y1 - path_radius)
    add_arc(x1 - path_radius, y1 - path_radius, path_radius, 0, 90)
    add_line(x1 - path_radius, y1, x0 + path_radius, y1)
    add_arc(x0 + path_radius, y1 - path_radius, path_radius, 90, 180)
    add_line(x0, y1 - path_radius, x0, y0 + path_radius)
    add_arc(x0 + path_radius, y0 + path_radius, path_radius, 180, 270)

    cumulative = [0.0]
    for i in range(1, len(points)):
        dx = points[i][0] - points[i - 1][0]
        dy = points[i][1] - points[i - 1][1]
        cumulative.append(cumulative[-1] + math.hypot(dx, dy))
    total = cumulative[-1]

    def point_at(distance: float) -> tuple[float, float]:
        if distance <= 0:
            return points[0]
        if distance >= total:
            return points[-1]
        index = bisect_left(cumulative, distance)
        if index == 0:
            return points[0]
        x_a, y_a = points[index - 1]
        x_b, y_b = points[index]
        distance_a, distance_b = cumulative[index - 1], cumulative[index]
        ratio = 0.0 if distance_b == distance_a else (distance - distance_a) / (distance_b - distance_a)
        return (x_a + (x_b - x_a) * ratio, y_a + (y_b - y_a) * ratio)

    on, off = dash * scale, gap * scale
    start = 0.0
    line_width = max(1, int(round(stroke)))
    while start < total:
        end = min(total, start + on)
        segment = [point_at(start)]
        for i in range(1, len(points) - 1):
            if start < cumulative[i] < end:
                segment.append(points[i])
        segment.append(point_at(end))
        draw.line(segment, fill=color, width=line_width, joint="curve")
        cap_radius = stroke / 2
        for px, py in (segment[0], segment[-1]):
            draw.ellipse(
                [px - cap_radius, py - cap_radius, px + cap_radius, py + cap_radius],
                fill=color,
            )
        start += on + off
    return image


# ---------------------------------------------------------------------------
# 图形界面
# ---------------------------------------------------------------------------


class LexiApp:
    def __init__(self, root: ctk.CTk):
        install_icon_copy()
        self.root = root
        self.root.withdraw()
        self.root.title("Lexi")
        self.root.configure(fg_color=BG)
        self.root.resizable(False, False)
        icon = current_icon_path()
        if icon.is_file():
            try:
                self.root.iconbitmap(default=str(icon))
            except Exception:
                pass
        self.busy = False
        self._job_kind: str | None = None
        self.dropped_files: list[Path] = []
        self.dnd_available = False
        if DND_AVAILABLE and TkinterDnD is not None:
            try:
                TkinterDnD.require(self.root)
                self.dnd_available = True
            except Exception:
                self.dnd_available = False
        self.messages: queue.Queue[tuple[str, object]] = queue.Queue()
        self.last_report = ""
        self.last_success: bool | None = None
        self.last_timestamp = ""
        self.details_window: ctk.CTkToplevel | None = None
        self.details_text: ctk.CTkTextbox | None = None
        self._details_mode = "report"
        self._update_available: lexi_update.UpdateInfo | None = None
        self._update_applied = False
        self._progress = lexi_jobs.JobProgress()
        self._cancel = lexi_jobs.CancelScope()
        self._last_job_kind: str | None = None
        self._last_dropped_files: list[Path] = []
        self._details_job_id = ""
        self._worker_thread: threading.Thread | None = None
        self._last_map_path = ""
        self.model_selection = None
        self.model_catalog: dict | None = None

        self._build_ui()
        self._update_drop_ui()
        self._load_last_run()
        self._update_info()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(100, self._poll_messages)
        self.root.after(250, self._tick_progress)
        self.root.after(120, self._finish_setup)

    # ---- 窗口与布局 -----------------------------------------------------

    def _finish_setup(self) -> None:
        try:
            center_window(self.root, WINDOW_WIDTH, WINDOW_HEIGHT)
            self.root.deiconify()
            self.root.update_idletasks()
            enable_window_rounding(self.root)
            self._focus()
        except Exception:
            pass

    def _focus(self) -> None:
        try:
            self.root.lift()
            self.root.focus_force()
        except Exception:
            pass

    def _build_ui(self) -> None:
        outer = ctk.CTkFrame(self.root, fg_color=BG, corner_radius=0)
        outer.pack(fill="both", expand=True, padx=30, pady=26)

        title_font = ctk.CTkFont(family=FONT_EN, size=30, weight="bold")
        desc_font = ctk.CTkFont(family=FONT_UI, size=13)
        meta_font = ctk.CTkFont(family=FONT_UI, size=11)
        button_font = ctk.CTkFont(family=FONT_UI, size=14, weight="bold")
        card_title_font = ctk.CTkFont(family=FONT_UI, size=13, weight="bold")
        card_body_font = ctk.CTkFont(family=FONT_UI, size=12)
        link_font = ctk.CTkFont(family=FONT_UI, size=11)

        ctk.CTkLabel(
            outer,
            text="Lexi",
            font=title_font,
            text_color=TEXT,
            anchor="w",
            height=44,
        ).pack(fill="x")

        ctk.CTkLabel(
            outer,
            text="把 DSH 对话与本地文件编译进 Obsidian 知识库",
            font=desc_font,
            text_color=TEXT,
            anchor="w",
        ).pack(fill="x", pady=(12, 0))

        self.info_label = ctk.CTkLabel(
            outer,
            text="",
            font=meta_font,
            text_color=MUTED,
            anchor="w",
            justify="left",
            wraplength=450,
            height=22,
        )
        self.info_label.pack(fill="x", pady=(6, 0))

        self.button = ctk.CTkButton(
            outer,
            text="开始整理新增对话",
            font=button_font,
            fg_color=WHITE,
            hover_color=WHITE_HOVER,
            text_color="#111113",
            text_color_disabled=DISABLED_TEXT,
            corner_radius=28,
            height=56,
            border_width=0,
            command=self._start,
        )
        self.button.pack(fill="x", pady=(22, 0))

        ctk.CTkFrame(outer, fg_color=BORDER, height=1, corner_radius=0).pack(
            fill="x", pady=(20, 0)
        )

        drop_normal_image = dashed_rounded_border_image(
            DROP_ZONE_WIDTH,
            DROP_ZONE_HEIGHT,
            DROP_BORDER,
            fill=DROP_FILL,
        )
        drop_active_image = dashed_rounded_border_image(
            DROP_ZONE_WIDTH,
            DROP_ZONE_HEIGHT,
            DROP_BORDER_ACTIVE,
            fill=DROP_FILL,
        )
        self.drop_border_normal = ctk.CTkImage(
            light_image=drop_normal_image,
            dark_image=drop_normal_image,
            size=(DROP_ZONE_WIDTH, DROP_ZONE_HEIGHT),
        )
        self.drop_border_active = ctk.CTkImage(
            light_image=drop_active_image,
            dark_image=drop_active_image,
            size=(DROP_ZONE_WIDTH, DROP_ZONE_HEIGHT),
        )

        self.drop_zone = ctk.CTkFrame(
            outer,
            fg_color=BG,
            height=DROP_ZONE_HEIGHT,
            corner_radius=0,
        )
        self.drop_zone.pack(fill="x", pady=(16, 0))
        self.drop_zone.pack_propagate(False)
        self.drop_border_label = ctk.CTkLabel(
            self.drop_zone,
            image=self.drop_border_normal,
            text="",
            fg_color=BG,
        )
        self.drop_border_label.pack(fill="both", expand=True)

        drop_title_font = ctk.CTkFont(family=FONT_UI, size=14, weight="bold")
        drop_subtitle_font = ctk.CTkFont(family=FONT_UI, size=11)
        self.drop_title = ctk.CTkLabel(
            self.drop_zone,
            text="拖入文件到 sources",
            font=drop_title_font,
            fg_color=DROP_FILL,
            text_color=TEXT,
            anchor="center",
            justify="center",
            wraplength=380,
        )
        self.drop_title.place(relx=0.5, rely=0.42, anchor="center")
        self.drop_subtitle = ctk.CTkLabel(
            self.drop_zone,
            text="或点击选择文件",
            font=drop_subtitle_font,
            fg_color=DROP_FILL,
            text_color=MUTED,
            anchor="center",
            justify="center",
            wraplength=380,
        )
        self.drop_subtitle.place(relx=0.5, rely=0.61, anchor="center")
        self.drop_clear = ctk.CTkButton(
            self.drop_zone,
            text="清除",
            width=46,
            height=26,
            corner_radius=13,
            fg_color=DROP_FILL,
            hover_color=SURFACE_HOVER,
            text_color=MUTED,
            font=ctk.CTkFont(family=FONT_UI, size=10),
            border_width=0,
            command=self._clear_drop,
        )

        self.file_button = ctk.CTkButton(
            outer,
            text="提交并编译",
            font=button_font,
            fg_color=SURFACE_HOVER,
            hover_color=SURFACE_HOVER,
            text_color=DISABLED_TEXT,
            text_color_disabled=DISABLED_TEXT,
            corner_radius=28,
            height=56,
            border_width=0,
            state="disabled",
            command=self._start_files,
        )
        self.file_button.pack(fill="x", pady=(14, 0))

        self.progress_holder = ctk.CTkFrame(
            outer,
            fg_color=BG,
            height=4,
            corner_radius=0,
        )
        self.progress_holder.pack(fill="x", pady=(14, 0))
        self.progress_bar = ctk.CTkProgressBar(
            self.progress_holder,
            height=4,
            corner_radius=2,
            fg_color=TRACK,
            progress_color=WHITE,
            mode="indeterminate",
        )

        self.status_label = ctk.CTkLabel(
            outer,
            text="就绪。",
            font=meta_font,
            text_color=MUTED,
            anchor="w",
            justify="left",
            wraplength=450,
            height=22,
        )
        self.status_label.pack(fill="x", pady=(10, 0))

        self.progress_card = ctk.CTkFrame(
            outer,
            fg_color=SURFACE,
            corner_radius=18,
            border_width=1,
            border_color=BORDER,
        )
        progress_inner = ctk.CTkFrame(self.progress_card, fg_color=SURFACE, corner_radius=0)
        progress_inner.pack(fill="x", padx=16, pady=12)
        progress_head = ctk.CTkFrame(progress_inner, fg_color=SURFACE, corner_radius=0)
        progress_head.pack(fill="x")
        self.progress_title = ctk.CTkLabel(
            progress_head,
            text="当前任务",
            font=ctk.CTkFont(family=FONT_UI, size=12, weight="bold"),
            text_color=TEXT,
            anchor="w",
        )
        self.progress_title.pack(side="left")
        self.progress_timer = ctk.CTkLabel(
            progress_head,
            text="00:00",
            font=meta_font,
            text_color=MUTED,
            anchor="e",
        )
        self.progress_timer.pack(side="right")
        self.progress_phase = ctk.CTkLabel(
            progress_inner,
            text="",
            font=card_body_font,
            text_color=TEXT,
            anchor="w",
            justify="left",
            wraplength=420,
        )
        self.progress_phase.pack(fill="x", pady=(8, 0))
        self.progress_meta = ctk.CTkLabel(
            progress_inner,
            text="",
            font=meta_font,
            text_color=MUTED,
            anchor="w",
            justify="left",
            wraplength=420,
        )
        self.progress_meta.pack(fill="x", pady=(4, 0))
        progress_actions = ctk.CTkFrame(progress_inner, fg_color=SURFACE, corner_radius=0)
        progress_actions.pack(fill="x", pady=(8, 0))
        self.cancel_button = ctk.CTkButton(
            progress_actions,
            text="取消整理",
            font=ctk.CTkFont(family=FONT_UI, size=11),
            fg_color=BG,
            hover_color=SURFACE_HOVER,
            text_color=MUTED,
            text_color_disabled=DISABLED_TEXT,
            corner_radius=15,
            height=30,
            width=88,
            border_width=1,
            border_color=BORDER,
            command=self._request_cancel,
        )
        self.cancel_button.pack(side="left")
        self.retry_button = ctk.CTkButton(
            progress_actions,
            text="重试上一次",
            font=ctk.CTkFont(family=FONT_UI, size=11, weight="bold"),
            fg_color=WHITE,
            hover_color=WHITE_HOVER,
            text_color="#111113",
            text_color_disabled=DISABLED_TEXT,
            corner_radius=15,
            height=30,
            width=88,
            border_width=0,
            command=self._retry_last,
        )
        self.retry_button.pack(side="left", padx=(8, 0))
        self.progress_card.pack(fill="x", pady=(14, 0))
        self.progress_card.pack_forget()

        self.card = ctk.CTkFrame(
            outer,
            fg_color=SURFACE,
            corner_radius=22,
            border_width=1,
            border_color=BORDER,
        )
        self.card.pack(fill="x", pady=(20, 0))
        card_inner = ctk.CTkFrame(self.card, fg_color=SURFACE, corner_radius=0)
        card_inner.pack(fill="x", padx=18, pady=16)

        card_head = ctk.CTkFrame(card_inner, fg_color=SURFACE, corner_radius=0)
        card_head.pack(fill="x")
        ctk.CTkLabel(
            card_head,
            text="上次整理",
            font=card_title_font,
            text_color=TEXT,
            anchor="w",
        ).pack(side="left")
        self.last_time_label = ctk.CTkLabel(
            card_head,
            text="尚无记录",
            font=meta_font,
            text_color=MUTED,
            anchor="e",
        )
        self.last_time_label.pack(side="right")

        self.last_status_label = ctk.CTkLabel(
            card_inner,
            text="",
            font=card_body_font,
            text_color=MUTED,
            anchor="w",
            justify="left",
            wraplength=420,
            height=24,
        )
        self.last_status_label.pack(fill="x", pady=(10, 0))

        self.details_button = ctk.CTkButton(
            card_inner,
            text="查看详情 ›",
            font=link_font,
            fg_color="transparent",
            hover_color=SURFACE_HOVER,
            text_color=TEXT,
            text_color_disabled=DISABLED_TEXT,
            corner_radius=15,
            height=30,
            width=88,
            border_width=0,
            state="disabled",
            command=self._show_details,
        )
        self.details_button.pack(anchor="e", pady=(6, 0))

        footer = ctk.CTkFrame(outer, fg_color="transparent", corner_radius=0)
        footer.pack(fill="x", pady=(18, 0))
        ctk.CTkLabel(
            footer,
            text="对话与文件 → Obsidian · 本地运行",
            font=ctk.CTkFont(family=FONT_UI, size=10),
            text_color=MUTED,
            anchor="w",
        ).pack(side="left")
        self.update_button = ctk.CTkButton(
            footer,
            text="检查更新",
            font=ctk.CTkFont(family=FONT_UI, size=10),
            fg_color="transparent",
            hover_color=SURFACE_HOVER,
            text_color=MUTED,
            text_color_disabled=DISABLED_TEXT,
            corner_radius=14,
            height=28,
            width=118,
            border_width=0,
            command=self._on_update_click,
        )
        self.update_button.pack(side="right")
        self.update_version_label = ctk.CTkLabel(
            footer,
            text=f"v{lexi_update.APP_VERSION}",
            font=ctk.CTkFont(family=FONT_UI, size=10),
            text_color=MUTED,
            anchor="e",
        )
        self.update_version_label.pack(side="right", padx=(0, 8))

        self._bind_drop_zone()
        self._refresh_progress_panel()

    # ---- 状态与结果 -----------------------------------------------------

    def _update_info(self) -> None:
        self.info_label.configure(text=baseline_text())

    def _load_last_run(self) -> None:
        self._apply_last_run(read_last_run())

    def _apply_last_run(self, data: dict[str, object] | None) -> None:
        if not data:
            self.last_report = ""
            self.last_success = None
            self.last_timestamp = ""
            self.last_time_label.configure(text="尚无记录")
            self.last_status_label.configure(
                text="点击上方按钮，开始第一次整理。", text_color=MUTED
            )
            self._set_details_enabled(False)
            self._refresh_details()
            return

        self.last_report = str(data.get("report") or "")
        self.last_success = bool(data.get("success"))
        self.last_timestamp = str(data.get("timestamp") or "")
        stamp = format_stamp(self.last_timestamp)
        self.last_time_label.configure(text=stamp or "尚无记录")
        self.last_status_label.configure(
            text=str(data.get("status") or "上次整理已记录。"),
            text_color=TEXT if self.last_success else ERROR,
        )
        self._set_details_enabled(bool(self.last_report))
        self._refresh_details()

    def _set_details_enabled(self, enabled: bool) -> None:
        self.details_button.configure(state="normal" if enabled else "disabled")

    def _record_last_run(self, success: bool, status: str, report: str) -> None:
        timestamp = dsh_sync.local_now().isoformat(timespec="seconds")
        progress = self._progress.snapshot()
        extra = {
            "job_id": str(progress.get("job_id") or ""),
            "job_kind": self._last_job_kind or "",
            "model_label": str(progress.get("model_label") or ""),
            "elapsed": float(progress.get("elapsed") or 0.0),
            "map_file": getattr(self, "_last_map_path", ""),
        }
        write_last_run(success, status, report, timestamp, extra=extra)
        self._apply_last_run(
            {
                "success": success,
                "status": status,
                "report": report,
                "timestamp": timestamp,
                **extra,
            }
        )

    # ---- 文件拖放区 -----------------------------------------------------

    def _bind_drop_zone(self) -> None:
        click_targets = [
            self.drop_zone,
            self.drop_border_label,
            self.drop_title,
            self.drop_subtitle,
        ]
        for widget in click_targets:
            try:
                widget.bind("<Button-1>", self._on_drop_zone_click)
                widget.configure(cursor="hand2")
            except Exception:
                pass
        if not self.dnd_available:
            return
        for widget in click_targets + [self.drop_clear]:
            try:
                widget.drop_target_register(DND_FILES)
                widget.dnd_bind("<<Drop>>", self._on_drop)
            except Exception:
                pass

    def _on_drop(self, event: object):
        if self.busy:
            return DND_REFUSE
        raw = getattr(event, "data", "")
        if isinstance(raw, (list, tuple)):
            paths = list(raw)
        else:
            try:
                paths = self.root.tk.splitlist(str(raw))
            except Exception:
                paths = str(raw).split()
        self._add_files(paths)
        return DND_COPY

    def _on_drop_zone_click(self, _event: object = None) -> None:
        self._choose_files()

    def _choose_files(self) -> None:
        if self.busy:
            return
        try:
            chosen = filedialog.askopenfilenames(
                parent=self.root,
                title="选择要提交的来源文件",
                filetypes=[("所有文件", "*.*")],
            )
        except Exception:
            return
        if chosen:
            self._add_files(chosen)

    def _add_files(self, raw_paths: object) -> None:
        if self.busy:
            return
        if isinstance(raw_paths, (str, Path)):
            raw_paths = [raw_paths]
        existing = set(self.dropped_files)
        added = 0
        ignored = 0
        for raw in raw_paths or []:  # type: ignore[union-attr]
            try:
                path = Path(str(raw)).expanduser()
                if not path.is_file():
                    ignored += 1
                    continue
                path = path.resolve()
            except OSError:
                ignored += 1
                continue
            if path not in existing:
                self.dropped_files.append(path)
                existing.add(path)
                added += 1
        if added:
            self._update_drop_ui()
            if ignored:
                self.status_label.configure(
                    text=f"已添加 {added} 个文件；已忽略 {ignored} 个非文件项目。",
                    text_color=MUTED,
                )
            else:
                self.status_label.configure(
                    text=f"已选择 {len(self.dropped_files)} 个文件，等待提交。",
                    text_color=MUTED,
                )
        elif ignored:
            self.status_label.configure(
                text="只支持提交文件，文件夹会被忽略。",
                text_color=MUTED,
            )

    def _clear_drop(self) -> None:
        if self.busy or not self.dropped_files:
            return
        self.dropped_files.clear()
        self._update_drop_ui()
        self.status_label.configure(text="就绪。", text_color=MUTED)

    def _update_drop_ui(self) -> None:
        if self.dropped_files:
            count = len(self.dropped_files)
            names = "、".join(path.name for path in self.dropped_files[:2])
            if count > 2:
                names += " 等"
            self.drop_title.configure(text=f"已选择 {count} 个文件")
            self.drop_subtitle.configure(text=names)
            self.drop_border_label.configure(image=self.drop_border_active)
            self.drop_clear.place(relx=1.0, x=-12, y=10, anchor="ne")
        else:
            self.drop_title.configure(text="拖入文件到 sources")
            self.drop_subtitle.configure(
                text="或点击选择文件" if self.dnd_available else "点击选择文件"
            )
            self.drop_border_label.configure(image=self.drop_border_normal)
            self.drop_clear.place_forget()
        self._refresh_buttons()

    def _refresh_buttons(self) -> None:
        if self.busy:
            if self._job_kind == "update":
                self.button.configure(state="disabled", text="开始整理新增对话")
                self.file_button.configure(
                    state="disabled",
                    text="提交并编译",
                    fg_color=SURFACE_HOVER,
                    hover_color=SURFACE_HOVER,
                    text_color=DISABLED_TEXT,
                    text_color_disabled=DISABLED_TEXT,
                )
                self.update_button.configure(state="disabled")
                return
            self.button.configure(
                state="disabled",
                text="正在整理…" if self._job_kind == "conversation" else "开始整理新增对话",
            )
            self.file_button.configure(
                state="disabled",
                text="正在整理…" if self._job_kind == "files" else "提交并编译",
                fg_color=SURFACE_HOVER,
                hover_color=SURFACE_HOVER,
                text_color=DISABLED_TEXT,
                text_color_disabled=DISABLED_TEXT,
            )
            self.update_button.configure(state="disabled")
            self._refresh_progress_panel()
            return

        self.button.configure(state="normal", text="开始整理新增对话")
        if self.dropped_files:
            self.file_button.configure(
                state="normal",
                text="提交并编译",
                fg_color=WHITE,
                hover_color=WHITE_HOVER,
                text_color="#111113",
                text_color_disabled=DISABLED_TEXT,
            )
        else:
            self.file_button.configure(
                state="disabled",
                text="提交并编译",
                fg_color=SURFACE_HOVER,
                hover_color=SURFACE_HOVER,
                text_color=DISABLED_TEXT,
                text_color_disabled=DISABLED_TEXT,
            )
        self.update_button.configure(state="disabled" if self._update_applied else "normal")
        self._refresh_progress_panel()

    def _start_files(self) -> None:
        if self.busy or not self.dropped_files:
            return
        selected = list(self.dropped_files)
        self._last_job_kind = "files"
        self._last_dropped_files = list(selected)
        self._progress.start("files")
        self._cancel.reset()
        lexi_jobs.write_active_job(VAULT, self._progress.snapshot())
        self._set_busy(True, "files")
        self.status_label.configure(text="正在复制文件到 sources…", text_color=MUTED)
        self._worker_thread = threading.Thread(
            target=self._worker_files, args=(selected,), daemon=True
        )
        self._worker_thread.start()

    # ---- 按钮交互 -------------------------------------------------------

    def _set_busy(self, busy: bool, job_kind: str | None = None) -> None:
        self.busy = busy
        self._job_kind = job_kind if busy else None
        if busy:
            self.progress_bar.pack(fill="x")
            self.progress_bar.start()
        else:
            self.progress_bar.stop()
            self.progress_bar.set(0)
            self.progress_bar.pack_forget()
        self._refresh_buttons()

    def _start(self) -> None:
        if self.busy:
            return
        self._last_job_kind = "conversation"
        self._last_dropped_files = []
        self._progress.start("conversation")
        self._cancel.reset()
        lexi_jobs.write_active_job(VAULT, self._progress.snapshot())
        self._set_busy(True, "conversation")
        self.status_label.configure(
            text="正在检查并归档新增对话…", text_color=MUTED
        )
        self._worker_thread = threading.Thread(target=self._worker, daemon=True)
        self._worker_thread.start()

    # ---- 自更新 ---------------------------------------------------------

    def _on_update_click(self) -> None:
        if self.busy or self._update_applied:
            return
        if self._update_available is not None:
            self._set_busy(True, "update")
            self.status_label.configure(
                text=f"正在下载并安装 v{self._update_available.version}…",
                text_color=MUTED,
            )
            self._worker_thread = threading.Thread(
                target=self._worker_update_apply,
                args=(self._update_available,),
                daemon=True,
            )
            self._worker_thread.start()
            return
        self._set_busy(True, "update")
        self.status_label.configure(text="正在检查更新…", text_color=MUTED)
        self._worker_thread = threading.Thread(
            target=self._worker_update_check, daemon=True
        )
        self._worker_thread.start()

    def _worker_update_check(self) -> None:
        try:
            info = lexi_update.check_for_update()
        except Exception as exc:  # noqa: BLE001
            self.messages.put(("update_error", f"检查更新失败：{exc}"))
        else:
            self.messages.put(("update_checked", info))

    def _worker_update_apply(self, info: lexi_update.UpdateInfo) -> None:
        try:
            result = lexi_update.perform_update(
                VAULT,
                info,
                progress=lambda text: self.messages.put(("status", text)),
            )
        except Exception as exc:  # noqa: BLE001
            self.messages.put(("update_error", f"更新失败：{exc}"))
        else:
            self.messages.put(("update_done", result))

    # ---- 整理流程 -------------------------------------------------------

    def _request_cancel(self) -> None:
        if self._job_kind not in ("conversation", "files") or not self._progress.running():
            return
        self._cancel.request()
        self._progress.request_cancel()
        self.progress_phase.configure(text="正在取消并回滚…")
        self.status_label.configure(text="正在取消整理并恢复任务前状态…", text_color=MUTED)
        self.cancel_button.configure(state="disabled", text="正在取消…")

    def _retry_last(self) -> None:
        if self.busy:
            return
        if self._last_job_kind == "files" and self._last_dropped_files:
            self._start_files()
        else:
            self._start()

    def _tick_progress(self) -> None:
        try:
            self._refresh_progress_panel()
            if self._progress.running():
                current = self._progress.snapshot()
                lexi_jobs.write_job_state(VAULT, current)
                lexi_jobs.write_active_job(VAULT, current)
        except Exception:
            pass
        if self.root.winfo_exists():
            self.root.after(250, self._tick_progress)

    def _refresh_progress_panel(self) -> None:
        snap = self._progress.snapshot()
        active = bool(snap.get("started_at")) and snap.get("status") in ("running", "success", "failed")
        failure = snap.get("status") == "failed"
        show = bool(snap.get("started_at")) and (
            self.busy and self._job_kind in ("conversation", "files") or failure
        )
        try:
            if not show:
                if self.progress_card.winfo_manager():
                    self.progress_card.pack_forget()
                return
            if not self.progress_card.winfo_manager():
                # 位于状态标签之后、上次整理卡片之前。
                self.progress_card.pack(fill="x", pady=(14, 0), before=self.card)
            is_running = bool(snap.get("status") == "running")
            phase_label = str(snap.get("phase_label") or "")
            if snap.get("status") == "success":
                phase_label = "已通过校验。"
            elif failure:
                phase_label = phase_label or "任务失败。"
            title = "当前任务" if is_running else ("整理失败" if failure else "整理完成")
            self.progress_title.configure(text=title)
            self.progress_timer.configure(text=lexi_jobs.format_elapsed(float(snap.get("elapsed") or 0)))
            self.progress_phase.configure(text=phase_label or "准备中…")
            bits: list[str] = []
            if snap.get("model"):
                bits.append(str(lexi_jobs.display_model(str(snap.get("provider") or ""), str(snap["model"]))))
            if snap.get("steps"):
                bits.append(f"{int(snap['steps'])} 轮")
            if snap.get("tools"):
                bits.append(f"{int(snap['tools'])} 次工具")
            usage_text = lexi_jobs.format_usage(snap.get("usage"))
            if usage_text:
                bits.append(usage_text)
            self.progress_meta.configure(text=" · ".join(bits) or "正在启动模型…")
            self.cancel_button.configure(
                state="normal" if is_running and not snap.get("cancel_requested") else "disabled",
                text="正在取消…" if snap.get("cancel_requested") else "取消整理",
            )
            self.retry_button.configure(
                state="normal" if failure and not self.busy else "disabled"
            )
        except Exception:
            pass

    def _job_log_text(self) -> str:
        snap = self._progress.snapshot()
        label = "对话整理" if snap.get("kind") == "conversation" else "文件整理"
        lines = [f"任务：{label}", f"状态：{snap.get('status') or 'idle'}"]
        if snap.get("model"):
            lines.append(
                f"模型：{lexi_jobs.display_model(str(snap.get('provider') or ''), str(snap['model']))}"
            )
        events = snap.get("events") or []
        if events:
            lines.append("--- 过程 ---")
            for item in events[-60:]:
                lines.append(str(item.get("text") or ""))
        if snap.get("detail"):
            lines.append(f"--- 结果 ---\n{snap['detail']}")
        return "\n".join(lines)

    def _history_text(self) -> str:
        entries = lexi_jobs.read_history(VAULT)
        if not entries:
            return (
                "还没有整理历史。\n\n"
                "每次整理都会记录阶段、模型、耗时和用量；失败或取消时还会说明回滚结果。"
            )
        blocks: list[str] = []
        for item in reversed(entries[-12:]):
            status = "成功" if item.get("success") else "未完成/失败"
            when = format_stamp(item.get("started_at"))
            title = "对话整理" if item.get("kind") == "conversation" else "文件整理"
            head = f"{when} · {title} · {status}"
            meta = []
            if item.get("model"):
                meta.append(
                    lexi_jobs.display_model(
                        str(item.get("provider") or ""), str(item.get("model"))
                    )
                )
            meta.append(f"耗时 {lexi_jobs.format_elapsed(float(item.get('elapsed') or 0))}")
            usage = lexi_jobs.format_usage(item.get("usage"))
            if usage:
                meta.append(usage)
            lines = [head, " · ".join(meta)]
            detail = str(item.get("detail") or item.get("status_text") or "")
            if detail:
                lines.append(detail)
            events = item.get("events") or []
            if events:
                lines.append("最近过程：" + "；".join(str(e.get("text") or "") for e in events[-3:]))
            blocks.append("\n".join(lines))
        return "\n\n".join(blocks)

    def _emit_done(self, success: bool, status: str, report: str, clear_drop: bool = False) -> None:
        state = "success" if success else "failed"
        self._progress.finalize(state, status, retryable=not success)
        snapshot = self._progress.snapshot()
        lexi_jobs.write_job_state(VAULT, snapshot)
        lexi_jobs.write_active_job(VAULT, None)
        try:
            record = dict(snapshot)
            record["success"] = bool(success)
            record["status_text"] = status
            lexi_jobs.append_history(VAULT, record)
        except Exception:
            pass
        try:
            lexi_jobs.cleanup_job_backups(VAULT)
        except Exception:
            pass
        try:
            lexi_graph.cleanup_maps(VAULT)
        except Exception:
            pass
        self.messages.put(
            (
                "done",
                {
                    "success": bool(success),
                    "status": status,
                    "report": report,
                    "clear_drop": bool(clear_drop),
                    "job_kind": self._last_job_kind or self._job_kind,
                },
            )
        )

    def _begin_snapshot(self, job_id: str) -> lexi_jobs.JobSnapshot | None:
        snapshot = lexi_jobs.JobSnapshot(VAULT, job_id)
        try:
            snapshot.create(include_sources=True)
        except OSError as exc:
            self._progress.event(f"创建任务前快照失败：{exc}", "warn")
            return None
        return snapshot

    def _rollback_after_failure(
        self, snapshot: lexi_jobs.JobSnapshot | None, reason: str
    ) -> str:
        if snapshot is None:
            return "没有可用的任务前快照，未能自动回滚。"
        try:
            outcome = snapshot.restore()
            source_outcome = snapshot.restore_sources()
        except Exception as exc:  # noqa: BLE001
            return f"自动回滚发生错误：{exc}"
        errors = list(outcome.get("errors") or []) + list(source_outcome.get("errors") or [])
        if errors:
            return "自动回滚未完成：" + "；".join(str(item) for item in errors)
        text = ""
        if outcome.get("removed"):
            text += f"已移除 {outcome['removed']} 个未完成页面；"
        if outcome.get("restored"):
            text += f"已恢复 {outcome['restored']} 个 wiki/状态文件。"
        if not text:
            text = "任务前没有可恢复的 wiki/状态文件。"
        if source_outcome.get("restored"):
            text += f"已恢复 {source_outcome['restored']} 个被改动的 sources 文件；"
        if source_outcome.get("quarantined"):
            text += f"已将 {source_outcome['quarantined']} 个任务中新增的可疑来源移入 .llmwiki/quarantine；"
        return text + f"（{reason}）"

    def _model_payload(self) -> dict[str, str] | None:
        selection = getattr(self, "model_selection", None)
        if selection is None:
            return None
        return {
            "provider": selection.provider,
            "model": selection.model,
            "reasoningEffort": selection.effort,
            "label": selection.display_label,
        }

    def _write_map_for_snapshot(
        self, snapshot: lexi_jobs.JobSnapshot | None, job_id: str
    ) -> str:
        """成功时比较任务前快照与当前 wiki，保存本次知识增量地图。"""
        if snapshot is None or not snapshot.exists:
            return ""
        try:
            before = lexi_graph.scan_wiki(snapshot.root / "files" / "wiki")
            after = lexi_graph.scan_wiki(VAULT / "wiki")
            knowledge_map = lexi_graph.build_map(before, after, job_id=job_id)
            return str(lexi_graph.save_map(VAULT, knowledge_map))
        except Exception as exc:  # noqa: BLE001
            self._progress.event(f"知识地图生成失败：{exc}", "warn")
            return ""

    def _run_headless_and_verify(
        self,
        prompt_file: Path,
        preflight: list[str],
        running_status: str,
        log_header: str = "DSH 最终汇报",
        *,
        snapshot: lexi_jobs.JobSnapshot | None = None,
        batch_sources: list[str] | None = None,
        batch_index: int = 1,
        batch_total: int = 1,
        write_map: bool = True,
        source_notes: dict[str, str] | None = None,
        extra_prompt_notes: str = "",
    ) -> tuple[bool, str, str]:
        self.messages.put(("status", running_status))
        if not prompt_file.is_file():
            raise RuntimeError(f"找不到提示词文件：{prompt_file}")
        base_prompt = prompt_file.read_text(encoding="utf-8")
        selection = getattr(self, "model_selection", None)
        catalog = getattr(self, "model_catalog", None)
        option = (
            lexi_models.option_for_selection(catalog, selection)
            if selection is not None
            else None
        )
        prompt = base_prompt + (
            lexi_models.adaptation_prompt(option) if option is not None else ""
        )
        if batch_sources:
            prompt += lexi_batches.prompt_addendum(
                batch_sources,
                batch_index,
                batch_total,
                source_notes=source_notes,
                extra_notes=extra_prompt_notes,
            )
        payload = self._model_payload()
        if selection is not None:
            self._progress.set(
                provider=selection.provider,
                model=selection.model,
                model_label=selection.display_label,
                reasoning_effort=selection.effort,
            )

        max_attempts = 3
        attempt = 1
        repair_used = False
        can_retry = snapshot is not None and snapshot.exists
        attempt_records: list[str] = []
        job_id = str(self._progress.snapshot().get("job_id") or "")
        self._last_map_path = ""
        self._progress.set(
            max_attempts=max_attempts,
            attempt=1,
            batch_index=batch_index,
            batch_total=batch_total,
        )

        def retry_block() -> str:
            if not attempt_records:
                return ""
            return "\n\n--- 自动重试记录 ---\n" + "\n".join(attempt_records)

        def cancel_result(returncode: int) -> tuple[bool, str, str]:
            rollback_note = self._rollback_after_failure(snapshot, "用户取消")
            report = (
                "整理已取消。\n\n"
                + f"--- 回滚 ---\n{rollback_note}\n"
                + retry_block()
            )
            log_path = write_job_log(
                job_id or "cancelled",
                "\n".join(preflight)
                + f"\n=== 取消（{returncode}） ===\n{rollback_note}\n"
                + "\n".join(attempt_records),
            )
            if log_path:
                report += f"\n日志：{log_path}"
            return False, "已取消并回滚。", report

        while True:
            self._progress.set(
                attempt=attempt,
                phase="model",
                phase_label=(
                    "正在启动 DSH headless…"
                    if attempt == 1
                    else f"第 {attempt} 次尝试：正在调用 DSH…"
                ),
            )
            self._progress.event(f"第 {attempt} 次尝试：调用 DSH headless", "info")
            notes: list[str] = []
            result = run_headless(
                prompt,
                notes,
                progress=self._progress,
                cancel=self._cancel,
                timeout=3600,
                model_selection=payload,
            )
            returncode, stdout, stderr = (
                int(result.returncode),
                result.stdout,
                result.stderr,
            )
            if result.cancelled:
                return cancel_result(returncode)

            snapshot_state = self._progress.snapshot()
            actual_model = str(
                snapshot_state.get("model_label")
                or snapshot_state.get("model")
                or ""
            )
            compat_notes = ([f"实际模型：{actual_model}"] if actual_model else []) + notes

            if result.timed_out:
                detail = (stderr or stdout or "").strip()
                if len(detail) > 2500:
                    detail = detail[-2500:]
                rollback_note = self._rollback_after_failure(snapshot, "整理超时")
                report = (
                    "整理超时。\n\n"
                    + "--- 错误信息 ---\n"
                    + f"{detail or '（没有错误输出）'}\n\n"
                    + "--- 回滚 ---\n"
                    + f"{rollback_note}\n"
                    + retry_block()
                )
                log_path = write_job_log(
                    job_id or "timeout",
                    "\n".join(preflight)
                    + f"\n=== headless 超时（{returncode}） ===\n{detail}\n\n{rollback_note}\n",
                )
                if log_path:
                    report += f"\n日志：{log_path}"
                return False, "整理超时，已自动回滚。", report

            if returncode != 0:
                detail = (stderr or "").strip() or (stdout or "").strip()
                if len(detail) > 2500:
                    detail = detail[-2500:]
                error_text = "\n".join(part for part in (stderr or "", stdout or "") if part)
                kind = lexi_retry.classify_error(error_text)
                retryable_here = kind == "transient" and can_retry and attempt < max_attempts
                rollback_note = self._rollback_after_failure(
                    snapshot,
                    "临时错误，已回滚准备自动重试"
                    if retryable_here
                    else "DSH 返回非零退出码",
                )
                if retryable_here:
                    short = (detail.splitlines()[-1] if detail else "临时网络/服务错误")[:180]
                    attempt_records.append(
                        f"第 {attempt} 次：临时错误（{short}），已回滚，准备自动重试。"
                    )
                    delay = 2.0 * attempt
                    self._progress.set(
                        phase_label=f"遇到临时错误，{delay:.0f} 秒后第 {attempt + 1} 次尝试…"
                    )
                    self._progress.event(
                        f"第 {attempt} 次遇到临时错误，已回滚，将在 {delay:.0f} 秒后自动重试",
                        "warn",
                    )
                    if self._cancel.wait(delay):
                        return cancel_result(returncode)
                    attempt += 1
                    continue

                if kind == "transient":
                    status = "多次重试仍失败，已自动回滚。"
                elif kind == "fatal":
                    status = "整理失败，已自动回滚。"
                else:
                    status = "整理失败，已自动回滚。"
                report = (
                    "整理失败。\n\n"
                    + f"退出码：{returncode}\n\n"
                    + "--- 错误信息 ---\n"
                    + f"{detail or '（没有错误输出）'}\n\n"
                    + "--- 回滚 ---\n"
                    + f"{rollback_note}\n"
                    + retry_block()
                )
                hint = dsh_compat.explain_headless_error(error_text)
                if hint:
                    report += f"\n--- 诊断 ---\n{hint}\n"
                if compat_notes:
                    report += "\n--- DSH 兼容层 ---\n" + "\n".join(compat_notes) + "\n"
                log_path = write_job_log(
                    job_id or "failed",
                    "\n".join(preflight)
                    + f"\n=== headless 失败（{returncode}） ===\n{detail}\n\n{rollback_note}\n"
                    + "\n".join(attempt_records),
                )
                if log_path:
                    report += f"\n日志：{log_path}"
                return False, status, report

            self._progress.set(phase="verify", phase_label="正在校验 wiki、来源台账与 sources 完整性…")
            self._progress.event(f"第 {attempt} 次尝试模型已返回，开始校验 lint、来源台账与 sources", "info")

            # 来源硬校验：模型只允许写入 wiki/ 与台账，sources/ 必须逐字节保持任务前状态。
            source_changes = snapshot.source_changes() if snapshot is not None else None
            source_bad = bool(
                source_changes
                and any(source_changes[key] for key in ("changed", "removed", "added", "errors"))
            )
            if source_bad:
                details: list[str] = []
                for key, label in (("changed", "被修改"), ("removed", "被删除"), ("added", "被新增")):
                    items = source_changes.get(key) or []
                    if items:
                        details.append(f"{label}：\n" + "\n".join(f"- {item}" for item in items))
                for item in source_changes.get("errors") or []:
                    details.append(f"- {item}")
                self._progress.set(phase="verify", phase_label="发现 sources 被改动，正在恢复…")
                rollback_note = self._rollback_after_failure(snapshot, "模型改动了只读 sources")
                report = (
                    "模型违反了 sources 只读保护，已自动回滚。\n\n"
                    "--- 来源完整性违规 ---\n"
                    + "\n".join(details)
                    + "\n\n--- 自动回滚 ---\n"
                    + rollback_note
                    + retry_block()
                )
                log_path = write_job_log(
                    job_id or "source-violation",
                    "\n".join(preflight)
                    + "\n=== sources 完整性违规 ===\n"
                    + "\n".join(details)
                    + "\n\n"
                    + rollback_note
                    + "\n"
                    + "\n".join(attempt_records),
                )
                if log_path:
                    report += f"\n日志：{log_path}"
                return False, "模型改动了只读 sources，已自动回滚。", report

            post_lint, post_lint_text = lint_snapshot()
            batch_failure_note = ""
            scope_label = "所有新增/变更来源"
            source_summary = "所有来源已处理并标记。"
            if batch_sources:
                before_state: dict = {}
                if snapshot is not None:
                    state_backup = snapshot.root / "files" / ".llmwiki" / "state.json"
                    try:
                        before_state = json.loads(state_backup.read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        before_state = {}
                after_state = llmwiki.load_state()
                (
                    _state2,
                    _current2,
                    post_new_list,
                    post_modified_list,
                    _missing2,
                    _unchanged2,
                ) = llmwiki.compute_changes(False)
                batch_check = lexi_batches.compare_batch(
                    before_state,
                    after_state,
                    set(post_new_list) | set(post_modified_list),
                    batch_sources,
                )
                verified_ok = post_lint == 0 and batch_check.ok
                post_new = len(batch_check.unprocessed)
                post_modified = 0
                batch_failure_note = batch_check.summary()
                scope_label = "本批清单中的来源"
                source_summary = "本批来源已处理并标记。"
            else:
                post_new, post_modified = pending_source_counts()
                verified_ok = post_lint == 0 and post_new == 0 and post_modified == 0
            trimmed = post_lint_text.strip()
            if len(trimmed) > 2500:
                trimmed = trimmed[:2500] + "\n…"

            if verified_ok:
                map_path = self._write_map_for_snapshot(snapshot, job_id) if write_map else ""
                self._last_map_path = map_path
                report_parts: list[str] = []
                if compat_notes:
                    report_parts.extend([*compat_notes, ""])
                report_parts.append(stdout.strip() or "（没有返回文字汇报）")
                report_parts.append("\n--- 按钮校验 ---")
                report_parts.append("lint：通过。")
                report_parts.append(source_summary)
                report = "\n".join(report_parts) + retry_block()
                if map_path:
                    report += f"\n\n本次知识地图：{map_path}"
                if batch_sources:
                    report += (
                        f"\n\n批次 {batch_index}/{batch_total} 已完成；"
                        f"本批 {len(batch_sources)} 个来源已保存进度。"
                    )
                log_text = (
                    "\n".join(preflight)
                    + "\n"
                    + "\n".join(compat_notes)
                    + f"\n=== {log_header} ===\n"
                    + (stdout or "")
                    + "\n\n=== 按钮校验 ===\n"
                    + "lint 通过\n"
                    + (batch_failure_note or f"未处理来源：新增 {post_new}，变更 {post_modified}")
                    + "\n"
                    + "\n".join(attempt_records)
                )
                log_path = write_job_log(job_id or "success", log_text)
                if log_path:
                    report += f"\n\n日志：{log_path}"
                return True, "整理完成，已通过校验。", report

            # 校验失败：先回滚；若还没有修复重试过，带上具体反馈再试一次。
            if can_retry and not repair_used and attempt < max_attempts:
                rollback_note = self._rollback_after_failure(
                    snapshot, "模型输出未通过校验，已回滚准备自动修复重试"
                )
                why = "lint 未通过" if post_lint != 0 else (
                    batch_failure_note or "仍有来源未处理并标记"
                )
                attempt_records.append(
                    f"第 {attempt} 次：模型返回但{why}，已回滚；带上具体反馈重试一次。"
                )
                prompt = lexi_retry.build_repair_prompt(
                    prompt,
                    lint_text=post_lint_text,
                    pending_new=post_new,
                    pending_modified=post_modified,
                    extra_note=batch_failure_note if batch_sources else "",
                    scope_label=scope_label,
                )
                repair_used = True
                attempt += 1
                self._progress.set(phase="model", phase_label="校验未通过，准备带上错误反馈重试…")
                self._progress.event(
                    "校验未通过，已回滚；第 2 次尝试会带上具体的 lint / 未处理来源反馈",
                    "warn",
                )
                continue

            rollback_note = self._rollback_after_failure(snapshot, "模型输出未通过校验")
            report = stdout.strip() or "（没有返回文字汇报）"
            report += "\n\n--- 按钮校验 ---\n"
            if post_lint == 0:
                report += "lint：通过。\n"
            else:
                report += "lint：仍有错误。\n" + trimmed + "\n"
            if batch_failure_note:
                report += batch_failure_note + "\n"
            elif post_new or post_modified:
                report += f"仍有未处理来源：新增 {post_new} 个，变更 {post_modified} 个。\n"
            else:
                report += source_summary + "\n"
            report += "\n--- 自动回滚 ---\n" + rollback_note + retry_block()
            if compat_notes:
                report += "\n--- DSH 兼容层 ---\n" + "\n".join(compat_notes) + "\n"
            log_path = write_job_log(
                job_id or "verify-failed",
                "\n".join(preflight)
                + f"\n=== {log_header} ===\n"
                + (stdout or "")
                + "\n\n=== 按钮校验 ===\n"
                + ("lint 通过\n" if post_lint == 0 else post_lint_text + "\n")
                + (batch_failure_note or f"未处理来源：新增 {post_new}，变更 {post_modified}")
                + "\n"
                + "\n".join(attempt_records),
            )
            if log_path:
                report += f"\n日志：{log_path}"
            if post_lint != 0:
                status = "整理返回但 lint 未通过，已自动回滚。"
            else:
                status = (
                    "本批来源校验未通过，已自动回滚。"
                    if batch_sources
                    else "整理返回但仍有来源未处理，已自动回滚。"
                )
            return False, status, report

    def _run_source_batches(
        self,
        prompt_file: Path,
        preflight: list[str],
        running_status: str,
        log_header: str,
        pending_paths: list[str],
        job_id: str,
        kind: str,
        source_notes: dict[str, str] | None = None,
        duplicate_groups: list[dict] | None = None,
    ) -> tuple[bool, str, str]:
        """按批整理来源；每批成功即落盘，后面失败只回滚当前批。"""
        batches = lexi_batches.split_batches(pending_paths)
        total = len(batches)
        completed = 0
        reports: list[str] = []
        before_graph = None

        def save_progress() -> None:
            try:
                lexi_batches.write_progress(
                    VAULT,
                    lexi_batches.make_progress(
                        job_id, kind, batches, completed_batches=completed
                    ),
                )
            except OSError:
                pass

        def progress_note(extra: str = "") -> str:
            remaining = sum(len(batch) for batch in batches[completed:])
            text = (
                f"\n\n--- 分批续跑进度 ---\n已完成 {completed}/{total} 批；"
                f"剩余 {remaining} 个来源。"
            )
            if remaining:
                text += "再次点“重试上一次”会从剩余来源继续，不会重复已完成批次。"
            return text + extra

        save_progress()
        for index, batch in enumerate(batches, start=1):
            self._progress.set(
                phase="snapshot",
                phase_label=f"第 {index}/{total} 批：正在创建任务前快照（含来源备份）…",
                batch_index=index,
                batch_total=total,
            )
            self._progress.event(
                f"开始第 {index}/{total} 批：{len(batch)} 个来源", "info"
            )
            snapshot = self._begin_snapshot(job_id)
            if snapshot is None:
                reports.append(
                    f"=== 批次 {index}/{total} ===\n无法创建任务前快照，本批未开始。"
                )
                return False, "无法创建任务前快照，已停止。", "\n\n".join(reports) + progress_note()
            if before_graph is None:
                try:
                    before_graph = lexi_graph.scan_wiki(snapshot.root / "files" / "wiki")
                except Exception:
                    before_graph = None
            try:
                ok, status, report = self._run_headless_and_verify(
                    prompt_file,
                    preflight,
                    f"第 {index}/{total} 批：{running_status}",
                    log_header,
                    snapshot=snapshot,
                    batch_sources=list(batch),
                    batch_index=index,
                    batch_total=total,
                    write_map=False,
                    source_notes=source_notes,
                    extra_prompt_notes=lexi_sources.duplicate_prompt(
                        duplicate_groups or [], list(batch)
                    ),
                )
            except Exception as exc:  # noqa: BLE001
                note = self._rollback_after_failure(snapshot, "程序异常")
                detail = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
                log_path = write_job_log(job_id or "batch-error", detail + "\n" + note)
                report = f"按钮程序出错：\n\n{exc}\n\n--- 自动回滚 ---\n{note}"
                if log_path:
                    report += f"\n日志：{log_path}"
                reports.append(f"=== 批次 {index}/{total} ===\n{report}")
                save_progress()
                return False, f"第 {index}/{total} 批程序出错，已回滚。", "\n\n".join(reports) + progress_note()
            reports.append(f"=== 批次 {index}/{total} ===\n{report}")
            if not ok:
                save_progress()
                return False, f"第 {index}/{total} 批：{status}", "\n\n".join(reports) + progress_note()
            # 这一批已验证通过：进度立即保留，后面的批次失败不会回滚它。
            snapshot.discard()
            completed = index
            save_progress()
            self._progress.event(
                f"第 {index}/{total} 批已完成并保存进度（{len(batch)} 个来源）。", "info"
            )

        lexi_batches.clear_progress(VAULT)
        if before_graph is not None:
            try:
                after_graph = lexi_graph.scan_wiki(VAULT / "wiki")
                knowledge_map = lexi_graph.build_map(
                    before_graph, after_graph, job_id=job_id
                )
                self._last_map_path = str(lexi_graph.save_map(VAULT, knowledge_map))
            except Exception as exc:  # noqa: BLE001
                self._progress.event(f"知识地图生成失败：{exc}", "warn")
        final_report = "\n\n".join(reports) + progress_note()
        if self._last_map_path:
            final_report += f"\n\n本次知识地图：{self._last_map_path}"
        return True, "整理完成，已通过校验。", final_report

    def _worker(self) -> None:
        job_id = str(self._progress.snapshot().get("job_id") or "")
        self._last_map_path = ""
        snapshot: lexi_jobs.JobSnapshot | None = None
        try:
            self._progress.set(phase="archive", phase_label="正在检查并归档新增对话…")
            self._progress.event("开始检查 DSH 新增对话", "info")
            export_result = dsh_sync.export_new(VAULT)
            _state, _current, new_paths, modified_paths, _missing, _unchanged = llmwiki.compute_changes(False)
            pending_paths = list(new_paths) + list(modified_paths)
            new_count, modified_count = len(new_paths), len(modified_paths)
            needs_sources = bool(pending_paths)

            lint_before, _lint_before_text = lint_snapshot()
            needs_lint_fix = lint_before != 0

            preflight = [
                "=== 本次按钮预检 ===",
                f"时间：{dsh_sync.local_now().isoformat(timespec='seconds')}",
                f"新归档：{export_result.turn_count} 个轮次，{export_result.message_count} 条消息，{len(export_result.files)} 个文件",
                f"待整理：新增 {new_count} 个来源，变更 {modified_count} 个来源",
                f"lint 错误状态：{'有错误' if needs_lint_fix else '通过'}",
                "",
            ]
            if export_result.files:
                preflight.append("新归档来源：")
                preflight.extend(f"- {path}" for path in export_result.files)
                preflight.append("")
            if export_result.warnings:
                preflight.append("归档警告：")
                preflight.extend(f"- {warning}" for warning in export_result.warnings)
                preflight.append("")

            if not needs_sources and not needs_lint_fix:
                text = "没有新增对话，也没有待整理来源或 lint 错误。"
                self._emit_done(True, "没有新内容。", text)
                return

            prepared = lexi_sources.PreparedSources()
            duplicate_groups: list[dict] = []
            if pending_paths:
                self._progress.set(
                    phase="extract",
                    phase_label="正在抽取 PDF / Office / 图片文字并查重…",
                )
                self._progress.event(
                    f"开始预处理 {len(pending_paths)} 个来源：抽取文本、OCR、查重", "info"
                )
                prepared = lexi_sources.prepare_sources(VAULT, pending_paths)
                duplicate_groups = lexi_sources.find_duplicates(
                    VAULT, pending_paths, prepared.texts
                )
                if prepared.extracted or prepared.chunked:
                    preflight.append("来源预处理：" + prepared.summary + "。")
                for warning in prepared.warnings[:20]:
                    preflight.append("来源抽取警告：" + warning)
                if prepared.warnings:
                    self._progress.event(
                        f"有 {len(prepared.warnings)} 条来源抽取警告，已写入任务日志", "warn"
                    )
                for group in duplicate_groups[:20]:
                    label = "重复来源（完全相同）" if group.get("kind") == "exact" else f"疑似重复（相似度 {group.get('similarity')}）"
                    preflight.append(label + "：" + " ↔ ".join(group.get("files", [])))
                if duplicate_groups:
                    self._progress.event(
                        f"发现 {len(duplicate_groups)} 组重复/近似重复来源，已写入整理提示", "warn"
                    )
                preflight.append("")

            self._progress.set(
                phase="snapshot",
                phase_label="正在创建任务前快照…",
                source_count=len(pending_paths),
                archive_turns=export_result.turn_count,
            )
            self._progress.event(
                f"预检完成：待整理 {len(pending_paths)} 个来源，"
                f"新归档 {export_result.turn_count} 个轮次",
                "info",
            )

            if needs_sources:
                batch_count = len(lexi_batches.split_batches(pending_paths))
                self._progress.set(
                    phase="snapshot",
                    phase_label=f"共 {len(pending_paths)} 个来源，分 {batch_count} 批整理；每批单独校验与保存进度…",
                )
                verified_ok, status, report = self._run_source_batches(
                    DSH_PROMPT_FILE,
                    preflight,
                    "正在分析并更新 wiki…",
                    "DSH 最终汇报",
                    pending_paths,
                    job_id,
                    "conversation",
                    source_notes=prepared.notes,
                    duplicate_groups=duplicate_groups,
                )
                if verified_ok:
                    status = "对话整理完成，已通过校验。"
                self._emit_done(verified_ok, status, report)
                return

            # 没有待处理来源、只有 lint 错误要走修复：作为单次任务，保留完整快照。
            snapshot = self._begin_snapshot(job_id)
            if snapshot is None:
                self._emit_done(
                    False,
                    "无法创建任务前快照，未启动整理。",
                    "无法创建安全快照（磁盘空间或权限不足？）。本次没有调用模型，知识库未被改动。",
                )
                return
            running_status = "当前有 lint 错误，正在让 DSH 修复…"
            verified_ok, status, report = self._run_headless_and_verify(
                DSH_PROMPT_FILE, preflight, running_status, snapshot=snapshot
            )
            if verified_ok:
                status = "对话整理完成，已通过校验。"
                snapshot.discard()
            self._emit_done(verified_ok, status, report)
        except subprocess.TimeoutExpired:
            note = self._rollback_after_failure(snapshot, "整理超时")
            self._emit_done(False, "整理超时。", f"整理超过 60 分钟未结束，已终止。\n\n--- 回滚 ---\n{note}")
        except Exception as exc:
            note = self._rollback_after_failure(snapshot, "程序异常")
            detail = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
            log_path = write_job_log(job_id or "error", detail + "\n" + note)
            report = f"按钮程序出错：\n\n{exc}\n\n"
            report += f"--- 自动回滚 ---\n{note}\n\n"
            if log_path:
                report += f"日志：{log_path}"
            self._emit_done(False, "程序出错，已尝试自动回滚。", report)

    def _worker_files(self, files: list[Path]) -> None:
        job_id = str(self._progress.snapshot().get("job_id") or "")
        self._last_map_path = ""
        snapshot: lexi_jobs.JobSnapshot | None = None
        try:
            self._progress.set(phase="archive", phase_label="正在复制文件到 sources…")
            self._progress.event(f"开始提交 {len(files)} 个文件", "info")
            self.messages.put(("status", "正在复制文件到 sources…"))
            copy_result = copy_files_to_sources(files)
            preflight = [
                "=== 本次文件提交预检 ===",
                f"时间：{dsh_sync.local_now().isoformat(timespec='seconds')}",
                f"选择文件：{len(files)} 个",
                f"已复制：{len(copy_result.copied)} 个",
                f"跳过：{len(copy_result.skipped)} 个",
                f"失败：{len(copy_result.failed)} 个",
                "",
            ]
            if copy_result.copied:
                preflight.append("已复制文件：")
                preflight.extend(f"- {source} → {target}" for source, target in copy_result.copied)
                preflight.append("")
            if copy_result.skipped:
                preflight.append("跳过文件：")
                preflight.extend(f"- {source}：{reason}" for source, reason in copy_result.skipped)
                preflight.append("")
            if copy_result.failed:
                preflight.append("复制失败：")
                preflight.extend(f"- {source}：{reason}" for source, reason in copy_result.failed)
                preflight.append("")

            report_lines = [
                "=== 本次文件提交 ===",
                f"选择 {len(files)} 个文件，已复制 {len(copy_result.copied)} 个，"
                f"跳过 {len(copy_result.skipped)} 个，失败 {len(copy_result.failed)} 个。",
            ]
            for source, target in copy_result.copied:
                if source.name == target.name:
                    report_lines.append(f"- 已复制：{target.name}")
                else:
                    report_lines.append(f"- 已重命名复制：{source.name} → {target.name}")
            for source, reason in copy_result.skipped:
                report_lines.append(f"- 跳过：{source.name}（{reason}）")
            for source, reason in copy_result.failed:
                report_lines.append(f"- 失败：{source.name}（{reason}）")
            copy_report = "\n".join(report_lines)

            if copy_result.failed:
                copy_report += (
                    "\n\n复制失败，本次没有启动自动整理。"
                    "修复后再次提交即可；已成功复制的文件会保留在 sources 中。"
                )
                log_path = write_log("\n".join(preflight))
                if log_path:
                    copy_report += f"\n\n日志：{log_path}"
                self._emit_done(
                    False,
                    "有文件复制失败，请查看详情。",
                    copy_report,
                    clear_drop=False,
                )
                return

            if not copy_result.copied and not copy_result.skipped:
                self._emit_done(False, "没有可提交的文件。", copy_report, clear_drop=False)
                return

            lint_before, _lint_before_text = lint_snapshot()
            _state, _current, new_paths, modified_paths, _missing, _unchanged = llmwiki.compute_changes(False)
            pending_paths = list(new_paths) + list(modified_paths)
            new_count, modified_count = len(new_paths), len(modified_paths)
            needs_sources = bool(pending_paths)
            needs_lint_fix = lint_before != 0

            if not needs_sources and not needs_lint_fix:
                text = copy_report + "\n\n没有新增来源，也没有待处理来源或 lint 错误。"
                self._emit_done(True, "文件已在 sources 中。", text, clear_drop=True)
                return

            prepared = lexi_sources.PreparedSources()
            duplicate_groups: list[dict] = []
            if pending_paths:
                self._progress.set(
                    phase="extract",
                    phase_label="正在抽取 PDF / Office / 图片文字并查重…",
                )
                self._progress.event(
                    f"开始预处理 {len(pending_paths)} 个来源：抽取文本、OCR、查重", "info"
                )
                prepared = lexi_sources.prepare_sources(VAULT, pending_paths)
                duplicate_groups = lexi_sources.find_duplicates(
                    VAULT, pending_paths, prepared.texts
                )
                if prepared.extracted or prepared.chunked:
                    preflight.append("来源预处理：" + prepared.summary + "。")
                for warning in prepared.warnings[:20]:
                    preflight.append("来源抽取警告：" + warning)
                if prepared.warnings:
                    self._progress.event(
                        f"有 {len(prepared.warnings)} 条来源抽取警告，已写入任务日志", "warn"
                    )
                for group in duplicate_groups[:20]:
                    label = "重复来源（完全相同）" if group.get("kind") == "exact" else f"疑似重复（相似度 {group.get('similarity')}）"
                    preflight.append(label + "：" + " ↔ ".join(group.get("files", [])))
                if duplicate_groups:
                    self._progress.event(
                        f"发现 {len(duplicate_groups)} 组重复/近似重复来源，已写入整理提示", "warn"
                    )
                preflight.append("")

            self._progress.set(
                phase="snapshot",
                phase_label="正在创建任务前快照…",
                source_count=len(pending_paths),
            )
            self._progress.event(
                f"已复制 {len(copy_result.copied)} 个来源，待整理 {len(pending_paths)} 个来源",
                "info",
            )

            if needs_sources:
                batch_count = len(lexi_batches.split_batches(pending_paths))
                self._progress.set(
                    phase="snapshot",
                    phase_label=f"共 {len(pending_paths)} 个来源，分 {batch_count} 批整理；每批单独校验与保存进度…",
                )
                verified_ok, status, report = self._run_source_batches(
                    FILE_PROMPT_FILE,
                    preflight,
                    "正在整理新来源…",
                    "文件整理最终汇报",
                    pending_paths,
                    job_id,
                    "files",
                    source_notes=prepared.notes,
                    duplicate_groups=duplicate_groups,
                )
                if verified_ok:
                    status = "文件整理完成，已通过校验。"
                self._emit_done(
                    verified_ok,
                    status,
                    copy_report + "\n\n" + report,
                    clear_drop=verified_ok,
                )
                return

            # 只有 lint 错误要修复：单次任务，完整快照。
            snapshot = self._begin_snapshot(job_id)
            if snapshot is None:
                self._emit_done(
                    False,
                    "无法创建任务前快照，未启动整理。",
                    copy_report
                    + "\n\n无法创建安全快照（磁盘空间或权限不足？）。本次没有调用模型，知识库未被改动。",
                    clear_drop=False,
                )
                return
            running_status = "当前有 lint 错误，正在修复…"
            verified_ok, status, report = self._run_headless_and_verify(
                FILE_PROMPT_FILE,
                preflight,
                running_status,
                log_header="文件整理最终汇报",
                snapshot=snapshot,
            )
            if verified_ok:
                status = "文件整理完成，已通过校验。"
                snapshot.discard()
            self._emit_done(
                verified_ok,
                status,
                copy_report + "\n\n" + report,
                clear_drop=verified_ok,
            )
        except subprocess.TimeoutExpired:
            note = self._rollback_after_failure(snapshot, "整理超时")
            self._emit_done(False, "整理超时。", f"整理超过 60 分钟未结束，已终止。\n\n--- 回滚 ---\n{note}")
        except Exception as exc:
            note = self._rollback_after_failure(snapshot, "程序异常")
            detail = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
            log_path = write_job_log(job_id or "error", detail + "\n" + note)
            report = f"按钮程序出错：\n\n{exc}\n\n"
            report += f"--- 自动回滚 ---\n{note}\n\n"
            if log_path:
                report += f"日志：{log_path}"
            self._emit_done(False, "程序出错，已尝试自动回滚。", report)

    def _poll_messages(self) -> None:
        try:
            while True:
                kind, payload = self.messages.get_nowait()
                if kind == "status":
                    self.status_label.configure(text=str(payload), text_color=MUTED)
                elif kind == "done":
                    data = payload if isinstance(payload, dict) else {}
                    success = bool(data.get("success"))
                    status = str(data.get("status") or "")
                    report = str(data.get("report") or "")
                    clear_drop = bool(data.get("clear_drop"))
                    job_kind = str(data.get("job_kind") or self._job_kind or "conversation")
                    self._last_job_kind = job_kind
                    self._details_job_id = str(self._progress.snapshot().get("job_id") or "")
                    self._set_busy(False)
                    self.status_label.configure(
                        text="就绪。" if success else status,
                        text_color=MUTED if success else ERROR,
                    )
                    self._record_last_run(success, status, report)
                    if clear_drop:
                        self._clear_drop()
                    elif success:
                        self._refresh_buttons()
                    if success:
                        self._refresh_progress_panel()
                    self._update_info()
                elif kind == "update_checked":
                    info = payload if isinstance(payload, lexi_update.UpdateInfo) else None
                    self._set_busy(False)
                    if info is None:
                        self._update_available = None
                        self.update_button.configure(text="检查更新")
                        self.status_label.configure(
                            text=f"已是最新版本 v{lexi_update.APP_VERSION}。",
                            text_color=MUTED,
                        )
                    else:
                        self._update_available = info
                        self.update_button.configure(text=f"更新到 v{info.version}")
                        self.status_label.configure(
                            text=f"发现新版本 v{info.version}，点击右下角按钮更新。",
                            text_color=MUTED,
                        )
                elif kind == "update_error":
                    self._set_busy(False)
                    message = str(payload)
                    if self._update_available is None:
                        self.update_button.configure(text="检查更新")
                    else:
                        self.update_button.configure(
                            text=f"重试更新到 v{self._update_available.version}"
                        )
                    self.status_label.configure(text="更新失败，请查看错误提示。", text_color=ERROR)
                    from tkinter import messagebox

                    messagebox.showerror("Lexi 更新", message, parent=self.root)
                elif kind == "update_done":
                    data = payload if isinstance(payload, dict) else {}
                    version = str(data.get("version") or "新版本")
                    self._update_available = None
                    self._update_applied = True
                    self._set_busy(False)
                    self.update_button.configure(text="已更新，请重启")
                    self.update_version_label.configure(
                        text=f"v{data.get('version') or lexi_update.APP_VERSION}"
                    )
                    self.status_label.configure(
                        text=f"已更新到 v{version}，请完全关闭并重新打开 Lexi。",
                        text_color=TEXT,
                    )
        except queue.Empty:
            pass
        if self.root.winfo_exists():
            self.root.after(100, self._poll_messages)

    # ---- 详情窗口 -------------------------------------------------------

    def _show_details(self, mode: str = "report") -> None:
        if mode == "job" and not self._progress.snapshot().get("started_at"):
            mode = "report"
        if mode == "history" and not lexi_jobs.read_history(VAULT):
            mode = "report"
        if not self.last_report and mode == "report":
            return
        self._details_mode = mode
        if self.details_window is not None and self.details_window.winfo_exists():
            self._refresh_details()
            self.details_window.lift()
            self.details_window.focus_force()
            return

        win = ctk.CTkToplevel(self.root)
        self.details_window = win
        win.title("Lexi · 整理详情")
        win.configure(fg_color=BG)
        center_window(win, 760, 560)
        win.minsize(600, 400)
        win.transient(self.root)
        icon = current_icon_path()
        if icon.is_file():
            try:
                win.iconbitmap(default=str(icon))
            except Exception:
                pass

        outer = ctk.CTkFrame(win, fg_color=BG, corner_radius=0)
        outer.pack(fill="both", expand=True, padx=24, pady=20)

        head = ctk.CTkFrame(outer, fg_color=BG, corner_radius=0)
        head.pack(fill="x")
        ctk.CTkLabel(
            head,
            text="整理详情",
            font=ctk.CTkFont(family=FONT_UI, size=16, weight="bold"),
            text_color=TEXT,
            anchor="w",
        ).pack(side="left")
        ctk.CTkLabel(
            head,
            text=self.last_time_label.cget("text"),
            font=ctk.CTkFont(family=FONT_UI, size=11),
            text_color=MUTED,
            anchor="e",
        ).pack(side="right")

        self.details_text = ctk.CTkTextbox(
            outer,
            fg_color=SURFACE,
            text_color=TEXT,
            border_width=1,
            border_color=BORDER,
            corner_radius=18,
            font=ctk.CTkFont(family=FONT_UI, size=12),
            scrollbar_button_color=BORDER,
            scrollbar_button_hover_color=SURFACE_HOVER,
            wrap="word",
        )
        self.details_text.pack(fill="both", expand=True, pady=(16, 12))

        bottom = ctk.CTkFrame(outer, fg_color=BG, corner_radius=0)
        bottom.pack(fill="x")
        for label, target_mode in (
            ("汇报", "report"),
            ("任务日志", "job"),
            ("历史", "history"),
        ):
            ctk.CTkButton(
                bottom,
                text=label,
                font=ctk.CTkFont(family=FONT_UI, size=11),
                fg_color="transparent",
                hover_color=SURFACE_HOVER,
                text_color=TEXT,
                corner_radius=16,
                height=34,
                width=68,
                border_width=0,
                command=lambda value=target_mode: self._show_details(value),
            ).pack(side="left", padx=(0, 4))
        ctk.CTkButton(
            bottom,
            text="复制",
            font=ctk.CTkFont(family=FONT_UI, size=11),
            fg_color=SURFACE,
            hover_color=SURFACE_HOVER,
            text_color=TEXT,
            corner_radius=16,
            height=34,
            width=76,
            border_width=0,
            command=self._copy_details,
        ).pack(side="left")
        ctk.CTkButton(
            bottom,
            text="关闭",
            font=ctk.CTkFont(family=FONT_UI, size=11, weight="bold"),
            fg_color=WHITE,
            hover_color=WHITE_HOVER,
            text_color="#111113",
            corner_radius=16,
            height=34,
            width=86,
            border_width=0,
            command=self._close_details,
        ).pack(side="right")

        win.protocol("WM_DELETE_WINDOW", self._close_details)
        self._refresh_details()
        try:
            win.update_idletasks()
            enable_window_rounding(win)
        except Exception:
            pass
        win.focus_set()

    def _refresh_details(self) -> None:
        if self.details_window is None or self.details_text is None:
            return
        try:
            if not self.details_window.winfo_exists():
                return
            self.details_text.configure(state="normal")
            self.details_text.delete("1.0", "end")
            if self._details_mode == "job":
                content = self._job_log_text()
            elif self._details_mode == "history":
                content = self._history_text()
            else:
                content = self.last_report or ""
            self.details_text.insert("1.0", content)
            self.details_text.configure(state="disabled")
            self.details_text.see("1.0")
        except Exception:
            pass

    def _copy_report(self) -> None:
        self._copy_details()

    def _copy_details(self) -> None:
        text = self._job_log_text() if self._details_mode == "job" else (
            self._history_text() if self._details_mode == "history" else self.last_report
        )
        if not text:
            return
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
        except Exception:
            pass

    def _close_details(self) -> None:
        if self.details_window is not None:
            try:
                self.details_window.destroy()
            except Exception:
                pass
        self.details_window = None
        self.details_text = None

    # ---- 关闭窗口 -------------------------------------------------------

    def _on_close(self) -> None:
        if self.busy:
            from tkinter import messagebox

            if self._job_kind == "update":
                title = "正在更新"
                detail = (
                    "Lexi 正在检查或安装更新。现在关闭可能中断更新；"
                    "如果已经开始替换文件，旧 tools 仍保留在更新备份中。\n\n确定关闭吗？"
                )
            elif self._job_kind in ("conversation", "files"):
                title = "仍在整理"
                detail = (
                    "Lexi 仍在整理。关闭窗口会取消当前任务，并把 wiki 与来源台账回滚到任务开始前；"
                    "已新增到 sources 的原始文件不会删除。\n\n确定取消并关闭吗？"
                )
            else:
                title = "仍在处理"
                detail = "Lexi 仍在处理任务。现在关闭窗口会中断当前操作。\n\n确定关闭吗？"
            if not messagebox.askyesno(title, detail, parent=self.root):
                return
            if self._job_kind in ("conversation", "files"):
                self._cancel.request()
                self._progress.request_cancel()
                worker = getattr(self, "_worker_thread", None)
                if worker is not None and worker.is_alive():
                    worker.join(timeout=12)
        self._close_details()
        self.root.destroy()


def main() -> None:
    # 直接运行本文件时模块名是 __main__；给 lexi_ui 一个同一份类的入口，避免重复导入。
    sys.modules.setdefault("dsh_wiki_button", sys.modules[__name__])
    from lexi_ui import LexiWindow

    if not lexi_instance.acquire_single_instance(VAULT):
        lexi_instance.show_already_running_message(VAULT)
        return
    try:
        root = ctk.CTk()
        LexiWindow(root)
        root.mainloop()
    finally:
        lexi_instance.release_single_instance()


if __name__ == "__main__":
    main()
