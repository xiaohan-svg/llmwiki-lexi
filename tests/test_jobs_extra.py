"""Additional isolated regression tests for Lexi job controls and working-tree journal."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "payload" / "tools"))

import lexi_jobs  # noqa: E402
import dsh_wiki_button  # noqa: E402
import lexi_update  # noqa: E402


class JobSnapshotEdgeTests(unittest.TestCase):
    def test_missing_snapshot_returns_error_without_touching_vault(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            vault = Path(td) / "vault"
            (vault / "wiki").mkdir(parents=True)
            (vault / "wiki" / "overview.md").write_text("keep", encoding="utf-8")
            result = lexi_jobs.JobSnapshot(vault, "missing").restore()
            self.assertTrue(result["errors"])
            self.assertEqual((vault / "wiki" / "overview.md").read_text(encoding="utf-8"), "keep")

    def test_empty_vault_can_create_and_discard_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            vault = Path(td)
            snapshot = lexi_jobs.JobSnapshot(vault, "empty")
            snapshot.create()
            self.assertTrue(snapshot.exists)
            self.assertEqual(snapshot.manifest["files"], {})
            snapshot.discard()
            self.assertFalse(snapshot.exists)

    def test_restore_recreates_deleted_wiki_directory(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            vault = Path(td)
            (vault / "wiki").mkdir()
            (vault / "wiki" / "a.md").write_text("A", encoding="utf-8")
            snapshot = lexi_jobs.JobSnapshot(vault, "deleted-dir")
            snapshot.create()
            (vault / "wiki" / "a.md").unlink()
            (vault / "wiki").rmdir()
            outcome = snapshot.restore()
            self.assertEqual(outcome["errors"], [])
            self.assertTrue((vault / "wiki" / "a.md").is_file())

    def test_restore_removes_new_files_from_nested_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            vault = Path(td)
            (vault / "wiki" / "concepts").mkdir(parents=True)
            (vault / "wiki" / "concepts" / "keep.md").write_text("keep", encoding="utf-8")
            snapshot = lexi_jobs.JobSnapshot(vault, "nested")
            snapshot.create()
            (vault / "wiki" / "concepts" / "bad.md").write_text("bad", encoding="utf-8")
            outcome = snapshot.restore()
            self.assertEqual(outcome["removed"], 1)
            self.assertFalse((vault / "wiki" / "concepts" / "bad.md").exists())
            self.assertTrue((vault / "wiki" / "concepts" / "keep.md").is_file())


class ProgressToolTests(unittest.TestCase):
    def test_powershell_tool_is_reported_as_reading_or_checking(self) -> None:
        self.assertIn("读取", lexi_jobs.describe_tool("pwsh"))
        self.assertIn("写入", lexi_jobs.describe_tool("write_file"))
        self.assertIn("标记", lexi_jobs.describe_tool("llmwiki_mark"))

    def test_unknown_tool_falls_back_to_tool_name(self) -> None:
        text = lexi_jobs.describe_tool("my-custom-tool")
        self.assertIn("my-custom-tool", text)

    def test_format_elapsed(self) -> None:
        self.assertEqual(lexi_jobs.format_elapsed(0), "00:00")
        self.assertEqual(lexi_jobs.format_elapsed(61), "01:01")
        self.assertEqual(lexi_jobs.format_elapsed(3661), "61:01")


class UpdaterVersionTests(unittest.TestCase):
    def test_module_versions_match_after_update(self) -> None:
        self.assertEqual(lexi_update.APP_VERSION, "0.4.1")
        self.assertEqual(dsh_wiki_button.lexi_update.APP_VERSION, "0.4.1")

    def test_active_job_round_trip_and_heartbeat_expiry(self) -> None:
        import time

        with tempfile.TemporaryDirectory() as td:
            vault = Path(td)
            data = {"status": "running", "job_id": "job-1"}
            lexi_jobs.write_active_job(vault, data)
            active = lexi_jobs.read_active_job(vault)
            self.assertEqual(active["job_id"], "job-1")
            # Force an expired heartbeat and ensure the stale lock is ignored.
            import json

            path = vault / ".llmwiki" / lexi_jobs.ACTIVE_JOB_FILE
            payload = json.loads(path.read_text(encoding="utf-8"))
            payload["heartbeat_at"] = time.time() - 120
            path.write_text(json.dumps(payload), encoding="utf-8")
            self.assertIsNone(lexi_jobs.read_active_job(vault))
            lexi_jobs.write_active_job(vault, None)
            self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
