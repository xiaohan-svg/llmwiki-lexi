#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Lexi 自更新：检查 GitHub 最新 Release，校验 SHA-256，然后只更新 tools/ 代码。

更新原则：
- 只替换库内 `tools/` 下的运行代码和资源；
- 不碰 `sources/`、`wiki/`、`.obsidian/`、prompts、templates、AGENTS.md 和个人状态；
- 更新前把旧的 `tools/` 备份到 `.llmwiki/update-backups/<时间>/`；
- 下载后校验 GitHub Release 公布的 SHA-256；
- 复制失败或语法检查失败时从备份回滚；
- 下一次启动 Lexi 时生效。

也可独立运行：

    python tools/lexi_update.py --check
    python tools/lexi_update.py --apply
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath

APP_VERSION = "0.6.3"
REPOSITORY = "xiaohan-svg/llmwiki-lexi"
RELEASES_API_URL = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
RELEASES_PAGE_URL = f"https://github.com/{REPOSITORY}/releases"
USER_AGENT = "llm-wiki-lexi-updater"
MAX_DOWNLOAD_BYTES = 64 * 1024 * 1024
MAX_EXTRACT_BYTES = 128 * 1024 * 1024


class UpdateError(RuntimeError):
    """可以直接显示给用户的更新错误。"""


@dataclass(frozen=True)
class UpdateInfo:
    version: str
    tag: str
    asset_name: str
    download_url: str
    digest: str
    size: int
    release_url: str
    notes: str = ""


def _version_tuple(value: str) -> tuple[int, int, int]:
    match = re.match(r"^v?(\d+)\.(\d+)\.(\d+)(?:[-+].*)?$", value.strip())
    if not match:
        raise UpdateError(f"无法识别的版本号：{value}")
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


def _http_json(url: str, timeout: int = 20) -> dict:
    raw = b""
    last_error: Exception | None = None
    for attempt in range(3):
        request = urllib.request.Request(
            url,
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": USER_AGENT,
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                raw = response.read(5 * 1024 * 1024)
            break
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise UpdateError("GitHub 上还没有可用的 Release。") from exc
            if exc.code in (403, 429):
                raise UpdateError("GitHub API 暂时被限流，请稍后再试。") from exc
            if exc.code < 500:
                raise UpdateError(f"GitHub API 返回 HTTP {exc.code}。") from exc
            last_error = exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = exc
        if attempt < 2:
            time.sleep(1.5 * (attempt + 1))
    else:
        raise UpdateError(f"无法连接 GitHub（已重试 3 次）：{last_error}") from last_error
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise UpdateError("GitHub 返回的内容不是有效 JSON。") from exc
    if not isinstance(data, dict):
        raise UpdateError("GitHub 返回了意外的 Release 数据。")
    return data


def check_for_update(
    current_version: str = APP_VERSION, timeout: int = 20
) -> UpdateInfo | None:
    """返回可用的新版本；是最新版时返回 None。"""
    data = _http_json(RELEASES_API_URL, timeout=timeout)
    if data.get("draft") or data.get("prerelease"):
        return None
    tag = str(data.get("tag_name") or "").strip()
    version = tag[1:] if tag.lower().startswith("v") else tag
    if not version:
        raise UpdateError("最新 Release 缺少版本号。")
    try:
        if _version_tuple(version) <= _version_tuple(current_version):
            return None
    except UpdateError as exc:
        raise UpdateError(f"无法比较版本：{exc}") from exc

    assets = data.get("assets")
    if not isinstance(assets, list):
        assets = []
    zip_assets = [
        asset
        for asset in assets
        if isinstance(asset, dict)
        and isinstance(asset.get("name"), str)
        and asset["name"].startswith("llmwiki-mvp-")
        and asset["name"].endswith(".zip")
    ]
    expected_name = f"llmwiki-mvp-{version}.zip"
    asset = next((a for a in zip_assets if a["name"] == expected_name), None)
    if asset is None and zip_assets:
        asset = zip_assets[0]
    if asset is None:
        raise UpdateError("最新 Release 没有 llmwiki-mvp-*.zip 安装包。")
    download_url = str(asset.get("browser_download_url") or "").strip()
    if not download_url:
        raise UpdateError("最新 Release 的资源缺少下载地址。")

    digest_raw = str(asset.get("digest") or "").strip().lower()
    if digest_raw.startswith("sha256:"):
        digest_raw = digest_raw[7:]
    if not re.fullmatch(r"[0-9a-f]{64}", digest_raw):
        raise UpdateError(
            "最新 Release 缺少可用的 SHA-256 摘要，已取消自动更新。"
            f"请前往 {RELEASES_PAGE_URL} 手动下载。"
        )
    try:
        size = int(asset.get("size") or 0)
    except (TypeError, ValueError):
        size = 0
    if size > MAX_DOWNLOAD_BYTES:
        raise UpdateError("更新包异常过大，已取消自动更新。")
    return UpdateInfo(
        version=version,
        tag=tag,
        asset_name=str(asset["name"]),
        download_url=download_url,
        digest=digest_raw,
        size=size,
        release_url=str(data.get("html_url") or RELEASES_PAGE_URL),
        notes=str(data.get("body") or ""),
    )


def download_update(
    info: UpdateInfo,
    destination: Path,
    progress=None,
) -> Path:
    """下载并校验 Release 的 zip，返回本地路径。"""
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    target = destination / info.asset_name
    partial = target.with_name(target.name + ".part")
    digest = hashlib.sha256()
    received = 0
    last_error: Exception | None = None
    for attempt in range(3):
        digest = hashlib.sha256()
        received = 0
        request = urllib.request.Request(
            info.download_url,
            headers={"User-Agent": USER_AGENT},
        )
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                total_header = response.headers.get("Content-Length")
                try:
                    total = int(total_header) if total_header else info.size
                except (TypeError, ValueError):
                    total = info.size
                if total and total > MAX_DOWNLOAD_BYTES:
                    raise UpdateError("更新包下载大小超过限制，已取消。")
                with partial.open("wb") as handle:
                    while True:
                        chunk = response.read(64 * 1024)
                        if not chunk:
                            break
                        received += len(chunk)
                        if received > MAX_DOWNLOAD_BYTES:
                            raise UpdateError("更新包超过大小限制，已取消。")
                        handle.write(chunk)
                        digest.update(chunk)
                        if progress and total:
                            progress(min(100, int(received * 100 / total)))
            break
        except UpdateError:
            try:
                partial.unlink(missing_ok=True)
            except OSError:
                pass
            raise
        except urllib.error.HTTPError as exc:
            try:
                partial.unlink(missing_ok=True)
            except OSError:
                pass
            if exc.code in (403, 429):
                raise UpdateError("下载更新包被限流，请稍后再试。") from exc
            if exc.code < 500:
                raise UpdateError(f"下载更新包失败：HTTP {exc.code}。") from exc
            last_error = exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            try:
                partial.unlink(missing_ok=True)
            except OSError:
                pass
            last_error = exc
        if attempt < 2:
            time.sleep(1.5 * (attempt + 1))
    else:
        raise UpdateError(f"下载更新包失败（已重试 3 次）：{last_error}") from last_error
    actual = digest.hexdigest()
    if actual != info.digest:
        try:
            partial.unlink(missing_ok=True)
        except OSError:
            pass
        raise UpdateError("更新包 SHA-256 校验失败，已取消更新并保留当前版本。")
    if received == 0:
        raise UpdateError("更新包为空，已取消更新。")
    os.replace(partial, target)
    return target


def extract_update_zip(
    zip_path: Path,
    staging_root: Path,
    expected_version: str | None = None,
) -> tuple[Path, str]:
    """只解出 zip 里的 `.../payload/tools/`；验证版本和路径边界。"""
    staging_root = Path(staging_root)
    if staging_root.exists():
        shutil.rmtree(staging_root)
    staging_root.mkdir(parents=True, exist_ok=True)
    version: str | None = None
    total_size = 0
    copied = 0
    try:
        with zipfile.ZipFile(zip_path) as archive:
            for member in archive.infolist():
                name = member.filename
                if not name or name.startswith("/") or "\\" in name:
                    if name:
                        raise UpdateError("更新包包含不安全的路径，已取消。")
                    continue
                parts = PurePosixPath(name).parts
                if ".." in parts:
                    raise UpdateError("更新包包含不安全的路径，已取消。")
                if len(parts) == 2 and parts[1] == "VERSION" and not member.is_dir():
                    version = archive.read(member).decode("utf-8-sig").strip()
                try:
                    payload_index = parts.index("payload")
                except ValueError:
                    continue
                if (
                    len(parts) < payload_index + 3
                    or parts[payload_index + 1] != "tools"
                ):
                    continue
                relative = Path(*parts[payload_index + 2 :])
                if relative.is_absolute() or ".." in relative.parts:
                    raise UpdateError("更新包包含不安全的路径，已取消。")
                destination = staging_root / relative
                if member.is_dir():
                    destination.mkdir(parents=True, exist_ok=True)
                    continue
                total_size += member.file_size
                if total_size > MAX_EXTRACT_BYTES:
                    raise UpdateError("更新包解压后过大，已取消。")
                destination.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(member) as source, destination.open("wb") as output:
                    shutil.copyfileobj(source, output)
                copied += 1
    except zipfile.BadZipFile as exc:
        raise UpdateError("更新包不是有效的 zip 文件。") from exc
    if not version:
        raise UpdateError("更新包缺少 VERSION 文件，已取消。")
    if expected_version and version != expected_version:
        raise UpdateError("更新包版本与 Release 不一致，已取消。")
    required = (
        "lexi_update.py",
        "dsh_wiki_button.py",
        "dsh_compat.py",
        "doctor.py",
        "lexi_jobs.py",
        "lexi_models.py",
        "lexi_retry.py",
        "lexi_graph.py",
        "lexi_ui.py",
        "lexi_admin.py",
        "lexi_instance.py",
        "lexi_batches.py",
        "lexi_sources.py",
        "lexi_platform.py",
    )
    missing = [name for name in required if not (staging_root / name).is_file()]
    if missing or copied == 0:
        raise UpdateError("更新包不完整，缺少：" + "、".join(missing or ["tools"]))
    return staging_root, version


def _check_staged_python(staging_root: Path) -> None:
    for source in staging_root.rglob("*.py"):
        try:
            compile(source.read_text(encoding="utf-8-sig"), str(source), "exec")
        except (OSError, UnicodeError, SyntaxError) as exc:
            raise UpdateError(f"更新包中的 {source.name} 无法通过语法检查，已取消：{exc}") from exc


def apply_staged_tools(
    vault: Path,
    staging_root: Path,
    version: str,
    previous_version: str = APP_VERSION,
) -> dict:
    """备份并替换 tools/；失败时回滚。返回更新结果字典。"""
    vault = Path(vault).resolve()
    staging_root = Path(staging_root)
    tools_dir = vault / "tools"
    if not tools_dir.is_dir():
        raise UpdateError(f"找不到库的 tools 目录：{tools_dir}")
    _check_staged_python(staging_root)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup_parent = vault / ".llmwiki" / "update-backups" / stamp
    suffix = 1
    while backup_parent.exists():
        backup_parent = vault / ".llmwiki" / "update-backups" / f"{stamp}-{suffix}"
        suffix += 1
    backup_tools = backup_parent / "tools"
    try:
        backup_tools.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(tools_dir, backup_tools)
    except OSError as exc:
        raise UpdateError(f"创建更新备份失败，未修改当前文件：{exc}") from exc

    try:
        for source in staging_root.rglob("*"):
            if not source.is_file():
                continue
            relative = source.relative_to(staging_root)
            if "__pycache__" in relative.parts or source.suffix == ".pyc":
                continue
            destination = tools_dir / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            temporary = destination.with_name(destination.name + ".update-new")
            shutil.copy2(source, temporary)
            os.replace(temporary, destination)
        # 确认新代码确实写入，并让下一次启动读到新的版本号。
        version_file = tools_dir / "lexi_update.py"
        if f'APP_VERSION = "{version}"' not in version_file.read_text(encoding="utf-8-sig"):
            raise UpdateError("更新后的 tools 版本校验失败，正在回滚。")
    except Exception as exc:
        try:
            shutil.rmtree(tools_dir)
            shutil.copytree(backup_tools, tools_dir)
        except OSError as rollback_error:
            raise UpdateError(
                f"更新失败，且自动回滚失败：{exc}；备份位于 {backup_parent}；回滚错误：{rollback_error}"
            ) from exc
        if isinstance(exc, UpdateError):
            raise
        raise UpdateError(f"更新复制失败，已从备份回滚：{exc}") from exc

    state = {
        "version": version,
        "previous_version": previous_version,
        "updated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "backup": str(backup_parent),
    }
    try:
        state_path = vault / ".llmwiki" / "lexi_update_state.json"
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(
            json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    except OSError:
        pass
    return state


def perform_update(vault: Path, info: UpdateInfo, progress=None) -> dict:
    """下载、校验、解压、备份并应用一次更新。"""
    def note(text: str) -> None:
        if progress is not None:
            progress(text)

    with tempfile.TemporaryDirectory(prefix="lexi-update-") as temporary:
        root = Path(temporary)
        note("正在下载更新包…")
        zip_path = download_update(info, root)
        note("正在校验并解压更新包…")
        staged, version = extract_update_zip(
            zip_path, root / "tools-staged", expected_version=info.version
        )
        note("正在备份并替换 tools 文件…")
        return apply_staged_tools(vault, staged, version)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="检查或安装 Lexi 更新")
    parser.add_argument("--vault", default=str(Path(__file__).resolve().parents[1]))
    parser.add_argument("--apply", action="store_true", help="发现新版本后下载并安装")
    args = parser.parse_args(argv)
    try:
        info = check_for_update()
        if info is None:
            print(f"已是最新版本：{APP_VERSION}")
            return 0
        print(f"发现新版本：{info.version}（当前 {APP_VERSION}）")
        print(info.release_url)
        if not args.apply:
            print("使用 --apply 下载并更新。")
            return 0
        result = perform_update(Path(args.vault), info, progress=print)
        print(
            f"已更新到 {result['version']}；请重新打开 Lexi。"
            f"旧 tools 备份在 {result['backup']}"
        )
        return 0
    except UpdateError as exc:
        print(f"更新失败：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
