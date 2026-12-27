from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "payload" / "tools"))

import lexi_admin  # noqa: E402


class AdminTests(unittest.TestCase):
    def test_is_admin_returns_boolean(self) -> None:
        self.assertIsInstance(lexi_admin.is_admin(), bool)

    def test_elevation_command_uses_absolute_script_and_working_dir(self) -> None:
        fake = ROOT / "payload" / "tools" / "dsh_wiki_button.py"
        exe, arguments, working_dir = lexi_admin.build_elevation_command(
            script_path=fake,
            python_executable=Path(sys.executable),
            extra_args=["--flag", "a b"],
        )
        self.assertEqual(Path(exe), Path(sys.executable).resolve())
        self.assertIn(str(fake.resolve()), arguments)
        self.assertEqual(working_dir, str(ROOT / "payload"))
        self.assertEqual(
            arguments, subprocess.list2cmdline([str(fake.resolve()), "--flag", "a b"])
        )

    def test_elevation_can_target_pythonw(self) -> None:
        fake = ROOT / "payload" / "tools" / "dsh_wiki_button.py"
        exe, arguments, _ = lexi_admin.build_elevation_command(
            script_path=fake,
            python_executable=Path(r"C:\project\.llmwiki\venv\Scripts\pythonw.exe"),
        )
        self.assertTrue(exe.endswith("pythonw.exe"))
        self.assertIn("dsh_wiki_button.py", arguments)

    def test_request_text_explains_permission_need_and_preservation(self) -> None:
        text = lexi_admin.request_text()
        self.assertIn("管理员", text)
        self.assertIn("API key", text)
        self.assertIn("不会更改", text)

    def test_recognizes_api_key_authentication_failure(self) -> None:
        self.assertTrue(
            lexi_admin.looks_like_auth_failure(
                "dsh: AUTH: Authentication Fails, Your api key: ****7ee0 is invalid"
            )
        )
        self.assertTrue(lexi_admin.looks_like_auth_failure("HTTP 401 invalid_api_key"))
        self.assertFalse(lexi_admin.looks_like_auth_failure("lint error missing-frontmatter"))


if __name__ == "__main__":
    unittest.main()
