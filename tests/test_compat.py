from __future__ import annotations

import sys
import json
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "payload" / "tools"))

import dsh_compat  # noqa: E402
import doctor as lexi_doctor  # noqa: E402
import lexi_update  # noqa: E402


DISABLED_AUTH_DUMP = """\
- id: authorization
  name: '@deepseek-ai/dsh-authorization'
  disabled: true
- id: deepseek-account
  name: '@deepseek-ai/dsh-deepseek-account'
  disabled: true
- id: deepseek-auth
  name: '@deepseek-ai/dsh-deepseek-auth'
- id: credentials
  name: '@deepseek-ai/dsh-credentials-local'
  disabled: true
- id: llm-pi-ai
  name: '@deepseek-ai/dsh-llm-pi-ai'
- id: llm-retry
  name: '@deepseek-ai/dsh-llm-retry'
"""

ENABLED_AUTH_DUMP = """\
- id: authorization
  name: '@deepseek-ai/dsh-authorization'
- id: deepseek-account
  name: '@deepseek-ai/dsh-deepseek-account'
- id: credentials
  name: '@deepseek-ai/dsh-credentials-local'
"""

DESKTOP_PATCH = """\
# desktop profile patch
- id: agent-default-model
  name: "@deepseek-ai/dsh-agent-default-model"
  config:
    provider: qwen-token-plan-cn
    model: qwen-test-model
    reasoningEffort: high
- id: ui-settings
  config:
    enabled: true
- id: llm-pi-ai
  name: '@deepseek-ai/dsh-llm-pi-ai'
  disabled: true
  config:
    providers:
      qwen-token-plan-cn:
        apiKeyEnv: QWEN_TOKEN_PLAN_CN_API_KEY
      my-custom:
        apiKeyEnv: MY_CUSTOM_API_KEY
        api: openai-completions
        baseURL: http://127.0.0.1:9/v1
        models:
          - id: my-model
            name: My Model
- id: llm-deepseek
  config:
    apiKeyEnv: CUSTOM_DEEPSEEK_KEY
- id: llm-pi-ai-team-gateway
  name: '@deepseek-ai/dsh-llm-pi-ai/provider'
  config:
    provider: team-gateway
    api: openai-completions
    baseURL: http://127.0.0.1:9/v1
    models:
      - id: team-model
- id: some-ui-plugin
  config:
    item: value
"""


class CompatibilityOverlayTests(unittest.TestCase):
    def test_detects_only_disabled_auth_plugins(self) -> None:
        self.assertEqual(
            set(dsh_compat.disabled_auth_ids(DISABLED_AUTH_DUMP)),
            {"authorization", "deepseek-account", "credentials"},
        )
        self.assertEqual(dsh_compat.disabled_auth_ids(ENABLED_AUTH_DUMP), [])

    def test_auth_overlay_restores_disabled_rows(self) -> None:
        overlay = dsh_compat.auth_overlay_text(DISABLED_AUTH_DUMP)
        for entry_id in ("authorization", "deepseek-account", "credentials"):
            self.assertIn(f"- id: {entry_id}\n  disabled: false", overlay)
        self.assertNotIn("- id: deepseek-auth\n  disabled: false", overlay)

    def test_no_overlay_for_old_dsh_composition(self) -> None:
        self.assertEqual(dsh_compat.auth_overlay_text(ENABLED_AUTH_DUMP), "")
        self.assertEqual(dsh_compat.compat_overlay_text(ENABLED_AUTH_DUMP, ""), "")

    def test_provider_inheritance_includes_routes_but_not_ui(self) -> None:
        ids = dsh_compat.inherited_entry_ids(DESKTOP_PATCH, DISABLED_AUTH_DUMP)
        self.assertEqual(
            ids,
            [
                "agent-default-model",
                "llm-pi-ai",
                "llm-deepseek",
                "llm-pi-ai-team-gateway",
            ],
        )
        overlay = dsh_compat.compat_overlay_text(DISABLED_AUTH_DUMP, DESKTOP_PATCH)
        self.assertIn("provider: qwen-token-plan-cn", overlay)
        self.assertIn("qwen-token-plan-cn:\n        apiKeyEnv: QWEN_TOKEN_PLAN_CN_API_KEY", overlay)
        self.assertIn("baseURL: http://127.0.0.1:9/v1", overlay)
        self.assertIn("id: llm-deepseek", overlay)
        self.assertNotIn("ui-settings", overlay)
        self.assertNotIn("some-ui-plugin", overlay)
        # The desktop disabled flag must not disable the inherited pi-ai adapter.
        self.assertNotIn("\n  disabled: true", overlay)

    def test_provider_inheritance_without_desktop_patch_is_empty(self) -> None:
        self.assertEqual(
            dsh_compat.provider_inheritance_overlay_text("", DISABLED_AUTH_DUMP), ""
        )

    def test_model_override_replaces_desktop_default_but_keeps_providers(self) -> None:
        overlay = dsh_compat.compat_overlay_text(
            DISABLED_AUTH_DUMP,
            DESKTOP_PATCH,
            model_override={
                "provider": "qwen-token-plan-individual-cn",
                "model": "qwen3.8-flash",
                "reasoningEffort": "medium",
            },
        )
        self.assertIn('provider: "qwen-token-plan-individual-cn"', overlay)
        self.assertIn('model: "qwen3.8-flash"', overlay)
        self.assertIn('reasoningEffort: "medium"', overlay)
        self.assertNotIn("provider: qwen-token-plan-cn", overlay)
        self.assertIn("my-custom", overlay)
        self.assertEqual(overlay.count("- id: agent-default-model"), 1)

    def test_model_override_without_desktop_patch_still_works(self) -> None:
        overlay = dsh_compat.compat_overlay_text(
            DISABLED_AUTH_DUMP,
            "",
            model_override={"provider": "deepseek-account", "model": "deepseek-flash"},
        )
        self.assertIn("- id: agent-default-model", overlay)
        self.assertIn('provider: "deepseek-account"', overlay)
        self.assertIn('model: "deepseek-flash"', overlay)
        self.assertNotIn("reasoningEffort", overlay)

    def test_model_override_rejects_newlines(self) -> None:
        overlay = dsh_compat.compat_overlay_text(
            DISABLED_AUTH_DUMP,
            DESKTOP_PATCH,
            model_override={"provider": "bad\nvalue", "model": "m"},
        )
        # Invalid override is ignored, desktop default still inherited.
        self.assertIn("provider: qwen-token-plan-cn", overlay)
        self.assertNotIn("bad", overlay)

    def test_no_adapter_error_explains_provider_config_inheritance(self) -> None:
        hint = dsh_compat.explain_headless_error(
            'dsh: NO_ADAPTER: no adapter registered for provider "qwen-token-plan-cn"'
        )
        self.assertIn("provider", hint)
        self.assertIn("llm-pi-ai", hint)

    def test_doctor_understands_compat_versions(self) -> None:
        self.assertEqual(lexi_doctor.lexi_compat_version(ROOT / "payload"), 2)

    def test_doctor_reads_model_selection_without_profile_field(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            vault = Path(temporary)
            (vault / ".llmwiki").mkdir()
            (vault / ".llmwiki" / "lexi_config.json").write_text(
                json.dumps(
                    {
                        "model_selection": {
                            "provider": "qwen-token-plan-individual-cn",
                            "model": "deepseek-v4.1-flash",
                            "reasoning_effort": "high",
                            "name": "DeepSeek V4.1 Flash",
                        }
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            profile, exists, valid = lexi_doctor.read_profile_name(vault)
            self.assertEqual(profile, "headless")
            self.assertTrue(exists)
            self.assertTrue(valid)
            selection = lexi_doctor.read_lexi_model_selection(vault)
            self.assertEqual(selection["provider"], "qwen-token-plan-individual-cn")
            self.assertEqual(selection["model"], "deepseek-v4.1-flash")
            self.assertEqual(selection["reasoningEffort"], "high")


class VersionSyncTests(unittest.TestCase):
    def test_package_versions_are_synchronized(self) -> None:
        version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
        self.assertEqual(version, lexi_update.APP_VERSION)
        self.assertEqual(version, lexi_doctor.DOCTOR_VERSION)
        self.assertIn(f'VERSION = "{version}"', (ROOT / "bootstrap.py").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
