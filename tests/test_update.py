from __future__ import annotations

import hashlib
import sys
import tempfile
import unittest
import urllib.request
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "payload" / "tools"))

import lexi_update  # noqa: E402


def release_payload(version: str = "9.9.9", digest: str | None = "a" * 64) -> dict:
    asset = {
        "name": f"llmwiki-mvp-{version}.zip",
        "browser_download_url": f"https://example.invalid/llmwiki-mvp-{version}.zip",
        "size": 12345,
    }
    if digest is not None:
        asset["digest"] = "sha256:" + digest
    return {
        "tag_name": "v" + version,
        "draft": False,
        "prerelease": False,
        "html_url": f"https://example.invalid/releases/tag/v{version}",
        "body": "release notes",
        "assets": [asset],
    }


def make_release_zip(path: Path, version: str = "9.9.9") -> None:
    files = {
        "llmwiki-mvp/VERSION": version + "\n",
        "llmwiki-mvp/README.md": "this file is not part of tools\n",
        "llmwiki-mvp/payload/tools/lexi_update.py": f'APP_VERSION = "{version}"\n',
        "llmwiki-mvp/payload/tools/dsh_wiki_button.py": "# new lexi\n",
        "llmwiki-mvp/payload/tools/dsh_compat.py": "COMPAT_VERSION = '2'\n",
        "llmwiki-mvp/payload/tools/doctor.py": f'DOCTOR_VERSION = "{version}"\n',
        "llmwiki-mvp/payload/tools/lexi_jobs.py": "JOB_STATE_VERSION = 1\n",
        "llmwiki-mvp/payload/tools/lexi_models.py": "MODEL_CACHE_FILE = 'lexi_models.json'\n",
        "llmwiki-mvp/payload/tools/lexi_retry.py": "def classify_error(text):\n    return 'fatal'\n",
        "llmwiki-mvp/payload/tools/lexi_graph.py": "def build_map(before, after, *, job_id=''):\n    return {}\n",
        "llmwiki-mvp/payload/tools/lexi_ui.py": "# new page ui\n",
        "llmwiki-mvp/payload/tools/lexi_admin.py": "def is_admin():\n    return True\n",
        "llmwiki-mvp/payload/tools/lexi_instance.py": "def acquire_single_instance(vault):\n    return True\n",
        "llmwiki-mvp/payload/tools/lexi_batches.py": "BATCH_MAX_SOURCES = 2\n",
        "llmwiki-mvp/payload/tools/lexi_sources.py": "def prepare_sources(vault, paths):\n    return None\n",
        "llmwiki-mvp/payload/tools/lexi_platform.py": "PLATFORM = 'test'\n",
        "llmwiki-mvp/payload/tools/assets/new.txt": "new asset\n",
    }
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, text in files.items():
            archive.writestr(name, text)


def make_old_vault(vault: Path) -> None:
    tools = vault / "tools"
    (tools / "assets").mkdir(parents=True)
    (vault / ".llmwiki").mkdir(parents=True)
    (tools / "lexi_update.py").write_text('APP_VERSION = "0.3.0"\n', encoding="utf-8")
    (tools / "dsh_wiki_button.py").write_text("# old lexi\n", encoding="utf-8")
    (tools / "dsh_compat.py").write_text("COMPAT_VERSION = '2'\n", encoding="utf-8")
    (tools / "doctor.py").write_text('DOCTOR_VERSION = "0.3.0"\n', encoding="utf-8")
    (tools / "lexi_jobs.py").write_text("JOB_STATE_VERSION = 1\n", encoding="utf-8")
    (tools / "assets" / "old.txt").write_text("old asset\n", encoding="utf-8")
    (tools / "custom_note.txt").write_text("keep me\n", encoding="utf-8")


class UpdateMetadataTests(unittest.TestCase):
    def test_version_tuple(self) -> None:
        self.assertGreater(
            lexi_update._version_tuple("v0.3.1"), lexi_update._version_tuple("0.3.0")
        )

    def test_new_release_is_selected(self) -> None:
        with mock.patch.object(
            lexi_update, "_http_json", return_value=release_payload()
        ) as request:
            info = lexi_update.check_for_update("0.3.0")
        self.assertIsNotNone(info)
        assert info is not None
        self.assertEqual(info.version, "9.9.9")
        self.assertEqual(info.asset_name, "llmwiki-mvp-9.9.9.zip")
        self.assertEqual(info.digest, "a" * 64)
        request.assert_called_once()

    def test_same_version_is_up_to_date(self) -> None:
        with mock.patch.object(
            lexi_update, "_http_json", return_value=release_payload("1.0.0")
        ):
            self.assertIsNone(lexi_update.check_for_update("1.0.0"))

    def test_missing_digest_is_rejected(self) -> None:
        with mock.patch.object(
            lexi_update, "_http_json", return_value=release_payload(digest=None)
        ):
            with self.assertRaises(lexi_update.UpdateError):
                lexi_update.check_for_update("0.3.0")

    def test_download_verifies_digest(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source.bin"
            source.write_bytes(b"tiny update zip payload")
            good = lexi_update.UpdateInfo(
                version="9.9.9",
                tag="v9.9.9",
                asset_name="llmwiki-mvp-9.9.9.zip",
                download_url=source.as_uri(),
                digest=hashlib.sha256(source.read_bytes()).hexdigest(),
                size=source.stat().st_size,
                release_url="https://example.invalid/release",
            )
            downloaded = lexi_update.download_update(good, root / "download")
            self.assertEqual(downloaded.read_bytes(), source.read_bytes())
            bad = lexi_update.UpdateInfo(**{**good.__dict__, "digest": "0" * 64})
            with self.assertRaises(lexi_update.UpdateError):
                lexi_update.download_update(bad, root / "bad")

    def test_download_retries_after_transient_reset(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source.bin"
            source.write_bytes(b"tiny update zip payload")
            good = lexi_update.UpdateInfo(
                version="9.9.9",
                tag="v9.9.9",
                asset_name="llmwiki-mvp-9.9.9.zip",
                download_url=source.as_uri(),
                digest=hashlib.sha256(source.read_bytes()).hexdigest(),
                size=source.stat().st_size,
                release_url="https://example.invalid/release",
            )
            real_urlopen = urllib.request.urlopen
            calls = {"count": 0}

            def flaky_urlopen(*args, **kwargs):
                calls["count"] += 1
                if calls["count"] == 1:
                    raise ConnectionResetError(10054, "simulated reset")
                return real_urlopen(*args, **kwargs)

            with mock.patch.object(
                lexi_update.urllib.request, "urlopen", side_effect=flaky_urlopen
            ), mock.patch.object(lexi_update.time, "sleep"):
                downloaded = lexi_update.download_update(good, root / "download")
            self.assertEqual(calls["count"], 2)
            self.assertEqual(downloaded.read_bytes(), source.read_bytes())


class ApplyUpdateTests(unittest.TestCase):
    def test_extract_and_apply_update(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            vault = root / "vault"
            make_old_vault(vault)
            archive_path = root / "release.zip"
            make_release_zip(archive_path)
            staged, version = lexi_update.extract_update_zip(
                archive_path, root / "stage", expected_version="9.9.9"
            )
            self.assertEqual(version, "9.9.9")
            self.assertFalse((staged / "README.md").exists())
            result = lexi_update.apply_staged_tools(
                vault, staged, version, previous_version="0.3.0"
            )
            self.assertEqual(
                (vault / "tools" / "dsh_wiki_button.py").read_text(encoding="utf-8"),
                "# new lexi\n",
            )
            self.assertEqual(
                (vault / "tools" / "custom_note.txt").read_text(encoding="utf-8"),
                "keep me\n",
            )
            self.assertTrue((vault / "tools" / "assets" / "new.txt").is_file())
            self.assertIn('APP_VERSION = "9.9.9"', (vault / "tools" / "lexi_update.py").read_text(encoding="utf-8"))
            backup = Path(result["backup"]) / "tools"
            self.assertIn('APP_VERSION = "0.3.0"', (backup / "lexi_update.py").read_text(encoding="utf-8"))
            state = (vault / ".llmwiki" / "lexi_update_state.json").read_text(encoding="utf-8")
            self.assertIn('"version": "9.9.9"', state)
            self.assertIn('"previous_version": "0.3.0"', state)

    def test_failure_rolls_back_tools(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            vault = root / "vault"
            make_old_vault(vault)
            archive_path = root / "release.zip"
            make_release_zip(archive_path)
            staged, version = lexi_update.extract_update_zip(
                archive_path, root / "stage", expected_version="9.9.9"
            )
            with mock.patch.object(
                lexi_update.os, "replace", side_effect=OSError("simulated failure")
            ):
                with self.assertRaises(lexi_update.UpdateError):
                    lexi_update.apply_staged_tools(vault, staged, version)
            self.assertEqual(
                (vault / "tools" / "dsh_wiki_button.py").read_text(encoding="utf-8"),
                "# old lexi\n",
            )
            self.assertFalse((vault / "tools" / "assets" / "new.txt").exists())
            self.assertFalse((vault / ".llmwiki" / "lexi_update_state.json").exists())

    def test_version_mismatch_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive_path = root / "release.zip"
            make_release_zip(archive_path)
            with self.assertRaises(lexi_update.UpdateError):
                lexi_update.extract_update_zip(
                    archive_path, root / "stage", expected_version="1.0.0"
                )


if __name__ == "__main__":
    unittest.main()
