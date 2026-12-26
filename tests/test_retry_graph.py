from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "payload" / "tools"))

import lexi_graph  # noqa: E402
import lexi_retry  # noqa: E402


class RetryClassificationTests(unittest.TestCase):
    def test_transient_errors(self) -> None:
        for message in (
            "fetch failed: ECONNRESET",
            "HTTP 429 Too Many Requests",
            "LLM_OVERLOADED: service unavailable",
            "request timed out (ETIMEDOUT)",
        ):
            self.assertEqual(lexi_retry.classify_error(message), "transient", message)

    def test_fatal_errors_not_retried(self) -> None:
        for message in (
            "ACCOUNT_SIGN_IN_REQUIRED",
            "NO_ADAPTER: no adapter registered",
            "UNKNOWN_MODEL",
            "QUOTA_EXCEEDED",
            "HTTP 401 Unauthorized",
            "ERROR: user cancelled request",  # contains cancelled word from provider
            "some unexpected bug",
        ):
            self.assertEqual(lexi_retry.classify_error(message), "fatal", message)

    def test_empty_is_not_retried(self) -> None:
        self.assertEqual(lexi_retry.classify_error(""), "fatal")

    def test_repair_prompt_contains_feedback(self) -> None:
        original = "原始任务提示词"
        repaired = lexi_retry.build_repair_prompt(
            original, lint_text="lint errors: missing-frontmatter", pending_new=2, pending_modified=1
        )
        self.assertTrue(repaired.startswith(original))
        self.assertIn("自动重试反馈", repaired)
        self.assertIn("missing-frontmatter", repaired)
        self.assertIn("新增 2 个", repaired)
        self.assertIn("已经由 Lexi 自动回滚", repaired)


class GraphTests(unittest.TestCase):
    def make_wiki(self, root: Path, files: dict[str, str]) -> None:
        root.mkdir(parents=True, exist_ok=True)
        for relative, text in files.items():
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")

    def test_scan_wikilinks_alias_anchor_and_ignore_code(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            wiki = Path(td) / "wiki"
            self.make_wiki(
                wiki,
                {
                    "overview.md": '---\ntitle: "总览"\n---\n[[concepts/甲|甲概念]]\n[[wiki/concepts/乙]]\n[[concepts/甲#小节|别名]]\n`[[ignored]]`',
                    "concepts/甲.md": "---\ntitle: 甲\n---\n见 [[overview]]。\n```\n[[ignored]]\n```",
                    "concepts/乙.md": "---\ntitle: 乙\n---\n乙页。",
                },
            )
            graph = lexi_graph.scan_wiki(wiki)
            self.assertEqual(graph["nodes"]["overview"]["title"], "总览")
            self.assertEqual(graph["nodes"]["concepts/甲"]["title"], "甲")
            edges = {tuple(edge) for edge in graph["edges"]}
            self.assertIn(("overview", "concepts/甲"), edges)
            self.assertIn(("overview", "concepts/乙"), edges)
            self.assertIn(("concepts/甲", "overview"), edges)
            self.assertNotIn(("overview", "ignored"), edges)

    def test_delta_map_reports_added_updated_and_new_links(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            before_dir = Path(td) / "before"
            after_dir = Path(td) / "after"
            self.make_wiki(
                before_dir,
                {
                    "overview.md": "---\ntitle: 总览\n---\n旧内容",
                    "concepts/甲.md": "---\ntitle: 甲\n---\n见 [[overview]]。",
                    "concepts/旧页.md": "---\ntitle: 旧页\n---\n旧。",
                },
            )
            self.make_wiki(
                after_dir,
                {
                    "overview.md": "---\ntitle: 总览\n---\n更新内容 [[concepts/乙]]",
                    "concepts/甲.md": "---\ntitle: 甲\n---\n见 [[overview]]。",
                    "concepts/乙.md": "---\ntitle: 乙\n---\n见 [[concepts/甲]]。",
                },
            )
            before = lexi_graph.scan_wiki(before_dir)
            after = lexi_graph.scan_wiki(after_dir)
            kmap = lexi_graph.build_map(before, after, job_id="job-1")
            self.assertEqual(kmap["summary"]["added_pages"], 1)
            self.assertEqual(kmap["summary"]["updated_pages"], 1)
            self.assertEqual(kmap["summary"]["removed_pages"], 1)
            self.assertEqual(kmap["summary"]["added_links"], 2)
            self.assertEqual(set(kmap["added_pages"][0].keys()), {"id", "title"})
            status = {node["id"]: node["status"] for node in kmap["nodes"]}
            self.assertEqual(status["concepts/乙"], "new")
            self.assertEqual(status["overview"], "updated")
            self.assertEqual(status["concepts/甲"], "existing")
            new_edges = {(e["source"], e["target"]) for e in kmap["edges"] if e["status"] == "new"}
            self.assertIn(("overview", "concepts/乙"), new_edges)
            self.assertIn(("concepts/乙", "concepts/甲"), new_edges)

    def test_map_saved_and_loaded(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            vault = Path(td)
            kmap = {"job_id": "conversation-abc", "summary": {}, "nodes": [], "edges": []}
            path = lexi_graph.save_map(vault, kmap)
            self.assertTrue(path.is_file())
            self.assertEqual(lexi_graph.load_map(path)["summary"], {})
            self.assertEqual(lexi_graph.latest_map_for_job(vault, "conversation-abc"), path)


if __name__ == "__main__":
    unittest.main()
