from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "payload" / "tools"))

import lexi_quality  # noqa: E402


class QualityCorpusTests(unittest.TestCase):
    def test_builtin_cases_are_well_formed(self) -> None:
        cases = lexi_quality.load_cases()
        self.assertGreaterEqual(len(cases), 6)
        ids = [case["id"] for case in cases]
        self.assertEqual(len(ids), len(set(ids)))
        for case in cases:
            self.assertTrue(case.get("title"))
            self.assertTrue(case.get("sources"))
            self.assertTrue(isinstance(case.get("must_include"), list))
            for source in case["sources"]:
                self.assertTrue(source.get("name", "").endswith(".md"))
                self.assertTrue(source.get("text"))

    def test_missing_term_fails(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            wiki = Path(td)
            (wiki / "overview.md").write_text("---\ntitle: 总览\n---\n没有数字\n", encoding="utf-8")
            result = lexi_quality.evaluate_wiki(lexi_quality.load_cases()[0], wiki)
            self.assertFalse(result["passed"])
            self.assertIn("100", result["checks"]["missing_terms"])

    def test_forbidden_term_fails(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            wiki = Path(td)
            (wiki / "overview.md").write_text(
                "---\ntitle: 总览\n---\n水、标准大气压、100、绝对零度\n[^1]: [x](../../sources/a.md)\n",
                encoding="utf-8",
            )
            result = lexi_quality.evaluate_wiki(lexi_quality.load_cases()[0], wiki)
            self.assertFalse(result["passed"])
            self.assertEqual(result["checks"]["forbidden_terms"], ["绝对零度"])

    def test_good_output_passes_mechanical_checks(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            wiki = Path(td)
            (wiki / "concepts").mkdir()
            (wiki / "overview.md").write_text(
                "---\ntitle: 总览\n---\n水在标准大气压下的沸点是 100 摄氏度[^1]。\n\n[^1]: [水的沸点.md](../../sources/水的沸点.md)\n",
                encoding="utf-8",
            )
            result = lexi_quality.evaluate_wiki(lexi_quality.load_cases()[0], wiki)
            self.assertTrue(result["passed"], result)

    def test_missing_frontmatter_fails_mechanical_check(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            wiki = Path(td)
            (wiki / "overview.md").write_text(
                "水 标准大气压 100\n[^1]: [水的沸点.md](../../sources/水的沸点.md)\n", encoding="utf-8"
            )
            result = lexi_quality.evaluate_wiki(lexi_quality.load_cases()[0], wiki)
            self.assertFalse(result["passed"])


if __name__ == "__main__":
    unittest.main()
