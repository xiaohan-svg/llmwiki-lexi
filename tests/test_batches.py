from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "payload" / "tools"))

import lexi_batches  # noqa: E402
import lexi_retry  # noqa: E402


class BatchTests(unittest.TestCase):
    def test_split_keeps_order_and_limits_size(self) -> None:
        self.assertEqual(
            lexi_batches.split_batches(["a", "b", "c", "d", "e"], 2),
            [["a", "b"], ["c", "d"], ["e"]],
        )
        self.assertEqual(lexi_batches.split_batches([], 2), [])

    def test_compare_batch_ok_and_out_of_scope(self) -> None:
        before = {"sources": {"sources/a.md": {"sha256": "old-a"}, "sources/b.md": {"sha256": "old-b"}, "sources/c.md": {"sha256": "old-c"}}}
        after = {"sources": {"sources/a.md": {"sha256": "new-a"}, "sources/b.md": {"sha256": "new-b"}, "sources/c.md": {"sha256": "old-c"}}}
        checked = lexi_batches.compare_batch(before, after, [], ["sources/a.md", "sources/b.md"])
        self.assertTrue(checked.ok)
        checked = lexi_batches.compare_batch(before, after, ["sources/b.md"], ["sources/a.md", "sources/b.md"])
        self.assertFalse(checked.ok)
        self.assertEqual(checked.unprocessed, ["sources/b.md"])
        after["sources"]["sources/c.md"] = {"sha256": "new-c"}
        checked = lexi_batches.compare_batch(before, after, [], ["sources/a.md", "sources/b.md"])
        self.assertFalse(checked.ok)
        self.assertEqual(checked.outside, ["sources/c.md"])

    def test_prompt_overrides_all_changed_and_lists_mark_paths(self) -> None:
        text = lexi_batches.prompt_addendum(
            ["sources/a.md", "sources/b c.pdf"], 1, 3,
            source_notes={"sources/b c.pdf": "已抽取到 .llmwiki/extracted/x"},
            extra_notes="[来源查重提示]\n- 近似重复",
        )
        self.assertIn("第 1/3 批", text)
        self.assertIn("不要运行 `mark --all-changed`", text)
        self.assertIn('mark "sources/a.md" "sources/b c.pdf"', text)
        self.assertIn("自动抽取文本说明", text)
        self.assertIn("近似重复", text)
        self.assertIn("不要向 `sources/` 新增文件", text)
        self.assertIn("不要运行 `dsh_sync.py export`", text)

    def test_progress_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            vault = Path(td)
            progress = lexi_batches.make_progress("job-1", "files", [["a", "b"], ["c"]], completed_batches=1)
            self.assertEqual(progress["completed_batches"], 1)
            self.assertEqual(progress["remaining_sources"], ["c"])
            lexi_batches.write_progress(vault, progress)
            self.assertEqual(lexi_batches.read_progress(vault)["job_id"], "job-1")
            lexi_batches.clear_progress(vault)
            self.assertIsNone(lexi_batches.read_progress(vault))

    def test_repair_prompt_batch_scope(self) -> None:
        repaired = lexi_retry.build_repair_prompt(
            "p", lint_text="bad", extra_note="本批仍未处理/标记：sources/a.md", scope_label="本批清单中的来源"
        )
        self.assertIn("本批仍未处理", repaired)
        self.assertIn("本批清单中的来源", repaired)
        self.assertNotIn("所有新增/变更来源都已处理", repaired)


if __name__ == "__main__":
    unittest.main()
