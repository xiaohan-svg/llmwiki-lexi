#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Lexi 的页面式界面（v0.5）。

首页负责“现在要做什么”；运行中、结果、历史/设置是独立页面，不再把每张卡片
堆在同一个首页。模型选择是独立的页面，模型名旁的小箭头就是入口。
所有界面操作只在主线程；后台线程只通过 self.messages 队列与这里通信。
"""

from __future__ import annotations

import queue
import os
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk

import dsh_compat
import dsh_sync
import lexi_admin
import lexi_graph
import lexi_jobs
import lexi_models
import lexi_update
from dsh_wiki_button import (
    BG,
    BORDER,
    DISABLED_TEXT,
    DROP_BORDER,
    DROP_BORDER_ACTIVE,
    DROP_FILL,
    ERROR,
    FONT_EN,
    FONT_UI,
    MUTED,
    SURFACE,
    SURFACE_HOVER,
    TEXT,
    TRACK,
    WHITE,
    WHITE_HOVER,
    DND_AVAILABLE,
    DND_COPY,
    DND_FILES,
    DND_REFUSE,
    LexiApp,
    dashed_rounded_border_image,
    format_stamp,
    lint_snapshot,
    pending_source_counts,
    read_last_run,
    write_last_run,
    current_icon_path,
    enable_window_rounding,
    center_window,
    baseline_text,
    write_job_log,
    VAULT,
    LOG_DIR,
)

UI_WIDTH = 540
UI_HEIGHT = 660
CONTENT_WIDTH = UI_WIDTH - 52
CHIP_ARROW = "⌄"


class LexiWindow(LexiApp):
    """基于 LexiApp 的界面层：状态机、模型选择页、结果页与知识地图预览。"""

    def __init__(self, root: ctk.CTk) -> None:
        self._page = "home"
        self._mode = "conversation"
        self._model_return_page = "home"
        self._model_refreshing = False
        self._model_error = ""
        self._assessment = None
        self._current_recommendation = None
        self._live_status_text = ""
        self._tooltip_window: tk.Toplevel | None = None
        self._tooltip_after: str | None = None
        self._text_dialog: ctk.CTkToplevel | None = None
        self._map_window: ctk.CTkToplevel | None = None
        self._map_canvas: tk.Canvas | None = None
        self._map_side_text: ctk.CTkTextbox | None = None
        self._current_map_data: dict | None = None
        self._model_rows: list[tuple[dict, ctk.CTkFrame]] = []
        self._admin_dialog: ctk.CTkToplevel | None = None
        self._admin_prompted = False
        self._is_admin = lexi_admin.is_admin()
        self._elevation_attempt = "--lexi-elevation-attempt" in sys.argv[1:]
        super().__init__(root)

    # ------------------------------------------------------------------
    # 基础布局
    # ------------------------------------------------------------------

    @staticmethod
    def _label(parent, text: str, *, size: int = 12, weight: str = "normal",
               color: str = TEXT, anchor: str = "w", wrap: int = 0, **kwargs):
        return ctk.CTkLabel(
            parent,
            text=text,
            font=ctk.CTkFont(family=FONT_UI, size=size, weight=weight),
            text_color=color,
            anchor=anchor,
            justify="left",
            wraplength=wrap if wrap else 0,
            **kwargs,
        )

    @staticmethod
    def _text_button(parent, text: str, command, *, width: int = 0, height: int = 28,
                     color: str = MUTED, hover: str = SURFACE_HOVER):
        return ctk.CTkButton(
            parent,
            text=text,
            font=ctk.CTkFont(family=FONT_UI, size=11),
            fg_color="transparent",
            hover_color=hover,
            text_color=color,
            text_color_disabled=DISABLED_TEXT,
            corner_radius=14,
            height=height,
            width=width or max(44, len(text) * 13 + 20),
            border_width=0,
            command=command,
        )

    def _build_ui(self) -> None:
        if getattr(self, "model_catalog", None) is None:
            self.model_catalog = lexi_models.load_catalog(VAULT)
        if getattr(self, "model_selection", None) is None:
            self.model_selection = lexi_models.load_model_selection(VAULT)

        self.shell = ctk.CTkFrame(self.root, fg_color=BG, corner_radius=0)
        self.shell.pack(fill="both", expand=True)
        self.pages: dict[str, ctk.CTkFrame] = {}
        for name in ("home", "running", "result", "models", "history", "settings"):
            page = ctk.CTkFrame(self.shell, fg_color=BG, corner_radius=0)
            self.pages[name] = page

        self._build_home()
        self._build_running()
        self._build_result()
        self._build_models()
        self._build_history()
        self._build_settings()
        self._show_page("home")
        self.root.after(450, self._refresh_models_async)

    def _finish_setup(self) -> None:
        try:
            center_window(self.root, UI_WIDTH, UI_HEIGHT)
            self.root.deiconify()
            self.root.update_idletasks()
            enable_window_rounding(self.root)
            self._focus()
            self.root.after(350, self._maybe_prompt_admin)
        except Exception:
            pass

    def _page_outer(self, page: ctk.CTkFrame, pad_top: int = 20) -> ctk.CTkFrame:
        outer = ctk.CTkFrame(page, fg_color=BG, corner_radius=0)
        outer.pack(fill="both", expand=True, padx=26, pady=(pad_top, 18))
        return outer

    def _sub_header(self, outer: ctk.CTkFrame, title: str,
                    back_command=None) -> ctk.CTkFrame:
        row = ctk.CTkFrame(outer, fg_color=BG, corner_radius=0)
        row.pack(fill="x")
        self._text_button(
            row,
            "‹  返回",
            back_command or (lambda: self._show_page("home")),
            width=64,
            height=28,
            color=MUTED,
        ).pack(side="left")
        ctk.CTkLabel(
            row,
            text=title,
            font=ctk.CTkFont(family=FONT_UI, size=15, weight="bold"),
            text_color=TEXT,
            anchor="w",
        ).pack(side="right")
        return row

    # ------------------------------------------------------------------
    # 首页
    # ------------------------------------------------------------------

    def _build_home(self) -> None:
        outer = self._page_outer(self.pages["home"], pad_top=18)
        ctk.CTkLabel(
            outer,
            text="Lexi",
            font=ctk.CTkFont(family=FONT_EN, size=34, weight="bold"),
            text_color=TEXT,
            anchor="w",
            height=46,
        ).pack(fill="x")
        self._label(
            outer,
            "把对话与文件编译进 Obsidian 知识库",
            size=13,
            wrap=460,
        ).pack(fill="x", pady=(8, 0))
        self.home_summary_label = self._label(outer, "", size=12, color=MUTED, wrap=460)
        self.home_summary_label.pack(fill="x", pady=(12, 0))

        tabs = ctk.CTkFrame(outer, fg_color=BG, corner_radius=0)
        tabs.pack(fill="x", pady=(18, 0))
        self.mode_tabs = {}
        for mode, text in (("conversation", "对话整理"), ("files", "提交文件")):
            button = ctk.CTkButton(
                tabs,
                text=text,
                font=ctk.CTkFont(family=FONT_UI, size=12, weight="bold"),
                width=104,
                height=32,
                corner_radius=16,
                border_width=0,
                command=lambda value=mode: self._set_mode(value),
            )
            button.pack(side="left", padx=(0, 8))
            self.mode_tabs[mode] = button

        self.mode_panel = ctk.CTkFrame(outer, fg_color=BG, corner_radius=0)
        self.mode_panel.pack(fill="x", pady=(10, 0))

        # 对话整理面板
        self.conversation_panel = ctk.CTkFrame(self.mode_panel, fg_color=BG, corner_radius=0)
        self.conversation_panel.pack(fill="x")
        self.button = ctk.CTkButton(
            self.conversation_panel,
            text="开始整理新增对话",
            font=ctk.CTkFont(family=FONT_UI, size=15, weight="bold"),
            fg_color=WHITE,
            hover_color=WHITE_HOVER,
            text_color="#111113",
            text_color_disabled=DISABLED_TEXT,
            corner_radius=28,
            height=56,
            border_width=0,
            command=self._start,
        )
        self.button.pack(fill="x")

        # 文件提交面板
        self.files_panel = ctk.CTkFrame(self.mode_panel, fg_color=BG, corner_radius=0)
        drop_width = CONTENT_WIDTH
        drop_height = 132
        normal_image = dashed_rounded_border_image(drop_width, drop_height, DROP_BORDER, fill=DROP_FILL)
        active_image = dashed_rounded_border_image(drop_width, drop_height, DROP_BORDER_ACTIVE, fill=DROP_FILL)
        self.drop_border_normal = ctk.CTkImage(light_image=normal_image, dark_image=normal_image, size=(drop_width, drop_height))
        self.drop_border_active = ctk.CTkImage(light_image=active_image, dark_image=active_image, size=(drop_width, drop_height))
        self.drop_zone = ctk.CTkFrame(self.files_panel, fg_color=BG, height=drop_height, corner_radius=0)
        self.drop_zone.pack(fill="x")
        self.drop_zone.pack_propagate(False)
        self.drop_border_label = ctk.CTkLabel(self.drop_zone, image=self.drop_border_normal, text="", fg_color=BG)
        self.drop_border_label.pack(fill="both", expand=True)
        self.drop_title = ctk.CTkLabel(
            self.drop_zone,
            text="拖入文件到 sources",
            font=ctk.CTkFont(family=FONT_UI, size=14, weight="bold"),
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
            font=ctk.CTkFont(family=FONT_UI, size=11),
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
            self.files_panel,
            text="提交并编译",
            font=ctk.CTkFont(family=FONT_UI, size=15, weight="bold"),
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
        self.file_button.pack(fill="x", pady=(10, 0))
        self._bind_drop_zone()

        # 模型选择入口：只有一个小箭头，点击整行打开模型页。
        model_section = ctk.CTkFrame(outer, fg_color=BG, corner_radius=0)
        model_section.pack(fill="x", pady=(14, 0))
        self._label(model_section, "整理模型", size=11, color=MUTED).pack(anchor="w")
        model_line = ctk.CTkFrame(model_section, fg_color=BG, corner_radius=0)
        model_line.pack(fill="x", pady=(2, 0))
        self.model_button = ctk.CTkButton(
            model_line,
            text="选择整理模型  " + CHIP_ARROW,
            font=ctk.CTkFont(family=FONT_UI, size=14, weight="bold"),
            fg_color="transparent",
            hover_color=SURFACE_HOVER,
            text_color=TEXT,
            text_color_disabled=DISABLED_TEXT,
            corner_radius=10,
            height=32,
            width=330,
            border_width=0,
            anchor="w",
            command=self._open_models_from_home,
        )
        self.model_button.pack(side="left")
        self.home_model_status = self._label(model_line, "", size=10, color=MUTED, wrap=180)
        self.home_model_status.pack(side="left", padx=(4, 0))

        # 最近一次结果——一句话摘要，点击进入结果页
        self.home_recent_card = ctk.CTkFrame(
            outer, fg_color=SURFACE, corner_radius=16, border_width=1, border_color=BORDER
        )
        self.home_recent_card.pack(fill="x", pady=(16, 0))
        recent_inner = ctk.CTkFrame(self.home_recent_card, fg_color=SURFACE, corner_radius=0)
        recent_inner.pack(fill="x", padx=16, pady=12)
        recent_head = ctk.CTkFrame(recent_inner, fg_color=SURFACE, corner_radius=0)
        recent_head.pack(fill="x")
        self.home_recent_title = self._label(recent_head, "尚无整理记录", size=12, weight="bold")
        self.home_recent_title.pack(side="left")
        self.home_recent_time = self._label(recent_head, "", size=10, color=MUTED)
        self.home_recent_time.pack(side="right")
        self.home_recent_summary = self._label(
            recent_inner, "点击上方按钮，开始第一次整理。", size=11, color=MUTED, wrap=420
        )
        self.home_recent_summary.pack(fill="x", pady=(6, 0))
        for widget in (self.home_recent_card, recent_inner, recent_head, self.home_recent_title, self.home_recent_time, self.home_recent_summary):
            try:
                widget.bind("<Button-1>", lambda _event: self._open_last_result())
                widget.configure(cursor="hand2")
            except Exception:
                pass

        self.home_hint = self._label(outer, "", size=11, color=MUTED, wrap=470, height=22)
        self.home_hint.pack(fill="x", pady=(10, 0))
        self.status_label = self.home_hint

        footer = ctk.CTkFrame(outer, fg_color=BG, corner_radius=0)
        footer.pack(side="bottom", fill="x")
        self._label(footer, f"v{lexi_update.APP_VERSION}", size=10, color=MUTED).pack(side="left")
        self._text_button(footer, "设置", lambda: self._show_page("settings"), width=52, height=28).pack(side="right")
        self._text_button(footer, "历史", lambda: self._show_page("history"), width=52, height=28).pack(side="right", padx=(0, 4))

    def _set_mode(self, mode: str) -> None:
        if self.busy or mode not in ("conversation", "files"):
            return
        self._mode = mode
        if mode == "conversation":
            self.files_panel.pack_forget()
            self.conversation_panel.pack(fill="x")
        else:
            self.conversation_panel.pack_forget()
            self.files_panel.pack(fill="x")
        self._refresh_buttons()

    def _update_mode_tabs(self) -> None:
        for mode, button in getattr(self, "mode_tabs", {}).items():
            selected = mode == self._mode
            button.configure(
                fg_color=SURFACE if selected else "transparent",
                hover_color=SURFACE_HOVER,
                text_color=TEXT if selected else MUTED,
                state="disabled" if self.busy else "normal",
            )
            if self.busy:
                button.configure(text_color=DISABLED_TEXT)

    def _open_models_from_home(self) -> None:
        if self.busy:
            return
        self._model_return_page = "home"
        self._open_models_page()

    def _open_models_page(self) -> None:
        if self.busy:
            return
        self._update_info()
        self._show_page("models")

    def _open_last_result(self) -> None:
        if self.last_success is None:
            return
        self._update_result_page()
        self._show_page("result")

    # ------------------------------------------------------------------
    # 页面切换
    # ------------------------------------------------------------------

    def _show_page(self, name: str) -> None:
        if name not in self.pages:
            name = "home"
        self._hide_tooltip()
        for key, page in self.pages.items():
            if key == name:
                page.pack(fill="both", expand=True)
            else:
                page.pack_forget()
        self._page = name
        if name == "running":
            try:
                self.running_progress_bar.start()
            except Exception:
                pass
            self._refresh_progress_panel()
        else:
            try:
                self.running_progress_bar.stop()
            except Exception:
                pass
        if name == "models":
            self._render_models()
        elif name == "history":
            self._render_history()
        elif name == "settings":
            self._refresh_update_ui()
        elif name == "home":
            self._refresh_buttons()

    # ------------------------------------------------------------------
    # 运行中页面
    # ------------------------------------------------------------------

    def _build_running(self) -> None:
        outer = self._page_outer(self.pages["running"], pad_top=22)
        row = ctk.CTkFrame(outer, fg_color=BG, corner_radius=0)
        row.pack(fill="x")
        self._label(row, "正在整理", size=26, weight="bold").pack(side="left")
        self.running_kind_label = self._label(row, "对话整理", size=11, color=MUTED)
        self.running_kind_label.pack(side="right")

        self.running_timer = ctk.CTkLabel(
            outer,
            text="00:00",
            font=ctk.CTkFont(family=FONT_EN, size=42, weight="bold"),
            text_color=TEXT,
            anchor="w",
        )
        self.running_timer.pack(fill="x", pady=(28, 0))
        self.running_phase_label = self._label(outer, "正在准备…", size=15, color=TEXT, wrap=470, height=46)
        self.running_phase_label.pack(fill="x", pady=(6, 0))
        self.running_detail_label = self._label(outer, "", size=11, color=MUTED, wrap=470, height=44)
        self.running_detail_label.pack(fill="x", pady=(2, 0))

        self.running_progress_holder = ctk.CTkFrame(outer, fg_color=BG, height=4, corner_radius=0)
        self.running_progress_holder.pack(fill="x", pady=(14, 0))
        self.running_progress_bar = ctk.CTkProgressBar(
            self.running_progress_holder,
            height=4,
            corner_radius=2,
            fg_color=TRACK,
            progress_color=WHITE,
            mode="indeterminate",
        )
        self.running_progress_bar.pack(fill="x")

        info = ctk.CTkFrame(outer, fg_color=SURFACE, corner_radius=18, border_width=1, border_color=BORDER)
        info.pack(fill="x", pady=(18, 0))
        info_inner = ctk.CTkFrame(info, fg_color=SURFACE, corner_radius=0)
        info_inner.pack(fill="x", padx=16, pady=12)
        self.running_model_label = self._label(info_inner, "模型：—", size=12, color=TEXT, wrap=430)
        self.running_model_label.pack(fill="x")
        self.running_attempt_label = self._label(info_inner, "尝试：第 1 次", size=11, color=MUTED)
        self.running_attempt_label.pack(fill="x", pady=(4, 0))
        self.running_meta_label = self._label(info_inner, "0 轮 · 0 次工具 · 暂无用量", size=11, color=MUTED)
        self.running_meta_label.pack(fill="x", pady=(4, 0))

        actions = ctk.CTkFrame(outer, fg_color=BG, corner_radius=0)
        actions.pack(fill="x", pady=(18, 0))
        self.cancel_button = ctk.CTkButton(
            actions,
            text="取消整理",
            font=ctk.CTkFont(family=FONT_UI, size=13, weight="bold"),
            fg_color=SURFACE,
            hover_color=SURFACE_HOVER,
            text_color=TEXT,
            text_color_disabled=DISABLED_TEXT,
            corner_radius=24,
            height=48,
            width=190,
            border_width=1,
            border_color=BORDER,
            command=self._request_cancel,
        )
        self.cancel_button.pack(side="left")
        self._text_button(
            actions, "查看过程日志", self._open_live_log, width=110, height=48
        ).pack(side="right")

    def _refresh_running_page(self) -> None:
        snap = self._progress.snapshot()
        if not hasattr(self, "running_timer"):
            return
        kind = "对话整理" if snap.get("kind") == "conversation" else "文件整理"
        self.running_kind_label.configure(text=kind)
        self.running_timer.configure(text=lexi_jobs.format_elapsed(float(snap.get("elapsed") or 0)))
        phase = str(snap.get("phase_label") or ("正在准备…" if snap.get("status") == "running" else ""))
        self.running_phase_label.configure(text=phase or "正在整理…")
        events = snap.get("events") or []
        detail = str(events[-1].get("text") or "") if events else self._live_status_text
        if self._live_status_text and self._live_status_text not in detail and not events:
            detail = self._live_status_text
        self.running_detail_label.configure(text=detail or "")
        self.running_model_label.configure(
            text="模型：" + (str(snap.get("model_label")) or str(snap.get("model")) or "尚未确定")
        )
        attempt = int(snap.get("attempt") or 1)
        max_attempts = int(snap.get("max_attempts") or 3)
        attempt_text = f"尝试：第 {attempt} / 最多 {max_attempts} 次"
        batch_total = int(snap.get("batch_total") or 0)
        if batch_total > 1:
            batch_index = int(snap.get("batch_index") or 1)
            attempt_text += f" · 批次 {batch_index} / {batch_total}"
        self.running_attempt_label.configure(text=attempt_text)
        bits: list[str] = []
        if snap.get("steps"):
            bits.append(f"{int(snap['steps'])} 轮")
        if snap.get("tools"):
            bits.append(f"{int(snap['tools'])} 次工具")
        usage = lexi_jobs.format_usage(snap.get("usage"))
        if usage:
            bits.append(usage)
        self.running_meta_label.configure(text=" · ".join(bits) or "暂无用量")
        is_running = snap.get("status") == "running"
        requested = bool(snap.get("cancel_requested"))
        self.cancel_button.configure(
            state="normal" if is_running and not requested else "disabled",
            text="正在取消并回滚…" if requested else "取消整理",
        )

    def _refresh_progress_panel(self) -> None:
        """供基类 _tick_progress 调用：只更新“运行中”页，不触碰旧 UI 控件。"""
        try:
            if self._page == "running":
                self._refresh_running_page()
        except Exception:
            pass

    def _open_live_log(self) -> None:
        snap = self._progress.snapshot()
        self._show_text_dialog("本次任务过程", self._format_progress(snap), width=760, height=560)

    # ------------------------------------------------------------------
    # 结果页
    # ------------------------------------------------------------------

    def _build_result(self) -> None:
        outer = self._page_outer(self.pages["result"], pad_top=22)
        head = ctk.CTkFrame(outer, fg_color=BG, corner_radius=0)
        head.pack(fill="x")
        self._text_button(head, "‹  首页", lambda: self._show_page("home"), width=64).pack(side="left")
        self.result_title_label = self._label(outer, "整理结果", size=26, weight="bold", height=38)
        self.result_title_label.pack(fill="x", pady=(12, 0))
        self.result_status_label = self._label(outer, "", size=13, color=MUTED, wrap=470, height=24)
        self.result_status_label.pack(fill="x", pady=(2, 0))
        self.result_meta_label = self._label(outer, "", size=10, color=MUTED, wrap=470, height=20)
        self.result_meta_label.pack(fill="x", pady=(4, 0))

        self.result_text = ctk.CTkTextbox(
            outer,
            fg_color=SURFACE,
            text_color=TEXT,
            border_width=1,
            border_color=BORDER,
            corner_radius=16,
            font=ctk.CTkFont(family=FONT_UI, size=11),
            scrollbar_button_color=BORDER,
            scrollbar_button_hover_color=SURFACE_HOVER,
            wrap="word",
            height=310,
        )
        self.result_text.pack(fill="both", expand=True, pady=(14, 12))

        actions = ctk.CTkFrame(outer, fg_color=BG, corner_radius=0)
        actions.pack(fill="x")
        self.result_retry_button = ctk.CTkButton(
            actions,
            text="重试上一次",
            font=ctk.CTkFont(family=FONT_UI, size=13, weight="bold"),
            fg_color=WHITE,
            hover_color=WHITE_HOVER,
            text_color="#111113",
            text_color_disabled=DISABLED_TEXT,
            corner_radius=20,
            height=42,
            width=132,
            border_width=0,
            command=self._retry_last,
        )
        self.result_map_button = ctk.CTkButton(
            actions,
            text="查看本次知识地图",
            font=ctk.CTkFont(family=FONT_UI, size=12),
            fg_color=SURFACE,
            hover_color=SURFACE_HOVER,
            text_color=TEXT,
            text_color_disabled=DISABLED_TEXT,
            corner_radius=20,
            height=42,
            width=154,
            border_width=1,
            border_color=BORDER,
            state="disabled",
            command=self._open_knowledge_map,
        )
        self.result_map_button.pack(side="left")
        self.result_retry_button.pack(side="left", padx=(8, 0))
        self._text_button(actions, "返回首页", lambda: self._show_page("home"), width=80, height=42).pack(side="right")
        self.result_log_button = self._text_button(actions, "任务日志", self._open_last_job_log, width=74, height=42)
        self.result_log_button.pack(side="right", padx=(0, 2))

    @staticmethod
    def _set_ro_textbox(box: ctk.CTkTextbox, text: str) -> None:
        try:
            box.configure(state="normal")
            box.delete("1.0", "end")
            box.insert("1.0", text)
            box.configure(state="disabled")
            box.see("1.0")
        except Exception:
            pass

    def _update_result_page(self) -> None:
        if self.last_success is None:
            self.result_title_label.configure(text="尚无整理记录")
            self.result_status_label.configure(text="整理完成后，这里会显示结果。", text_color=MUTED)
            self.result_meta_label.configure(text="")
            self._set_ro_textbox(self.result_text, "")
            self.result_map_button.configure(state="disabled")
            self.result_retry_button.pack_forget()
            return
        success = bool(self.last_success)
        self.result_title_label.configure(text="整理完成" if success else "整理未完成")
        self.result_status_label.configure(
            text=str(self._last_result_status or self.last_report[:200]),
            text_color=TEXT if success else ERROR,
        )
        info = getattr(self, "_last_result_info", {}) or {}
        meta_bits = []
        if info.get("kind_label"):
            meta_bits.append(str(info["kind_label"]))
        if self.last_timestamp:
            meta_bits.append(format_stamp(self.last_timestamp))
        if info.get("model_label"):
            meta_bits.append(str(info["model_label"]))
        if info.get("elapsed"):
            meta_bits.append("耗时 " + lexi_jobs.format_elapsed(float(info["elapsed"])))
        self.result_meta_label.configure(text=" · ".join(meta_bits))
        self._set_ro_textbox(self.result_text, self.last_report or "（没有详情）")
        map_path = str(info.get("map_file") or "")
        map_ok = bool(map_path) and Path(map_path).is_file()
        self.result_map_button.configure(state="normal" if map_ok else "disabled")
        if success:
            self.result_retry_button.pack_forget()
        else:
            if not self.result_retry_button.winfo_manager():
                self.result_retry_button.pack(side="left", padx=(8, 0))

    def _apply_last_run(self, data: dict[str, object] | None) -> None:
        if not data:
            self.last_report = ""
            self.last_success = None
            self.last_timestamp = ""
            self._last_map_path = ""
            self._last_result_status = ""
            self._last_result_info = {}
            if hasattr(self, "home_recent_title"):
                self.home_recent_title.configure(text="尚无整理记录")
                self.home_recent_time.configure(text="")
                self.home_recent_summary.configure(text="点击上方按钮，开始第一次整理。")
            self._update_result_page()
            return
        self.last_report = str(data.get("report") or "")
        self.last_success = bool(data.get("success"))
        self.last_timestamp = str(data.get("timestamp") or "")
        self._last_result_status = str(data.get("status") or "")
        kind = str(data.get("job_kind") or "")
        self._last_result_info = {
            "kind_label": "对话整理" if kind == "conversation" else ("文件整理" if kind == "files" else ""),
            "model_label": str(data.get("model_label") or ""),
            "elapsed": data.get("elapsed") or 0,
            "map_file": str(data.get("map_file") or ""),
            "job_id": str(data.get("job_id") or ""),
        }
        self._last_map_path = str(data.get("map_file") or "")
        if kind in ("conversation", "files"):
            self._last_job_kind = kind
        if hasattr(self, "home_recent_title"):
            kind_short = self._last_result_info["kind_label"] or "整理"
            outcome = "完成" if self.last_success else "未完成"
            self.home_recent_title.configure(
                text=f"上次 · {kind_short}{outcome}"
            )
            self.home_recent_time.configure(text=format_stamp(self.last_timestamp))
            summary = self._last_result_status or (
                "已通过校验" if self.last_success else "查看原因或重试"
            )
            if self._last_result_info["model_label"]:
                summary += " · " + self._last_result_info["model_label"]
            if len(summary) > 54:
                summary = summary[:53] + "…"
            self.home_recent_summary.configure(text=summary)
        self._update_result_page()

    # ------------------------------------------------------------------
    # 模型选择页
    # ------------------------------------------------------------------

    def _build_models(self) -> None:
        outer = self._page_outer(self.pages["models"], pad_top=18)
        self._sub_header(outer, "选择整理模型", back_command=lambda: self._show_page(self._model_return_page or "home"))
        self._label(
            outer,
            "这些是 DSH 当前提供的模型。选中后会保存，重启 Lexi 仍沿用。",
            size=11,
            color=MUTED,
            wrap=470,
        ).pack(fill="x", pady=(12, 0))
        self.assessment_label = self._label(outer, "", size=12, color=TEXT, wrap=470, height=22)
        self.assessment_label.pack(fill="x", pady=(8, 0))
        self.models_status_label = self._label(outer, "", size=10, color=MUTED, wrap=470, height=18)
        self.models_status_label.pack(fill="x", pady=(2, 0))
        self.models_list = ctk.CTkScrollableFrame(
            outer,
            fg_color=BG,
            corner_radius=0,
            scrollbar_button_color=BORDER,
            scrollbar_button_hover_color=SURFACE_HOVER,
        )
        self.models_list.pack(fill="both", expand=True, pady=(10, 8))
        footer = ctk.CTkFrame(outer, fg_color=BG, corner_radius=0)
        footer.pack(fill="x")
        self.refresh_models_button = ctk.CTkButton(
            footer,
            text="刷新模型列表",
            font=ctk.CTkFont(family=FONT_UI, size=11),
            fg_color=SURFACE,
            hover_color=SURFACE_HOVER,
            text_color=TEXT,
            text_color_disabled=DISABLED_TEXT,
            corner_radius=16,
            height=34,
            width=112,
            border_width=0,
            command=self._manual_refresh_models,
        )
        self.refresh_models_button.pack(side="left")
        self._text_button(footer, "返回", lambda: self._show_page(self._model_return_page or "home"), width=70, height=34).pack(side="right")

    def _refresh_models_async(self) -> None:
        if self._model_refreshing:
            return
        self._model_refreshing = True
        self._model_error = ""
        self._update_models_status()
        if hasattr(self, "refresh_models_button"):
            self.refresh_models_button.configure(state="disabled", text="正在读取…")
        threading.Thread(target=self._model_probe_worker, daemon=True).start()

    def _manual_refresh_models(self) -> None:
        if self.busy:
            return
        self._refresh_models_async()

    def _model_probe_worker(self) -> None:
        try:
            catalog = self.__class__.detect_models()
        except Exception as exc:  # noqa: BLE001
            self.messages.put(("models_error", str(exc)))
            return
        try:
            lexi_models.save_catalog(VAULT, catalog)
        except OSError:
            pass
        self.messages.put(("models_loaded", catalog))

    @staticmethod
    def detect_models() -> dict:
        # 单独包一层便于测试时替换，不触碰 GUI。
        import dsh_wiki_button

        return dsh_wiki_button.detect_available_models()

    def _update_models_status(self) -> None:
        if not hasattr(self, "models_status_label"):
            return
        if self._model_refreshing:
            text = "正在读取 DSH 模型目录…"
        elif self._model_error:
            if self.model_catalog:
                text = "刷新失败，正在显示上次的模型列表。"
            else:
                text = "读取模型失败：" + self._model_error[:150]
        elif self.model_catalog:
            count = len(lexi_models.catalog_options(self.model_catalog))
            text = f"共 {count} 个模型 · 来自 DSH"
        else:
            text = "还没有模型列表。"
        try:
            self.models_status_label.configure(text=text)
        except Exception:
            pass

    def _render_models(self) -> None:
        if not hasattr(self, "models_list"):
            return
        self._hide_tooltip()
        for row in self._model_rows:
            try:
                row[1].destroy()
            except Exception:
                pass
        self._model_rows.clear()
        for child in self.models_list.winfo_children():
            try:
                child.destroy()
            except Exception:
                pass
        options = lexi_models.catalog_options(self.model_catalog)
        if not options and self._model_error:
            cached = lexi_models.load_catalog(VAULT)
            if cached and lexi_models.catalog_options(cached):
                self.model_catalog = cached
                options = lexi_models.catalog_options(cached)
        assessment = self._assessment
        if assessment is not None:
            if assessment.level == "none":
                self.assessment_label.configure(text="任务评估：当前没有待整理内容")
            else:
                self.assessment_label.configure(text=f"任务评估：{assessment.summary} → {assessment.label}")
        else:
            self.assessment_label.configure(text="任务评估：正在等待来源状态")
        self._update_models_status()
        self.refresh_models_button.configure(state="disabled" if self._model_refreshing or self.busy else "normal", text="正在读取…" if self._model_refreshing else "刷新模型列表")
        if not options:
            hint = "还没有可显示的模型。请确认 DSH 已登录并能正常选择模型，然后点左下角刷新。"
            if self._model_error:
                hint = (
                    "暂时无法读取 DSH 模型目录："
                    + self._model_error
                    + "\n如果 DSH 刚启动或更新，稍等几秒后再点“刷新模型列表”。"
                )
            self._label(self.models_list, hint, size=12, color=MUTED, wrap=420).pack(fill="x", pady=24, padx=8)
            return
        recommendation = lexi_models.recommend_model(self.model_catalog, assessment) if assessment is not None else None
        self._current_recommendation = recommendation
        rec_key = recommendation.option.key if recommendation is not None else None
        rec_reason = recommendation.reason if recommendation is not None else ""
        selected_key = self.model_selection.key if self.model_selection is not None else None
        for option in options:
            selected = option.key == selected_key
            recommended = option.key == rec_key
            row = ctk.CTkFrame(
                self.models_list,
                fg_color=SURFACE,
                corner_radius=14,
                border_width=1,
                border_color=WHITE if selected else SURFACE,
            )
            row.pack(fill="x", padx=2, pady=3)
            inner = ctk.CTkFrame(row, fg_color=SURFACE, corner_radius=0)
            inner.pack(fill="x", padx=12, pady=8)
            name_line = ctk.CTkFrame(inner, fg_color=SURFACE, corner_radius=0)
            name_line.pack(fill="x")
            if selected:
                ctk.CTkLabel(
                    name_line,
                    text="✓",
                    font=ctk.CTkFont(family=FONT_UI, size=13, weight="bold"),
                    text_color=TEXT,
                    width=18,
                ).pack(side="left")
            name_label = ctk.CTkLabel(
                name_line,
                text=option.name,
                font=ctk.CTkFont(family=FONT_UI, size=13, weight="bold"),
                text_color=TEXT,
                anchor="w",
            )
            name_label.pack(side="left")
            badge_label = None
            if recommended:
                badge_label = ctk.CTkLabel(
                    name_line,
                    text="（推荐）",
                    font=ctk.CTkFont(family=FONT_UI, size=11),
                    text_color=TEXT,
                    anchor="w",
                    cursor="question_arrow",
                )
                badge_label.pack(side="left", padx=(4, 0))
                badge_label.bind("<Enter>", lambda _e, w=badge_label, text=rec_reason: self._schedule_tooltip(w, text))
                badge_label.bind("<Leave>", lambda _e: self._hide_tooltip())
            default_effort = lexi_models.default_effort_for(option)
            subtitle = option.source_label
            if default_effort:
                subtitle += " · 思考 " + default_effort.capitalize()
            sub_label = self._label(inner, subtitle, size=10, color=MUTED, wrap=430)
            sub_label.pack(fill="x", pady=(3, 0))
            for widget in (row, inner, name_line, name_label, sub_label):
                try:
                    widget.bind("<Button-1>", lambda _e, value=option: self._select_model(value))
                    widget.configure(cursor="hand2")
                except Exception:
                    pass
            self._model_rows.append(({"option": option, "recommended": recommended, "selected": selected}, row))
        if recommendation is None:
            self.assessment_label.configure(text=(self.assessment_label.cget("text") + " · 有模型后可给推荐"))

    def _select_model(self, option: lexi_models.ModelOption) -> None:
        if self.busy:
            return
        effort = None
        if self.model_selection is not None and self.model_selection.key == option.key:
            if self.model_selection.effort in option.efforts:
                effort = self.model_selection.effort
        selection = lexi_models.selection_for(option, effort)
        try:
            lexi_models.save_model_selection(VAULT, selection)
        except OSError as exc:
            messagebox.showerror("Lexi", f"无法保存模型选择：{exc}", parent=self.root)
            return
        self.model_selection = selection
        self._hide_tooltip()
        self._update_info()
        target = self._model_return_page if self._model_return_page in ("home", "settings") else "home"
        self._show_page(target)
        try:
            self.home_hint.configure(text=f"整理模型已选为 {selection.display_label}。", text_color=MUTED)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # 悬停推荐理由
    # ------------------------------------------------------------------

    def _schedule_tooltip(self, widget, text: str) -> None:
        self._cancel_pending_tooltip()
        try:
            self._tooltip_after = self.root.after(220, lambda: self._show_tooltip(widget, text))
        except Exception:
            pass

    def _cancel_pending_tooltip(self) -> None:
        if self._tooltip_after:
            try:
                self.root.after_cancel(self._tooltip_after)
            except Exception:
                pass
        self._tooltip_after = None

    def _hide_tooltip(self) -> None:
        self._cancel_pending_tooltip()
        win = getattr(self, "_tooltip_window", None)
        self._tooltip_window = None
        if win is not None:
            try:
                win.destroy()
            except Exception:
                pass

    def _show_tooltip(self, widget, text: str) -> None:
        self._tooltip_after = None
        self._hide_tooltip()
        try:
            widget.update_idletasks()
            x = widget.winfo_rootx()
            y = widget.winfo_rooty() + widget.winfo_height() + 8
        except Exception:
            return
        try:
            win = tk.Toplevel(self.root)
            win.withdraw()
            win.overrideredirect(True)
            win.attributes("-topmost", True)
            border = tk.Frame(win, bg=BORDER, padx=1, pady=1)
            border.pack()
            label = tk.Label(
                border,
                text=text,
                bg=SURFACE,
                fg=TEXT,
                font=(FONT_UI, 10),
                justify="left",
                wraplength=360,
                padx=14,
                pady=10,
            )
            label.pack()
            win.update_idletasks()
            width, height = win.winfo_reqwidth(), win.winfo_reqheight()
            screen_w, screen_h = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
            x = min(max(8, x), max(8, screen_w - width - 8))
            y = min(max(8, y), max(8, screen_h - height - 8))
            win.geometry(f"+{int(x)}+{int(y)}")
            win.deiconify()
            self._tooltip_window = win
        except Exception:
            pass

    # ------------------------------------------------------------------
    # 历史页面
    # ------------------------------------------------------------------

    def _build_history(self) -> None:
        outer = self._page_outer(self.pages["history"], pad_top=18)
        self._sub_header(outer, "整理历史", back_command=lambda: self._show_page("home"))
        self._label(
            outer, "最近 30 次整理摘要。点击一条可查看过程日志。", size=11, color=MUTED, wrap=470
        ).pack(fill="x", pady=(12, 0))
        self.history_list = ctk.CTkScrollableFrame(
            outer, fg_color=BG, corner_radius=0,
            scrollbar_button_color=BORDER, scrollbar_button_hover_color=SURFACE_HOVER
        )
        self.history_list.pack(fill="both", expand=True, pady=(10, 8))
        footer = ctk.CTkFrame(outer, fg_color=BG, corner_radius=0)
        footer.pack(fill="x")
        self._text_button(footer, "设置", lambda: self._show_page("settings"), width=54).pack(side="left")
        self._text_button(footer, "返回首页", lambda: self._show_page("home"), width=78).pack(side="right")

    def _render_history(self) -> None:
        for child in self.history_list.winfo_children():
            try:
                child.destroy()
            except Exception:
                pass
        entries = list(reversed(lexi_jobs.read_history(VAULT)))
        if not entries:
            self._label(
                self.history_list, "还没有整理历史。", size=12, color=MUTED, wrap=420
            ).pack(fill="x", pady=24, padx=8)
            return
        for record in entries[:30]:
            success = bool(record.get("success"))
            kind = "对话整理" if record.get("kind") == "conversation" else "文件整理"
            outcome = "完成" if success else "未完成"
            stamp = format_stamp(record.get("started_at") or record.get("finished_at") or "")
            model = str(record.get("model_label") or record.get("model") or "")
            elapsed = lexi_jobs.format_elapsed(float(record.get("elapsed") or 0))
            detail = str(record.get("detail") or record.get("status_text") or "")
            if len(detail) > 60:
                detail = detail[:59] + "…"
            lines = [f"{kind} · {outcome}    {stamp}"]
            meta = " · ".join(part for part in (model, f"耗时 {elapsed}" if elapsed else "") if part)
            if meta:
                lines.append(meta)
            lines.append(detail or ("已通过校验" if success else "没有结果摘要"))
            text = "\n".join(lines)
            button = ctk.CTkButton(
                self.history_list,
                text=text,
                font=ctk.CTkFont(family=FONT_UI, size=11),
                fg_color=SURFACE,
                hover_color=SURFACE_HOVER,
                text_color=TEXT if success else ERROR,
                anchor="w",
                corner_radius=14,
                height=74,
                border_width=0,
                command=lambda item=record: self._show_history_record(item),
            )
            button.pack(fill="x", padx=2, pady=3)

    def _show_history_record(self, record: dict) -> None:
        job_id = str(record.get("job_id") or "")
        log_path = None
        if job_id:
            for path in sorted(LOG_DIR.glob(f"*{job_id}*.log"), reverse=True):
                if path.is_file():
                    log_path = path
                    break
        if log_path is not None:
            try:
                text = log_path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                text = ""
            self._show_text_dialog("任务日志 · " + job_id, text, width=780, height=600)
        else:
            self._show_text_dialog("任务记录", self._format_progress(record), width=780, height=600)

    # ------------------------------------------------------------------
    # 设置页
    # ------------------------------------------------------------------

    def _build_settings(self) -> None:
        outer = self._page_outer(self.pages["settings"], pad_top=18)
        self._sub_header(outer, "设置", back_command=lambda: self._show_page("home"))
        self.settings_model_button = ctk.CTkButton(
            outer,
            text="选择整理模型  " + CHIP_ARROW,
            font=ctk.CTkFont(family=FONT_UI, size=13, weight="bold"),
            fg_color=SURFACE,
            hover_color=SURFACE_HOVER,
            text_color=TEXT,
            text_color_disabled=DISABLED_TEXT,
            corner_radius=14,
            height=42,
            width=410,
            border_width=0,
            anchor="w",
            command=self._open_models_from_settings,
        )
        self.settings_model_button.pack(fill="x", pady=(16, 0))
        self.settings_model_hint = self._label(outer, "", size=10, color=MUTED, wrap=460)
        self.settings_model_hint.pack(fill="x", pady=(5, 0))

        admin_row = ctk.CTkFrame(outer, fg_color=BG, corner_radius=0)
        admin_row.pack(fill="x", pady=(10, 0))
        self.admin_status_label = self._label(admin_row, "", size=11, color=MUTED, wrap=300)
        self.admin_status_label.pack(side="left")
        self.admin_request_button = self._text_button(
            admin_row,
            "申请管理员权限",
            self._on_admin_request_click,
            width=112,
            height=30,
            color=TEXT,
        )
        self.admin_request_button.pack(side="right")
        self._admin_auto_var = tk.BooleanVar(
            value=lexi_admin.load_admin_preference(VAULT)
        )
        self.admin_auto_check = ctk.CTkCheckBox(
            outer,
            text="以后启动自动申请管理员权限（直接弹 Windows UAC）",
            variable=self._admin_auto_var,
            command=self._on_admin_auto_toggle,
            font=ctk.CTkFont(family=FONT_UI, size=10),
            text_color=MUTED,
            fg_color=WHITE,
            hover_color=WHITE_HOVER,
            border_color=BORDER,
            checkmark_color="#111113",
            corner_radius=4,
            checkbox_width=17,
            checkbox_height=17,
            border_width=1,
        )
        self.admin_auto_check.pack(anchor="w", pady=(5, 0))
        self._refresh_admin_ui()

        block = ctk.CTkFrame(outer, fg_color=SURFACE, corner_radius=16, border_width=1, border_color=BORDER)
        block.pack(fill="x", pady=(16, 0))
        block_inner = ctk.CTkFrame(block, fg_color=SURFACE, corner_radius=0)
        block_inner.pack(fill="x", padx=16, pady=12)
        self._label(block_inner, "自更新", size=12, weight="bold").pack(anchor="w")
        self.update_version_label = self._label(block_inner, f"当前版本 v{lexi_update.APP_VERSION}", size=11, color=MUTED)
        self.update_version_label.pack(anchor="w", pady=(4, 0))
        self.update_status_label = self._label(block_inner, "", size=11, color=MUTED, wrap=410, height=20)
        self.update_status_label.pack(fill="x", pady=(4, 0))
        self.update_button = ctk.CTkButton(
            block_inner,
            text="检查更新",
            font=ctk.CTkFont(family=FONT_UI, size=12, weight="bold"),
            fg_color="transparent",
            hover_color=SURFACE_HOVER,
            text_color=TEXT,
            text_color_disabled=DISABLED_TEXT,
            corner_radius=14,
            height=34,
            width=140,
            border_width=1,
            border_color=BORDER,
            command=self._on_update_click,
        )
        self.update_button.pack(anchor="w", pady=(8, 0))

        info = ctk.CTkFrame(outer, fg_color=BG, corner_radius=0)
        info.pack(fill="x", pady=(16, 0))
        self._label(info, "对话起点", size=11, color=MUTED).pack(anchor="w")
        self.info_label = self._label(info, baseline_text(), size=10, color=MUTED, wrap=470)
        self.info_label.pack(anchor="w", pady=(3, 0))
        self._label(
            outer,
            "整理使用你在上面选择的模型，不再跟随 DSH 当前默认；每次任务记录实际模型。",
            size=10,
            color=MUTED,
            wrap=470,
        ).pack(fill="x", pady=(16, 0))
        footer = ctk.CTkFrame(outer, fg_color=BG, corner_radius=0)
        footer.pack(side="bottom", fill="x")
        self._text_button(footer, "历史", lambda: self._show_page("history"), width=54).pack(side="left")
        self._text_button(footer, "返回首页", lambda: self._show_page("home"), width=78).pack(side="right")

    def _open_models_from_settings(self) -> None:
        if self.busy:
            return
        self._model_return_page = "settings"
        self._open_models_page()

    # ------------------------------------------------------------------
    # 管理员权限
    # ------------------------------------------------------------------

    def _refresh_admin_ui(self) -> None:
        if not hasattr(self, "admin_status_label"):
            return
        try:
            if hasattr(self, "_admin_auto_var"):
                self._admin_auto_var.set(lexi_admin.load_admin_preference(VAULT))
            if self._is_admin:
                self.admin_status_label.configure(text="运行权限：管理员")
                self.admin_request_button.configure(text="已具备管理员权限", state="disabled")
            else:
                self.admin_status_label.configure(text="运行权限：普通权限")
                self.admin_request_button.configure(text="申请管理员权限", state="normal")
        except Exception:
            pass

    def _maybe_prompt_admin(self) -> None:
        """非管理员启动：已记住的偏好直接弹 UAC，否则询问一次。"""
        if self._is_admin or self._admin_prompted:
            return
        if os.environ.get("LEXI_SKIP_ADMIN_PROMPT") == "1":
            return
        self._admin_prompted = True
        if (
            lexi_admin.load_admin_preference(VAULT)
            and not self._elevation_attempt
        ):
            self._auto_elevate()
        else:
            self._show_admin_dialog()

    def _auto_elevate(self) -> None:
        """上次已选过管理员重启：启动时直接请求 Windows UAC，不再弹中间窗口。"""
        ok, message = lexi_admin.request_elevation(
            extra_args=["--lexi-elevation-attempt"]
        )
        if ok:
            try:
                self.root.destroy()
            except Exception:
                pass
            return
        # 用户拒绝/取消 UAC 或策略禁止：保留普通权限继续用，给出可操作提示。
        try:
            self.home_hint.configure(
                text=(message + " 可在 设置 → 运行权限 重试或关闭自动申请。")[:180],
                text_color=ERROR,
            )
        except Exception:
            pass

    def _on_admin_auto_toggle(self) -> None:
        try:
            enabled = bool(self._admin_auto_var.get())
            lexi_admin.save_admin_preference(VAULT, enabled)
        except Exception as exc:  # noqa: BLE001
            try:
                self.admin_status_label.configure(
                    text=f"无法保存管理员偏好：{exc}", text_color=ERROR
                )
            except Exception:
                pass
            return
        if enabled:
            text = "已记住：以后启动直接请求 Windows UAC，不再弹这个中间窗口。请点“以管理员身份重启”完成本次。"
        else:
            text = "已关闭自动申请；以后启动仍会先询问管理员权限。"
        try:
            if self._admin_dialog is not None and self._admin_dialog.winfo_exists():
                self._admin_status_label.configure(text=text, text_color=MUTED)
        except Exception:
            pass

    def _on_admin_request_click(self) -> None:
        if self._is_admin:
            return
        self._show_admin_dialog()

    def _show_admin_dialog(self) -> None:
        if self._admin_dialog is not None and self._admin_dialog.winfo_exists():
            try:
                self._admin_dialog.lift()
                self._admin_dialog.focus_force()
            except Exception:
                pass
            return
        win = ctk.CTkToplevel(self.root)
        self._admin_dialog = win
        win.title("Lexi · 需要管理员权限")
        win.configure(fg_color=BG)
        win.resizable(False, False)
        try:
            center_window(win, 500, 300)
        except Exception:
            win.geometry("500x300")
        win.transient(self.root)
        icon = current_icon_path()
        if icon.is_file():
            try:
                win.iconbitmap(default=str(icon))
            except Exception:
                pass
        outer = ctk.CTkFrame(win, fg_color=BG, corner_radius=0)
        outer.pack(fill="both", expand=True, padx=26, pady=22)
        self._label(outer, "需要管理员权限", size=20, weight="bold").pack(fill="x")
        self._label(outer, lexi_admin.request_text(), size=12, wrap=440).pack(
            fill="x", pady=(14, 0)
        )
        self._admin_status_label = self._label(
            outer, "Windows 会弹出“用户账户控制”窗口，请选择“是”。", size=10,
            color=MUTED, wrap=440, height=42,
        )
        self._admin_status_label.pack(fill="x", pady=(10, 0))
        actions = ctk.CTkFrame(outer, fg_color=BG, corner_radius=0)
        actions.pack(side="bottom", fill="x")
        self._text_button(actions, "暂不", self._close_admin_dialog, width=62, height=36).pack(side="left")
        self._admin_restart_button = ctk.CTkButton(
            actions,
            text="以管理员身份重启",
            font=ctk.CTkFont(family=FONT_UI, size=12, weight="bold"),
            fg_color=WHITE,
            hover_color=WHITE_HOVER,
            text_color="#111113",
            text_color_disabled=DISABLED_TEXT,
            corner_radius=18,
            height=38,
            width=170,
            border_width=0,
            command=self._relaunch_as_admin,
        )
        self._admin_restart_button.pack(side="right")
        win.protocol("WM_DELETE_WINDOW", self._close_admin_dialog)
        try:
            win.update_idletasks()
            enable_window_rounding(win)
            win.grab_set()
            win.lift()
            win.focus_force()
        except Exception:
            pass

    def _close_admin_dialog(self) -> None:
        win = getattr(self, "_admin_dialog", None)
        self._admin_dialog = None
        if win is not None:
            try:
                try:
                    win.grab_release()
                except Exception:
                    pass
                win.destroy()
            except Exception:
                pass

    def _relaunch_as_admin(self) -> None:
        if self.busy:
            try:
                self._admin_status_label.configure(
                    text="当前有任务正在运行，请等待任务结束或取消后再切换管理员权限。",
                    text_color=ERROR,
                )
            except Exception:
                pass
            return
        try:
            self._admin_restart_button.configure(state="disabled", text="正在申请管理员权限…")
            self._admin_status_label.configure(text="正在等待 Windows 的确认…", text_color=MUTED)
            self.root.update_idletasks()
        except Exception:
            pass
        ok, message = lexi_admin.request_elevation(
            extra_args=["--lexi-elevation-attempt"]
        )
        if ok:
            try:
                lexi_admin.save_admin_preference(VAULT, True)
            except OSError:
                pass
            self._close_admin_dialog()
            try:
                self.root.destroy()
            except Exception:
                pass
            return
        try:
            self._admin_status_label.configure(text=message, text_color=ERROR)
            self._admin_restart_button.configure(state="normal", text="以管理员身份重启")
        except Exception:
            pass

    def _refresh_update_ui(self) -> None:
        if not hasattr(self, "update_button"):
            return
        if getattr(self, "_update_applied", False):
            text, state = "已更新，请重启", "disabled"
        elif getattr(self, "_update_available", None) is not None:
            text, state = f"更新到 v{self._update_available.version}", "disabled" if self.busy else "normal"
        else:
            text, state = "检查更新", "disabled" if self.busy else "normal"
        self.update_button.configure(text=text, state=state)
        self.update_version_label.configure(
            text=f"当前版本 v{lexi_update.APP_VERSION}"
            if not getattr(self, "_update_applied", False)
            else f"已更新到 v{getattr(self, '_updated_version', lexi_update.APP_VERSION)}"
        )

    def _on_update_click(self) -> None:
        if self.busy or getattr(self, "_update_applied", False):
            return
        if self._update_available is not None:
            self._set_busy(True, "update")
            self.update_status_label.configure(text=f"正在下载并安装 v{self._update_available.version}…", text_color=MUTED)
            self._worker_thread = threading.Thread(
                target=self._worker_update_apply, args=(self._update_available,), daemon=True
            )
            self._worker_thread.start()
            return
        self._set_busy(True, "update")
        self.update_status_label.configure(text="正在检查更新…", text_color=MUTED)
        self._worker_thread = threading.Thread(target=self._worker_update_check, daemon=True)
        self._worker_thread.start()

    # ------------------------------------------------------------------
    # 过程/日志对话框
    # ------------------------------------------------------------------

    @staticmethod
    def _format_progress(record: dict) -> str:
        lines = [
            "任务 ID：" + str(record.get("job_id") or "—"),
            "状态：" + str(record.get("status") or "—"),
            "模型：" + str(record.get("model_label") or record.get("model") or "—"),
        ]
        if record.get("status_text"):
            lines.append("结果：" + str(record["status_text"]))
        if record.get("detail"):
            lines.append("说明：" + str(record["detail"]))
        lines.append("耗时：" + lexi_jobs.format_elapsed(float(record.get("elapsed") or 0)))
        usage = lexi_jobs.format_usage(record.get("usage"))
        if usage:
            lines.append("用量：" + usage)
        events = record.get("events") or []
        if events:
            lines.append("")
            lines.append("--- 过程 ---")
            line_list = []
            for item in events:
                at = item.get("at")
                try:
                    clock = time.strftime("%H:%M:%S", time.localtime(float(at)))
                except Exception:
                    clock = ""
                line_list.append(f"{clock}  {item.get('text') or ''}")
            lines.extend(line_list)
        return "\n".join(lines)

    def _close_text_dialog(self) -> None:
        if self._text_dialog is not None:
            try:
                self._text_dialog.destroy()
            except Exception:
                pass
        self._text_dialog = None

    def _show_text_dialog(self, title: str, text: str, *, width: int = 760, height: int = 560) -> None:
        if self._text_dialog is not None and self._text_dialog.winfo_exists():
            try:
                self._text_dialog.destroy()
            except Exception:
                pass
        win = ctk.CTkToplevel(self.root)
        self._text_dialog = win
        win.title("Lexi · " + title)
        win.configure(fg_color=BG)
        win.geometry(f"{width}x{height}")
        win.minsize(520, 360)
        win.transient(self.root)
        icon = current_icon_path()
        if icon.is_file():
            try:
                win.iconbitmap(default=str(icon))
            except Exception:
                pass
        outer = ctk.CTkFrame(win, fg_color=BG, corner_radius=0)
        outer.pack(fill="both", expand=True, padx=20, pady=16)
        head = ctk.CTkFrame(outer, fg_color=BG, corner_radius=0)
        head.pack(fill="x")
        self._label(head, title, size=15, weight="bold").pack(side="left")
        box = ctk.CTkTextbox(
            outer,
            fg_color=SURFACE,
            text_color=TEXT,
            border_width=1,
            border_color=BORDER,
            corner_radius=16,
            font=ctk.CTkFont(family=FONT_UI, size=11),
            scrollbar_button_color=BORDER,
            scrollbar_button_hover_color=SURFACE_HOVER,
            wrap="word",
        )
        box.pack(fill="both", expand=True, pady=(12, 10))
        box.insert("1.0", text)
        box.configure(state="disabled")
        bottom = ctk.CTkFrame(outer, fg_color=BG, corner_radius=0)
        bottom.pack(fill="x")
        def copy_text():
            try:
                self.root.clipboard_clear()
                self.root.clipboard_append(text)
            except Exception:
                pass
        self._text_button(bottom, "复制", copy_text, width=70, height=34).pack(side="left")
        ctk.CTkButton(
            bottom,
            text="关闭",
            font=ctk.CTkFont(family=FONT_UI, size=11, weight="bold"),
            fg_color=WHITE,
            hover_color=WHITE_HOVER,
            text_color="#111113",
            corner_radius=16,
            height=34,
            width=82,
            border_width=0,
            command=self._close_text_dialog,
        ).pack(side="right")
        win.protocol("WM_DELETE_WINDOW", self._close_text_dialog)
        try:
            win.update_idletasks()
            enable_window_rounding(win)
        except Exception:
            pass
        win.lift()

    def _open_last_job_log(self) -> None:
        record = self._progress.snapshot()
        history_job_id = str((getattr(self, "_last_result_info", {}) or {}).get("job_id") or "")
        if record.get("status") != "running" and history_job_id:
            for item in lexi_jobs.read_history(VAULT):
                if str(item.get("job_id") or "") == history_job_id:
                    record = item
                    break
            else:
                record = dict(record)
                record["job_id"] = history_job_id
        self._show_text_dialog("本次任务过程", self._format_progress(record), width=780, height=600)

    # ------------------------------------------------------------------
    # 知识增量地图
    # ------------------------------------------------------------------

    def _open_knowledge_map(self) -> None:
        path = Path(getattr(self, "_last_map_path", "") or "")
        kmap = lexi_graph.load_map(path if path.is_file() else None)
        if kmap is None:
            messagebox.showinfo("Lexi", "这次任务没有可显示的知识地图。", parent=self.root)
            return
        self._current_map_data = kmap
        if self._map_window is not None and self._map_window.winfo_exists():
            try:
                self._map_window.destroy()
            except Exception:
                pass
        win = ctk.CTkToplevel(self.root)
        self._map_window = win
        win.title("Lexi · 本次知识地图")
        win.configure(fg_color=BG)
        win.geometry("940x680")
        win.minsize(760, 540)
        win.transient(self.root)
        outer = ctk.CTkFrame(win, fg_color=BG, corner_radius=0)
        outer.pack(fill="both", expand=True, padx=20, pady=16)
        summary = kmap.get("summary", {})
        head = ctk.CTkFrame(outer, fg_color=BG, corner_radius=0)
        head.pack(fill="x")
        self._label(head, "本次知识地图", size=16, weight="bold").pack(side="left")
        self._label(
            head,
            f"新增 {summary.get('added_pages', 0)} 页 · 更新 {summary.get('updated_pages', 0)} 页 · "
            f"新增连线 {summary.get('added_links', 0)} 条",
            size=11, color=MUTED,
        ).pack(side="right")
        self._label(
            outer,
            "白色节点 = 新增页面，浅灰 = 更新，暗灰 = 相邻已有页面；亮线 = 新增双链。节点是页面，连线是 wiki 双链，不是 AI 的思考过程。",
            size=10, color=MUTED, wrap=860,
        ).pack(fill="x", pady=(6, 10))
        body = ctk.CTkFrame(outer, fg_color=BG, corner_radius=0)
        body.pack(fill="both", expand=True)
        self._map_canvas = tk.Canvas(body, bg=BG, highlightthickness=0, bd=0)
        self._map_canvas.pack(side="left", fill="both", expand=True)
        side = ctk.CTkTextbox(
            body,
            width=270,
            fg_color=SURFACE,
            text_color=TEXT,
            border_width=1,
            border_color=BORDER,
            corner_radius=14,
            font=ctk.CTkFont(family=FONT_UI, size=11),
            scrollbar_button_color=BORDER,
            scrollbar_button_hover_color=SURFACE_HOVER,
            wrap="word",
        )
        side.pack(side="right", fill="y", padx=(12, 0))
        self._map_side_text = side
        side.insert("1.0", self._map_side_text_for(kmap))
        side.configure(state="disabled")
        self._map_canvas.bind("<Configure>", lambda _event: self._draw_knowledge_map())
        bottom = ctk.CTkFrame(outer, fg_color=BG, corner_radius=0)
        bottom.pack(fill="x", pady=(10, 0))
        self._text_button(bottom, "关闭", self._close_map_window, width=70, height=34).pack(side="right")
        win.protocol("WM_DELETE_WINDOW", self._close_map_window)
        try:
            win.update_idletasks()
            enable_window_rounding(win)
        except Exception:
            pass
        self._draw_knowledge_map()

    @staticmethod
    def _map_side_text_for(kmap: dict) -> str:
        lines: list[str] = []
        def add(title: str, items: list["dict"], formatter) -> None:
            lines.append(f"{title}（{len(items)}）")
            if not items:
                lines.append("无")
            for item in items[:40]:
                lines.append("· " + formatter(item))
            if len(items) > 40:
                lines.append(f"…还有 {len(items) - 40} 条")
            lines.append("")
        add("新增页面", kmap.get("added_pages", []), lambda item: item.get("title") or item.get("id", ""))
        add("更新页面", kmap.get("updated_pages", []), lambda item: item.get("title") or item.get("id", ""))
        if kmap.get("removed_pages"):
            add("移除页面", kmap["removed_pages"], lambda item: item.get("title") or item.get("id", ""))
        add(
            "新增连线",
            kmap.get("added_links", []),
            lambda item: f"{item.get('source_title') or item.get('source')} → {item.get('target_title') or item.get('target')}",
        )
        lines.append("说明：这里比较的是任务前后的 wiki 页面和双链；如果只是正文改写而没有新链接，不会有新增连线。")
        return "\n".join(lines)

    def _close_map_window(self) -> None:
        if self._map_window is not None:
            try:
                self._map_window.destroy()
            except Exception:
                pass
        self._map_window = None
        self._map_canvas = None
        self._map_side_text = None

    def _draw_knowledge_map(self) -> None:
        canvas = self._map_canvas
        kmap = self._current_map_data
        if canvas is None or not kmap:
            return
        try:
            canvas.delete("all")
            width = max(320, canvas.winfo_width())
            height = max(280, canvas.winfo_height())
        except Exception:
            return
        nodes = kmap.get("nodes") or []
        edges = kmap.get("edges") or []
        if not nodes:
            canvas.create_text(width / 2, height / 2, text="本次没有可显示的页面变化。", fill=MUTED, font=(FONT_UI, 11))
            return
        focused = [node for node in nodes if node.get("status") in ("new", "updated", "removed")]
        if not focused:
            focused = nodes[:12]
        other = [node for node in nodes if node not in focused]
        # 给高亮节点更多可见性；邻居限制以避免文字重叠。
        other = other[:24]
        positions: dict[str, tuple[float, float]] = {}
        cx, cy = width / 2, height / 2
        inner_r = min(width, height) * (0.0 if len(focused) == 1 else 0.19)
        outer_r = min(width, height) * 0.37
        if len(focused) == 1:
            positions[focused[0]["id"]] = (cx, cy)
        else:
            for index, node in enumerate(focused):
                angle = -1.5708 + 2 * 3.14159 * index / len(focused)
                positions[node["id"]] = (cx + inner_r * __import__("math").cos(angle), cy + inner_r * __import__("math").sin(angle))
        if other:
            for index, node in enumerate(other):
                angle = -1.5708 + 2 * 3.14159 * index / max(1, len(other))
                positions[node["id"]] = (cx + outer_r * __import__("math").cos(angle), cy + outer_r * __import__("math").sin(angle))

        # 边先画，节点后画。
        for edge in edges:
            source = edge.get("source")
            target = edge.get("target")
            if source not in positions or target not in positions:
                continue
            x1, y1 = positions[source]
            x2, y2 = positions[target]
            status = edge.get("status")
            if status == "new":
                color, line_width = WHITE, 2
            elif status == "removed":
                color, line_width = ERROR, 1
            else:
                color, line_width = "#3a3a3c", 1
            canvas.create_line(x1, y1, x2, y2, fill=color, width=line_width)

        state_style = {
            "new": (WHITE, WHITE, "#111113"),
            "updated": ("#b8b8bd", "#d1d1d6", "#111113"),
            "existing": ("#414145", "#5a5a5f", "#d1d1d6"),
            "removed": (BG, ERROR, ERROR),
        }
        for node in nodes:
            node_id = node.get("id")
            if node_id not in positions:
                continue
            x, y = positions[node_id]
            status = node.get("status") or "existing"
            fill, outline, text_color = state_style.get(status, state_style["existing"])
            radius = 9 if status in ("new", "updated", "removed") else 5
            canvas.create_oval(x - radius, y - radius, x + radius, y + radius, fill=fill, outline=outline, width=1.5 if status != "existing" else 1)
            title = str(node.get("title") or node_id)
            focus_here = node in focused
            if not focus_here:
                title = title[:10] + ("…" if len(title) > 10 else "")
            else:
                title = title[:18] + ("…" if len(title) > 18 else "")
            dx = x - cx
            if abs(dx) < 14:
                anchor = "n" if y >= cy else "s"
                tx, ty = x, y + (radius + 5 if y >= cy else -(radius + 5))
            elif dx > 0:
                anchor, tx, ty = "w", x + radius + 5, y
            else:
                anchor, tx, ty = "e", x - radius - 5, y
            canvas.create_text(
                tx, ty, text=title, anchor=anchor, fill=TEXT if focus_here else text_color,
                font=(FONT_UI, 10 if focus_here else 9, "bold" if focus_here else "normal")
            )

    # ------------------------------------------------------------------
    # 状态/模型显示与首页刷新
    # ------------------------------------------------------------------

    def _model_option_available(self) -> bool:
        if self.model_selection is None:
            return False
        if self.model_catalog is None:
            return True  # 还未刷新时保留上次选择，不误判不可用
        return lexi_models.option_for_selection(self.model_catalog, self.model_selection) is not None

    def _update_model_chip(self) -> None:
        if not hasattr(self, "model_button"):
            return
        sel = self.model_selection
        if sel is None:
            text = "选择整理模型  " + CHIP_ARROW
            status = "尚未选择"
            settings_hint = "开始整理前先选择一个模型。"
        else:
            available = self._model_option_available()
            text = sel.display_label + ("  " + CHIP_ARROW if available else "（当前不可用）  " + CHIP_ARROW)
            status = sel.source_label if available else "上次选择的模型当前不可用，请重新选择"
            settings_hint = f"当前：{sel.display_label} · {sel.source_label}"
        try:
            self.model_button.configure(text=text)
            self.home_model_status.configure(text=status)
            self.settings_model_button.configure(text=text)
            self.settings_model_hint.configure(text=settings_hint)
        except Exception:
            pass

    def _refresh_assessment(self) -> None:
        try:
            _state, current, new_list, modified_list, _missing, _unchanged = __import__("llmwiki").compute_changes(False)
            paths = [current[name] for name in (new_list + modified_list) if name in current]
            lint_code, _ = lint_snapshot()
            self._assessment = lexi_models.assess_sources(paths, lint_errors=lint_code != 0)
        except Exception:
            self._assessment = None
        self._current_recommendation = (
            lexi_models.recommend_model(self.model_catalog, self._assessment)
            if self.model_catalog is not None and self._assessment is not None
            else None
        )

    def _update_info(self) -> None:
        self._refresh_assessment()
        assessment = self._assessment
        lint_bad = bool(assessment and assessment.lint_errors)
        count = assessment.source_count if assessment is not None else 0
        if count:
            self.home_summary_label.configure(
                text=f"待整理 {count} 个来源 · lint {'有错误' if lint_bad else '通过'}"
            )
        elif lint_bad:
            self.home_summary_label.configure(text="没有新来源 · lint 有错误，可让 Lexi 修复")
        else:
            self.home_summary_label.configure(text="没有待整理内容 · lint 通过")
        self._update_model_chip()
        if hasattr(self, "info_label"):
            try:
                self.info_label.configure(text=baseline_text())
            except Exception:
                pass
        if self._page == "models":
            self._render_models()

    def _load_last_run(self) -> None:
        self._apply_last_run(read_last_run())

    def _set_busy(self, busy: bool, job_kind: str | None = None) -> None:
        was = getattr(self, "busy", False)
        self.busy = busy
        self._job_kind = job_kind if busy else None
        if busy and job_kind in ("conversation", "files") and not was:
            self._live_status_text = ""
            self._show_page("running")
        if not busy and job_kind is None:
            self._live_status_text = ""
        self._refresh_buttons()
        if hasattr(self, "update_button"):
            self._refresh_update_ui()

    def _refresh_buttons(self) -> None:
        if not hasattr(self, "button"):
            return
        busy = getattr(self, "busy", False)
        self._update_mode_tabs()
        if busy:
            self.button.configure(state="disabled", text="正在整理…" if self._job_kind in ("conversation", "files") else "开始整理新增对话")
            self.file_button.configure(state="disabled", text="正在整理…" if self._job_kind in ("conversation", "files") else "提交并编译", fg_color=SURFACE_HOVER, hover_color=SURFACE_HOVER, text_color=DISABLED_TEXT, text_color_disabled=DISABLED_TEXT)
            self.model_button.configure(state="disabled")
            self.settings_model_button.configure(state="disabled")
            self.refresh_models_button.configure(state="disabled")
            return
        self.button.configure(state="normal", text="开始整理新增对话")
        if getattr(self, "dropped_files", None):
            self.file_button.configure(state="normal", text="提交并编译", fg_color=WHITE, hover_color=WHITE_HOVER, text_color="#111113", text_color_disabled=DISABLED_TEXT)
        else:
            self.file_button.configure(state="disabled", text="提交并编译", fg_color=SURFACE_HOVER, hover_color=SURFACE_HOVER, text_color=DISABLED_TEXT, text_color_disabled=DISABLED_TEXT)
        self.model_button.configure(state="normal")
        self.settings_model_button.configure(state="normal")
        try:
            self.refresh_models_button.configure(state="disabled" if self._model_refreshing else "normal", text="正在读取…" if self._model_refreshing else "刷新模型列表")
        except Exception:
            pass

    def _ensure_model_selected(self) -> bool:
        if self._model_option_available():
            return True
        self._model_return_page = "home"
        self._update_info()
        self._show_page("models")
        self.home_hint.configure(text="先选择一个整理模型，再开始整理。", text_color=TEXT)
        return False

    def _start(self) -> None:
        if self.busy:
            return
        if not self._ensure_model_selected():
            return
        selection = self.model_selection
        assert selection is not None
        self._last_job_kind = "conversation"
        self._last_dropped_files = []
        self._progress.start("conversation", model=selection.model, provider=selection.provider)
        self._progress.set(model_label=selection.display_label, reasoning_effort=selection.effort)
        self._cancel.reset()
        lexi_jobs.write_active_job(VAULT, self._progress.snapshot())
        self._set_busy(True, "conversation")
        self._live_status_text = "正在检查并归档新增对话…"
        try:
            self.status_label.configure(text=self._live_status_text, text_color=MUTED)
        except Exception:
            pass
        self._worker_thread = threading.Thread(target=self._worker, daemon=True)
        self._worker_thread.start()

    def _start_files(self) -> None:
        if self.busy or not self.dropped_files:
            return
        if not self._ensure_model_selected():
            return
        selection = self.model_selection
        assert selection is not None
        selected = list(self.dropped_files)
        self._last_job_kind = "files"
        self._last_dropped_files = list(selected)
        self._progress.start("files", model=selection.model, provider=selection.provider)
        self._progress.set(model_label=selection.display_label, reasoning_effort=selection.effort)
        self._cancel.reset()
        lexi_jobs.write_active_job(VAULT, self._progress.snapshot())
        self._set_busy(True, "files")
        self._live_status_text = "正在复制文件到 sources…"
        try:
            self.status_label.configure(text=self._live_status_text, text_color=MUTED)
        except Exception:
            pass
        self._worker_thread = threading.Thread(target=self._worker_files, args=(selected,), daemon=True)
        self._worker_thread.start()

    def _request_cancel(self) -> None:
        if self._job_kind not in ("conversation", "files") or not self._progress.running():
            return
        self._cancel.request()
        self._progress.request_cancel()
        self._progress.set(phase="cancel", phase_label="正在取消并回滚…")
        try:
            self.cancel_button.configure(state="disabled", text="正在取消并回滚…")
            self.running_phase_label.configure(text="正在取消并回滚…")
            self.running_detail_label.configure(text="正在结束 DSH 并恢复任务前的 wiki 状态…")
        except Exception:
            pass

    def _retry_last(self) -> None:
        if self.busy:
            return
        if self._last_job_kind == "files":
            if self.dropped_files:
                self._start_files()
            else:
                self._mode = "files"
                self._show_page("home")
                self.home_hint.configure(
                    text="原来的文件选择没有保留；请重新拖入或选择文件后再提交。",
                    text_color=TEXT,
                )
        else:
            self._start()

    def _on_last_run_update(self) -> None:
        """done 之后更新首页与模型推荐。"""
        self._update_info()

    # ------------------------------------------------------------------
    # 消息队列
    # ------------------------------------------------------------------

    def _poll_messages(self) -> None:
        try:
            while True:
                kind, payload = self.messages.get_nowait()
                if kind == "status":
                    text = str(payload)
                    self._live_status_text = text
                    if self._page == "running":
                        try:
                            self.running_detail_label.configure(text=text)
                        except Exception:
                            pass
                elif kind == "done":
                    self._handle_done(payload)
                elif kind == "models_loaded":
                    self._model_refreshing = False
                    self._model_error = ""
                    self.model_catalog = payload if isinstance(payload, dict) else None
                    self._update_model_chip()
                    self._update_info()
                    self._refresh_buttons()
                elif kind == "models_error":
                    self._model_refreshing = False
                    self._model_error = str(payload)
                    if self._page == "models":
                        self._render_models()
                    self._refresh_buttons()
                elif kind == "update_checked":
                    info = payload if isinstance(payload, lexi_update.UpdateInfo) else None
                    self._set_busy(False)
                    if info is None:
                        self._update_available = None
                        self.update_status_label.configure(text=f"已是最新版本 v{lexi_update.APP_VERSION}。", text_color=MUTED)
                    else:
                        self._update_available = info
                        self.update_status_label.configure(text=f"发现新版本 v{info.version}，点击按钮更新。", text_color=TEXT)
                    self._refresh_update_ui()
                elif kind == "update_error":
                    self._set_busy(False)
                    self.update_status_label.configure(text="更新失败：请查看错误提示。", text_color=ERROR)
                    self._refresh_update_ui()
                    from tkinter import messagebox as _messagebox
                    _messagebox.showerror("Lexi 更新", str(payload), parent=self.root)
                elif kind == "update_done":
                    data = payload if isinstance(payload, dict) else {}
                    version = str(data.get("version") or "新版本")
                    self._updated_version = version
                    self._update_available = None
                    self._update_applied = True
                    self._set_busy(False)
                    self.update_status_label.configure(
                        text=f"已更新到 v{version}，请完全关闭并重新打开 Lexi。", text_color=TEXT
                    )
                    self._refresh_update_ui()
        except queue.Empty:
            pass
        if self.root.winfo_exists():
            self.root.after(100, self._poll_messages)

    def _handle_done(self, payload: object) -> None:
        data = payload if isinstance(payload, dict) else {}
        success = bool(data.get("success"))
        status = str(data.get("status") or "")
        report = str(data.get("report") or "")
        clear_drop = bool(data.get("clear_drop"))
        job_kind = str(data.get("job_kind") or self._last_job_kind or "conversation")
        self._last_job_kind = job_kind
        self._set_busy(False)
        if job_kind == "files":
            self._mode = "files"
        else:
            self._mode = "conversation"
        if clear_drop:
            self._clear_drop()
        self._record_last_run(success, status, report)
        self.home_hint.configure(
            text="就绪。" if success else "上次整理未完成，可在结果页查看原因或重试。",
            text_color=MUTED if success else ERROR,
        )
        self._update_info()
        self._update_result_page()
        self._show_page("result")
        if (
            not success
            and not self._is_admin
            and lexi_admin.looks_like_auth_failure(report)
        ):
            # 普通权限下 DSH 可能读不到已保存的 API Key；失败后直接提供管理员重启入口。
            self.root.after(350, self._show_admin_dialog)

    # ------------------------------------------------------------------
    # 关闭
    # ------------------------------------------------------------------

    def _on_close(self) -> None:
        if self.busy:
            if self._job_kind == "update":
                title = "正在更新"
                detail = "Lexi 正在检查或安装更新。现在关闭可能中断更新；如果已经开始替换文件，旧 tools 仍保留在更新备份中。\n\n确定关闭吗？"
            elif self._job_kind in ("conversation", "files"):
                title = "仍在整理"
                detail = "Lexi 仍在整理。关闭窗口会取消当前任务，并把 wiki 与来源台账回滚到任务开始前；已新增到 sources 的原始文件不会删除。\n\n确定取消并关闭吗？"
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
        self._hide_tooltip()
        self._close_text_dialog()
        self._close_map_window()
        self._close_admin_dialog()
        try:
            self.root.destroy()
        except Exception:
            pass
