#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""lexi_jobs 的隔离单元测试：不打开窗口、不访问 DSH、只操作临时目录。"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import lexi_jobs  # noqa: E402


class JobSnapshotTests(unittest.TestCase):
    def make_vault(self) -> Path:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        vault = Path(temporary.name) / "vault"
        (vault / "wiki").mkdir(parents=True)
        (vault / ".llmwiki").mkdir()
        (vault / "wiki" / "overview.md").write_text("good", encoding="utf-8")
        (vault / ".llmwiki" / "state.json").write_text('{"ok": 1}', encoding="utf-8")
        (vault / "sources").mkdir()
        (vault / "sources" / "来源.md").write_text("source read-only", encoding="utf-8")
        return vault

    def test_create_then_restore_removes_partial_pages(self) -> None:
        vault = self.make_vault()
        workspace = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: workspace.exists() and workspace.rmdir())
        snapshot = lexi_jobs.JobSnapshot(vault, "job-1")
        snapshot.create()
        # Model writes half-finished pages and changes state.
        (vault / "wiki" / "overview.md").write_text("broken", encoding="utf-8")
        (vault / "wiki" / "partial.md").write_text("half", encoding="utf-8")
        (vault / ".llmwiki" / "state.json").write_text('{"bad": true}', encoding="utf-8")
        outcome = snapshot.restore()
        self.assertEqual(outcome["errors"], [])
        self.assertEqual((vault / "wiki" / "overview.md").read_text(encoding="utf-8"), "good")
        self.assertFalse((vault / "wiki" / "partial.md").exists())
        self.assertEqual((vault / ".llmwiki" / "state.json").read_text(encoding="utf-8"), '{"ok": 1}')
        # sources is never touched.
        self.assertEqual((vault / "sources" / "来源.md").read_text(encoding="utf-8"), "source read-only")

    def test_restore_rejects_corrupt_snapshot(self) -> None:
        vault = self.make_vault()
        snapshot = lexi_jobs.JobSnapshot(vault, "job-2")
        snapshot.create()
        (snapshot.root / "files" / "wiki" / "overview.md").write_text("corrupt", encoding="utf-8")
        (vault / "wiki" / "overview.md").write_text("current", encoding="utf-8")
        outcome = snapshot.restore()
        self.assertTrue(outcome["errors"])
        self.assertEqual((vault / "wiki" / "overview.md").read_text(encoding="utf-8"), "current")

    def test_snapshot_never_copies_sources_or_tools(self) -> None:
        vault = self.make_vault()
        (vault / "tools").mkdir()
        (vault / "tools" / "secret.py").write_text("x", encoding="utf-8")
        snapshot = lexi_jobs.JobSnapshot(vault, "job-3")
        snapshot.create()
        self.assertIn("wiki/overview.md", snapshot.manifest["files"])
        self.assertFalse((snapshot.root / "files" / "sources" / "来源.md").exists())
        self.assertFalse((snapshot.root / "files" / "tools").exists())


class JobProgressTests(unittest.TestCase):
    def test_dsh_json_events_update_progress(self) -> None:
        import json

        progress = lexi_jobs.JobProgress()
        progress.start("conversation", model="deepseek-v4.1-flash", provider="qwen")
        events = [
            {"type": "session", "sessionId": "s"},
            {"type": "status", "phase": "turn_start", "turn": 1},
            {"type": "text", "text": "hi"},
            {"type": "tool_call", "callId": "c1", "tool": "write_file", "input": {}},
            {"type": "tool_result", "callId": "c1", "status": "completed", "result": "ok"},
            {"type": "status", "phase": "step_end", "turn": 1, "step": 1, "usage": {"totalTokens": 120, "cacheReadTokens": 60}},
            {"type": "final", "reason": {"kind": "completed"}, "text": "done"},
        ]
        for event in events:
            lexi_jobs.classify_dsh_event(event, progress)
        snap = progress.snapshot()
        self.assertEqual(snap["steps"], 1)
        self.assertEqual(snap["tools"], 1)
        self.assertEqual(snap["usage"]["totalTokens"], 120)
        self.assertTrue(any("写入" in item["text"] for item in snap["events"]))
        self.assertEqual(lexi_jobs.format_usage(snap["usage"]), "120 tokens · 缓存命中 50%")

    def test_parse_model_from_overlay_does_not_copy_credentials(self) -> None:
        text = """\
- id: agent-default-model
  name: "@deepseek-ai/dsh-agent-default-model"
  config:
    provider: qwen-token-plan-individual-cn
    model: deepseek-v4.1-flash
- id: llm-pi-ai
  config:
    providers:
      qwen-token-plan-individual-cn:
        apiKeyEnv: MY_SECRET_ENV
"""
        provider, model = lexi_jobs.parse_model_from_overlay(text)
        self.assertEqual((provider, model), ("qwen-token-plan-individual-cn", "deepseek-v4.1-flash"))

    def test_cancel_scope_and_finalize(self) -> None:
        progress = lexi_jobs.JobProgress()
        cancel = lexi_jobs.CancelScope()
        progress.start("files")
        self.assertTrue(progress.request_cancel())
        self.assertEqual(progress.snapshot()["status"], "running")
        self.assertTrue(progress.snapshot()["cancel_requested"])
        cancel.request()
        self.assertTrue(cancel.is_set())
        progress.finalize("failed", "cancelled", retryable=True)
        snap = progress.snapshot()
        self.assertEqual(snap["status"], "failed")
        self.assertTrue(snap["retryable"])

    def test_history_is_trimmed_and_loaded(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            vault = Path(temporary)
            for index in range(lexi_jobs.MAX_HISTORY + 5):
                lexi_jobs.append_history(vault, {"job_id": str(index), "success": True})
            history = lexi_jobs.read_history(vault)
            self.assertEqual(len(history), lexi_jobs.MAX_HISTORY)
            self.assertEqual(history[0]["job_id"], "5")
            self.assertEqual(history[-1]["job_id"], str(lexi_jobs.MAX_HISTORY + 4))

    def test_job_state_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            vault = Path(temporary)
            lexi_jobs.write_job_state(vault, {"status": "running", "job_id": "x"})
            self.assertEqual(lexi_jobs.read_job_state(vault)["job_id"], "x")

    def test_failed_job_history_record_contains_outcome(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            vault = Path(temporary)
            progress = lexi_jobs.JobProgress()
            progress.start("conversation", model="fake-model", provider="qwen")
            progress.set(phase="verify", phase_label="正在校验")
            progress.event("已开始")
            progress.finalize("failed", "整理失败，已自动回滚。", retryable=True)
            snapshot = progress.snapshot()
            self.assertEqual(snapshot["status"], "failed")
            self.assertTrue(snapshot["retryable"])
            lexi_jobs.write_job_state(vault, snapshot)
            stored = lexi_jobs.read_job_state(vault)
            self.assertEqual(stored["detail"], "整理失败，已自动回滚。")
            self.assertTrue(any(item["text"] == "已开始" for item in stored["events"]))


if __name__ == "__main__":
    unittest.main()
