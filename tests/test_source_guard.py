from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "payload" / "tools"))

import lexi_graph  # noqa: E402
import lexi_jobs  # noqa: E402


class SourceGuardTests(unittest.TestCase):
    def _vault(self, root: Path) -> None:
        (root / "wiki").mkdir(parents=True)
        (root / ".llmwiki").mkdir()
        (root / "sources").mkdir()
        (root / "wiki" / "overview.md").write_text("original wiki", encoding="utf-8")
        (root / ".llmwiki" / "state.json").write_text('{"sources": {}}', encoding="utf-8")
        (root / "sources" / "a.md").write_text("original source alpha", encoding="utf-8")
        (root / "sources" / "b.pdf").write_bytes(b"original binary")

    def test_source_changes_and_restore_quarantine_on_violation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            vault = Path(td)
            self._vault(vault)
            snapshot = lexi_jobs.JobSnapshot(vault, "job-guard")
            snapshot.create(include_sources=True)
            (vault / "sources" / "a.md").write_text("tampered source", encoding="utf-8")
            (vault / "sources" / "b.pdf").unlink()
            (vault / "sources" / "new.md").write_text("unexpected extra source", encoding="utf-8")
            (vault / "wiki" / "overview.md").write_text("tampered wiki", encoding="utf-8")
            changes = snapshot.source_changes()
            self.assertEqual(changes["changed"], ["sources/a.md"])
            self.assertEqual(changes["removed"], ["sources/b.pdf"])
            self.assertEqual(changes["added"], ["sources/new.md"])
            self.assertTrue(snapshot.has_source_changes())
            restored = snapshot.restore_sources()
            self.assertEqual(restored["restored"], 2)
            self.assertEqual(restored["quarantined"], 1)
            self.assertEqual((vault / "sources" / "a.md").read_text(encoding="utf-8"), "original source alpha")
            self.assertEqual((vault / "sources" / "b.pdf").read_bytes(), b"original binary")
            self.assertFalse((vault / "sources" / "new.md").exists())
            self.assertTrue(any((vault / ".llmwiki" / "quarantine").rglob("new.md")))
            outcome = snapshot.restore()
            self.assertEqual(outcome["errors"], [])
            self.assertEqual((vault / "wiki" / "overview.md").read_text(encoding="utf-8"), "original wiki")
            snapshot.discard()

    def test_snapshot_without_sources_has_no_guard(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            vault = Path(td)
            self._vault(vault)
            snapshot = lexi_jobs.JobSnapshot(vault, "job-no-guard")
            snapshot.create()
            self.assertIsNone(snapshot.source_changes())
            (vault / "sources" / "a.md").write_text("changed after non-guarded snapshot", encoding="utf-8")
            self.assertEqual(snapshot.restore_sources()["restored"], 0)
            snapshot.discard()

    def test_cleanup_keeps_newest_backups_and_maps(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            vault = Path(td)
            backups = vault / ".llmwiki" / "job-backups"
            maps = vault / ".llmwiki" / "knowledge-maps"
            backups.mkdir(parents=True)
            maps.mkdir(parents=True)
            for index in range(6):
                folder = backups / f"job-{index}"
                folder.mkdir()
                (folder / "manifest.json").write_text("{}", encoding="utf-8")
                os.utime(folder, (time.time() + index, time.time() + index))
                (maps / f"job-{index}.json").write_text("{}", encoding="utf-8")
                os.utime(maps / f"job-{index}.json", (time.time() + index, time.time() + index))
            removed = lexi_jobs.cleanup_job_backups(vault, keep=2)
            self.assertEqual(len(removed), 4)
            self.assertEqual(sorted(item.name for item in backups.iterdir()), ["job-4", "job-5"])
            lexi_graph.cleanup_maps(vault, keep=2)
            self.assertEqual(sorted(item.name for item in maps.iterdir()), ["job-4.json", "job-5.json"])


if __name__ == "__main__":
    unittest.main()
