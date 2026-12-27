from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "payload" / "tools"))

import lexi_models  # noqa: E402


def sample_payload() -> dict:
    return {
        "groups": [
            {"id": "deepseek-official", "name": "DeepSeek API", "models": []},
            {
                "id": "deepseek-account",
                "name": "DeepSeek Account",
                "models": [
                    {
                        "id": "deepseek-flash",
                        "name": "DeepSeek-V4.1-Flash",
                        "reasoning": {
                            "efforts": [{"id": "off"}, {"id": "low"}, {"id": "high"}, {"id": "max"}],
                            "defaultEffort": "high",
                        },
                        "input_modalities": ["text", "image"],
                        "context_window": 1048576,
                    },
                    {
                        "id": "deepseek-v4-pro",
                        "name": "DeepSeek-V4-Pro",
                        "reasoning": {
                            "efforts": [{"id": "off"}, {"id": "low"}, {"id": "high"}, {"id": "max"}],
                            "defaultEffort": "high",
                        },
                    },
                ],
            },
            {
                "id": "qwen-token-plan-individual-cn",
                "name": "qwen-token-plan-individual-cn",
                "models": [
                    {
                        "id": "deepseek-v4.1-flash",
                        "name": "DeepSeek V4.1 Flash",
                        "reasoning": {"efforts": [{"id": "low"}, {"id": "high"}, {"id": "max"}]},
                        "input_modalities": ["text", "image"],
                    },
                    {
                        "id": "qwen3.8-flash",
                        "name": "Qwen3.8 Flash",
                        "reasoning": {"efforts": [{"id": "low"}, {"id": "medium"}, {"id": "xhigh"}]},
                        "input_modalities": ["text", "image"],
                    },
                    {
                        "id": "deepseek-v4-pro-0813",
                        "name": "DeepSeek V4 Pro 0813",
                        "reasoning": {"efforts": [{"id": "low"}, {"id": "high"}, {"id": "max"}]},
                    },
                    {
                        "id": "qwen4-max",
                        "name": "Qwen4 Max",
                        "reasoning": {"efforts": [{"id": "low"}, {"id": "high"}, {"id": "xhigh"}]},
                    },
                ],
            },
        ],
        "failures": [{"id": "broken", "name": "Broken", "message": "timeout"}],
    }


class CatalogTests(unittest.TestCase):
    def test_normalize_skips_empty_groups_and_keeps_metadata(self) -> None:
        catalog = lexi_models.normalize_probe_result(sample_payload(), detected_at="2026-12-27T01:00:00")
        self.assertEqual(catalog["detected_at"], "2026-12-27T01:00:00")
        self.assertEqual([g["id"] for g in catalog["groups"]], ["deepseek-account", "qwen-token-plan-individual-cn"])
        self.assertEqual(catalog["failures"][0]["id"], "broken")
        options = lexi_models.catalog_options(catalog)
        flash = lexi_models.find_option(catalog, "deepseek-account", "deepseek-flash")
        self.assertIsNotNone(flash)
        self.assertEqual(flash.source_label, "DeepSeek 账号")
        self.assertEqual(flash.default_effort, "high")
        self.assertIn("image", flash.input_modalities)
        self.assertEqual(flash.context_window, 1048576)
        self.assertEqual(len(options), 6)

    def test_cache_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            vault = Path(td)
            catalog = lexi_models.normalize_probe_result(sample_payload())
            lexi_models.save_catalog(vault, catalog)
            self.assertEqual(lexi_models.load_catalog(vault), catalog)
            self.assertEqual(lexi_models.load_catalog(Path(td) / "missing"), None)

    def test_default_effort_fallbacks(self) -> None:
        catalog = lexi_models.normalize_probe_result(sample_payload())
        qwen = lexi_models.find_option(catalog, "qwen-token-plan-individual-cn", "qwen3.8-flash")
        self.assertEqual(lexi_models.default_effort_for(qwen), "medium")
        token_deepseek = lexi_models.find_option(catalog, "qwen-token-plan-individual-cn", "deepseek-v4.1-flash")
        self.assertEqual(lexi_models.default_effort_for(token_deepseek), "high")
        account = lexi_models.find_option(catalog, "deepseek-account", "deepseek-flash")
        self.assertEqual(lexi_models.default_effort_for(account), "high")

    def test_error_summary_keeps_real_error_not_node_version(self) -> None:
        stderr = "node:internal/modules/cjs/loader:1575\n  throw err;\n  ^\nError: Cannot find module '@deepseek-ai/missing'\n    at Module._resolveFilename (node:internal/modules/cjs/loader:1575:15)\nNode.js v24.22.3\n"
        summary = lexi_models.summarize_dsh_error("", stderr)
        self.assertIn("Cannot find module", summary)
        self.assertNotIn("Node.js v", summary)
        self.assertNotIn("at Module._resolveFilename", summary)

    def test_probe_source_waits_for_stable_model_catalog(self) -> None:
        source = lexi_models.PROBE_PLUGIN_SOURCE
        self.assertIn("stableScans", source)
        self.assertIn("groups.length > 0", source)
        self.assertIn("listModels", source)


class PersistenceTests(unittest.TestCase):
    def test_selection_round_trip_preserves_other_config(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            vault = Path(td)
            lexi_models.save_config(vault, {"dsh_profile": "headless", "other": 1})
            catalog = lexi_models.normalize_probe_result(sample_payload())
            option = lexi_models.find_option(catalog, "qwen-token-plan-individual-cn", "deepseek-v4.1-flash")
            selection = lexi_models.selection_for(option)
            self.assertEqual(selection.effort, "high")
            lexi_models.save_model_selection(vault, selection)
            loaded = lexi_models.load_model_selection(vault)
            self.assertEqual(loaded.provider, option.provider)
            self.assertEqual(loaded.model, option.model)
            self.assertEqual(loaded.effort, "high")
            self.assertEqual(loaded.display_label, "DeepSeek V4.1 Flash High")
            self.assertEqual(lexi_models.load_config(vault)["dsh_profile"], "headless")
            self.assertNotIn("apiKey", json.dumps(lexi_models.load_config(vault)))

    def test_selection_not_found_when_catalog_changes(self) -> None:
        catalog = lexi_models.normalize_probe_result(sample_payload())
        missing = lexi_models.ModelSelection("gone", "Gone", "old-model", "Old")
        self.assertIsNone(lexi_models.option_for_selection(catalog, missing))

    def test_clear_selection(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            catalog = lexi_models.normalize_probe_result(sample_payload())
            option = lexi_models.catalog_options(catalog)[0]
            vault = Path(td)
            lexi_models.save_model_selection(vault, lexi_models.selection_for(option))
            lexi_models.clear_model_selection(vault)
            self.assertIsNone(lexi_models.load_model_selection(vault))


class RecommendationTests(unittest.TestCase):
    def test_light_recommends_fast_model(self) -> None:
        catalog = lexi_models.normalize_probe_result(sample_payload())
        assessment = lexi_models.assess_sources([], lint_errors=False)
        self.assertEqual(assessment.level, "none")
        rec = lexi_models.recommend_model(catalog, assessment)
        self.assertIsNotNone(rec)
        self.assertIn("flash", rec.option.name.lower())
        self.assertIn("推荐", rec.reason)
        self.assertEqual(rec.option.model, "deepseek-flash")

    def test_light_source_without_lint_errors(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "note.md"
            path.write_text("藏" * 1000, encoding="utf-8")
            assessment = lexi_models.assess_sources([path])
            self.assertEqual(assessment.level, "light")
            self.assertIn("1,000", assessment.summary)
            catalog = lexi_models.normalize_probe_result(sample_payload())
            rec = lexi_models.recommend_model(catalog, assessment)
            self.assertIsNotNone(rec)
            self.assertLessEqual(rec.cost, 1)
            self.assertIn("Flash", rec.reason)

    def test_heavy_recommends_pro_model(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            files = []
            for index in range(10):
                path = Path(td) / f"long-{index}.md"
                path.write_text("内容" * 10000, encoding="utf-8")
                files.append(path)
            assessment = lexi_models.assess_sources(files)
            self.assertEqual(assessment.level, "heavy")
            self.assertTrue(assessment.lint_errors is False)
            catalog = lexi_models.normalize_probe_result(sample_payload())
            rec = lexi_models.recommend_model(catalog, assessment)
            self.assertIsNotNone(rec)
            self.assertIn("Pro", rec.option.name)
            self.assertIn("繁重", rec.reason)

    def test_image_task_prefers_vision_model(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            image = Path(td) / "scan.png"
            image.write_bytes(b"x" * 20)
            assessment = lexi_models.assess_sources([image])
            self.assertGreater(assessment.image_count, 0)
            catalog = lexi_models.normalize_probe_result(sample_payload())
            rec = lexi_models.recommend_model(catalog, assessment)
            self.assertIn("image", rec.option.input_modalities)

    def test_adaptation_prompt_only_added_to_non_deepseek(self) -> None:
        catalog = lexi_models.normalize_probe_result(sample_payload())
        deepseek = lexi_models.find_option(catalog, "deepseek-account", "deepseek-flash")
        qwen = lexi_models.find_option(catalog, "qwen-token-plan-individual-cn", "qwen3.8-flash")
        self.assertEqual(lexi_models.adaptation_prompt(deepseek), "")
        prompt = lexi_models.adaptation_prompt(qwen)
        self.assertIn("模型适配检查", prompt)
        self.assertIn("frontmatter", prompt)


if __name__ == "__main__":
    unittest.main()
