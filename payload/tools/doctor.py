#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LLM Wiki + Lexi 部署自检（只读）。

用法（在库根目录执行）：

    python tools/doctor.py
    python tools/doctor.py --vault "D:\\LLMWiki"
    python tools/doctor.py --probe-model

默认只读取本地配置，不调用模型。`--probe-model` 会通过 DSH headless 发送一个
极小的认证测试请求，用来确认账号、provider 和模型线路真的可用。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

import dsh_compat
import lexi_platform

DOCTOR_VERSION = "0.6.3"
DEFAULT_HEADLESS_PROFILE = "headless"
ACCOUNT_RECORD = "deepseek-account-platform/default"
DSH_APP_NAME = lexi_platform.current().dsh_exe_name
DSH_CLI_NAME = lexi_platform.current().dsh_cli_name


@dataclass
class Check:
    status: str
    title: str
    detail: str = ""
    fix: str = ""


class Report:
    def __init__(self) -> None:
        self.checks: list[Check] = []

    def add(self, status: str, title: str, detail: str = "", fix: str = "") -> None:
        self.checks.append(Check(status, title, detail, fix))

    def render(self, probe_ran: bool) -> int:
        counts = {"PASS": 0, "WARN": 0, "FAIL": 0, "INFO": 0}
        print("LLM Wiki + Lexi 部署自检")
        print("")
        for item in self.checks:
            counts[item.status] = counts.get(item.status, 0) + 1
            print(f"[{item.status}] {item.title}")
            if item.detail:
                for line in str(item.detail).splitlines():
                    print(f"       {line}")
            if item.fix:
                print(f"       修复建议：{item.fix}")

        print("")
        print("=" * 64)
        print(
            f"检查完成：通过 {counts['PASS']}，警告 {counts['WARN']}，"
            f"失败 {counts['FAIL']}，提示 {counts['INFO']}"
        )
        failed = [item for item in self.checks if item.status == "FAIL"]
        if failed:
            print("")
            print("需要处理的失败项：")
            for item in failed:
                print(f"- {item.title}")
        else:
            print("没有发现会阻止使用的问题。")
        if not probe_ran:
            print("")
            print("提示：模型认证没有实际调用验证；加 --probe-model 可做端到端检查。")
        return 1 if failed else 0


def as_text(value: object) -> str:
    return str(value) if value is not None else ""


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig")
    except OSError:
        return ""


def read_json(path: Path, default: object) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return default


def normalize_path(value: str) -> str:
    return os.path.normcase(os.path.normpath(value))


def default_dsh_home() -> Path:
    env = os.environ.get("DSH_HOME")
    return Path(env).expanduser() if env else Path.home() / ".dsh"


def default_obsidian_config() -> Path:
    if lexi_platform.is_macos():
        return Path.home() / "Library" / "Application Support" / "obsidian" / "obsidian.json"
    appdata = os.environ.get("APPDATA")
    base = Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"
    return base / "obsidian" / "obsidian.json"


def default_vault() -> Path:
    here = Path(__file__).resolve()
    if here.parent.name == "tools":
        candidate = here.parent.parent
        if (candidate / "wiki").is_dir() and (candidate / ".llmwiki").is_dir():
            return candidate
    return Path.home() / "Documents" / "LLMWiki"


def find_dsh_cli() -> Path | None:
    candidates: list[Path] = []
    env_cli = os.environ.get("DSH_CLI")
    if env_cli:
        candidates.append(Path(env_cli))
    which = shutil.which(DSH_CLI_NAME)
    if which:
        candidates.append(Path(which))
    # 平台特定默认路径
    if lexi_platform.is_windows():
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            candidates.append(
                Path(local_app_data)
                / "Programs"
                / "DeepSeek Harness"
                / "resources"
                / "runtime"
                / "cli"
                / "bin"
                / "dsh.cmd"
            )
    elif lexi_platform.is_macos():
        candidates.append(
            Path("/Applications/DeepSeek Harness.app")
            / "Contents"
            / "Resources"
            / "runtime"
            / "cli"
            / "bin"
            / "dsh"
        )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def find_dsh_exe(cli: Path | None) -> Path | None:
    candidates: list[Path] = []
    if cli is not None and len(cli.parents) > 3:
        candidates.append(cli.parents[3].parent / DSH_APP_NAME)
    if lexi_platform.is_windows():
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            candidates.append(
                Path(local_app_data) / "Programs" / "DeepSeek Harness" / DSH_APP_NAME
            )
    elif lexi_platform.is_macos():
        candidates.append(
            Path("/Applications/DeepSeek Harness.app/Contents/MacOS/DeepSeek Harness")
        )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def find_obsidian_exe() -> Path | None:
    """查找 Obsidian 可执行文件；找不到返回 None。"""
    # 优先用 lexi_platform 的统一查找
    from_platform = lexi_platform.find_obsidian_path()
    if from_platform is not None:
        return from_platform
    candidates: list[Path] = []
    env_exe = os.environ.get("OBSIDIAN_EXE")
    if env_exe:
        candidates.append(Path(env_exe))
    if lexi_platform.is_windows():
        which = shutil.which("Obsidian.exe")
        if which:
            candidates.append(Path(which))
        for name in ("LOCALAPPDATA", "ProgramFiles", "ProgramFiles(x86)"):
            root = os.environ.get(name)
            if not root:
                continue
            base = Path(root)
            candidates.extend(
                [
                    base / "Obsidian" / "Obsidian.exe",
                    base / "Programs" / "obsidian" / "Obsidian.exe",
                    base / "Programs" / "Obsidian" / "Obsidian.exe",
                ]
            )
    elif lexi_platform.is_macos():
        which = shutil.which("obsidian")
        if which:
            candidates.append(Path(which))
        candidates.append(Path("/Applications/Obsidian.app/Contents/MacOS/Obsidian"))
    else:
        which = shutil.which("obsidian")
        if which:
            candidates.append(Path(which))
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def dsh_env(dsh_home: Path) -> dict[str, str]:
    env = os.environ.copy()
    env["DSH_HOME"] = str(dsh_home)
    return env


def dsh_command(cli: Path, args: list[str]) -> str:
    return f'"{cli}" ' + subprocess.list2cmdline(args)


def run_dsh(
    cli: Path,
    args: list[str],
    env: dict[str, str],
    cwd: Path | None = None,
    timeout: int = 90,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        dsh_command(cli, args),
        cwd=str(cwd) if cwd else None,
        env=env,
        shell=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        timeout=timeout,
    )


def patch_entries(text: str) -> list[list[str]]:
    lines = text.splitlines()
    entries: list[list[str]] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        if re.match(r"^-\s+id:\s*", line):
            end = index + 1
            while end < len(lines) and not re.match(r"^-\s", lines[end]):
                end += 1
            entries.append(lines[index:end])
            index = end
        else:
            index += 1
    return entries


def entry_id(block: list[str]) -> str:
    if not block:
        return ""
    match = re.match(r"^-\s+id:\s*(\S.*)$", block[0])
    if not match:
        return ""
    value = match.group(1).strip()
    value = re.split(r"\s+#", value, maxsplit=1)[0].strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1]
    return value.strip()


def extract_config(text: str, target_id: str) -> dict[str, str]:
    """从 DSH dump-config 或 cordis.patch.yml 中取出某个顶层 entry 的 config 标量。"""
    for block in patch_entries(text):
        if entry_id(block) != target_id:
            continue
        config_index: int | None = None
        config_indent = 0
        for index, line in enumerate(block):
            match = re.match(r"^(\s*)config:\s*(?:#.*)?$", line)
            if match:
                config_index = index
                config_indent = len(match.group(1))
                break
        if config_index is None:
            return {}
        result: dict[str, str] = {}
        for line in block[config_index + 1 :]:
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            indent = len(line) - len(line.lstrip())
            if indent <= config_indent:
                break
            match = re.match(r"^\s*([A-Za-z0-9_.-]+):\s*(.*)$", line)
            if not match:
                continue
            value = match.group(2).strip()
            value = re.sub(r"\s+#.*$", "", value).strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            result[match.group(1)] = value
        return result
    return {}


def read_desktop_model(dsh_home: Path) -> dict[str, str]:
    patch = dsh_home / "profiles" / "desktop" / "cordis.patch.yml"
    return extract_config(read_text(patch), "agent-default-model")


def read_obsidian_binding(dsh_home: Path) -> dict[str, str]:
    patch = dsh_home / "profiles" / "desktop" / "cordis.patch.yml"
    return extract_config(read_text(patch), "obsidian")


def read_profile_name(vault: Path) -> tuple[str, bool, bool]:
    """返回 (profile 名称, 是否有配置文件, 文件是否有效)。"""
    path = vault / ".llmwiki" / "lexi_config.json"
    if not path.is_file():
        return DEFAULT_HEADLESS_PROFILE, False, True
    data = read_json(path, None)
    if not isinstance(data, dict):
        return DEFAULT_HEADLESS_PROFILE, True, False
    value = data.get("dsh_profile")
    if isinstance(value, str):
        value = value.strip()
        if value and all(ch.isalnum() or ch in "-_." for ch in value):
            return value, True, True
    # 0.5.0 起 lexi_config.json 还可以只保存 model_selection；未写 profile 时使用默认值。
    if isinstance(data.get("model_selection"), dict):
        return DEFAULT_HEADLESS_PROFILE, True, True
    return DEFAULT_HEADLESS_PROFILE, True, False


def read_lexi_model_selection(vault: Path) -> dict[str, str]:
    """读取 Lexi 手动选择的整理模型（只含标识，不含任何凭据）。"""
    data = read_json(vault / ".llmwiki" / "lexi_config.json", None)
    if not isinstance(data, dict):
        return {}
    selection = data.get("model_selection")
    if not isinstance(selection, dict):
        return {}
    provider = str(selection.get("provider") or "").strip()
    model = str(selection.get("model") or "").strip()
    if not provider or not model:
        return {}
    return {
        "provider": provider,
        "model": model,
        "reasoningEffort": str(selection.get("reasoning_effort") or "").strip(),
        "name": str(selection.get("name") or model),
    }


def credential_records(text: str) -> dict[str, str]:
    """只读取 .credentials.yaml 的记录名和 kind，不读取或返回任何 secret 值。"""
    records: dict[str, str] = {}
    lines = text.splitlines()
    in_records = False
    current: str | None = None
    for line in lines:
        if not line.strip():
            continue
        if not in_records:
            if re.match(r"^records:\s*$", line):
                in_records = True
            continue
        if not line.startswith(" "):
            break
        key_match = re.match(r"^  ([^:#][^:]*):\s*$", line)
        if key_match:
            current = key_match.group(1).strip().strip("\"'")
            records[current] = ""
            continue
        if current:
            kind_match = re.match(r"^    kind:\s*(\S+)\s*$", line)
            if kind_match:
                records[current] = kind_match.group(1)
    return records


def account_grant_present(dsh_home: Path) -> bool:
    text = read_text(dsh_home / ".credentials.yaml")
    records = credential_records(text)
    return records.get(ACCOUNT_RECORD) == "grant"


def api_key_looks_present(dsh_home: Path) -> bool:
    if os.environ.get("DEEPSEEK_API_KEY"):
        return True
    return "DEEPSEEK_API_KEY" in read_text(dsh_home / ".credentials.yaml")


def run_vault_python(
    python: Path, args: list[str], vault: Path, timeout: int = 120
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(python), *args],
        cwd=str(vault),
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        timeout=timeout,
    )


def read_shortcut_info() -> dict[str, object]:
    """读取桌面 Lexi.lnk 快捷方式信息（仅 Windows）。"""
    if not lexi_platform.is_windows():
        return {"error": "非 Windows 平台，没有 .lnk 快捷方式"}
    script = (
        "$ErrorActionPreference='Stop';"
        "[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
        "$desktop=[Environment]::GetFolderPath('Desktop');"
        "$lnk=Join-Path $desktop 'Lexi.lnk';"
        "$exists=Test-Path -LiteralPath $lnk;"
        "$result=[ordered]@{desktop=$desktop;exists=$exists};"
        "if($exists){$ws=New-Object -ComObject WScript.Shell;"
        "$s=$ws.CreateShortcut($lnk);"
        "$result.target=$s.TargetPath;"
        "$result.arguments=$s.Arguments;"
        "$result.working_directory=$s.WorkingDirectory;"
        "$result.icon=$s.IconLocation;"
        "$result.description=$s.Description};"
        "$result | ConvertTo-Json -Compress"
    )
    try:
        completed = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", script],
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            timeout=20,
        )
        if completed.returncode != 0:
            return {"error": completed.stderr.strip() or "PowerShell 读取快捷方式失败"}
        return json.loads(completed.stdout.strip() or "{}")
    except Exception as exc:  # noqa: BLE001
        return {"error": str(exc)}


def _venv_python_path(vault: Path) -> Path | None:
    """返回虚拟环境中的 Python 可执行文件路径。"""
    if lexi_platform.is_windows():
        candidates = [
            vault / ".llmwiki" / "venv" / "Scripts" / "python.exe",
            vault / ".llmwiki" / "venv" / "Scripts" / "pythonw.exe",
        ]
    else:
        candidates = [vault / ".llmwiki" / "venv" / "bin" / "python"]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def resolve_lexi_python(vault: Path, shortcut: dict[str, object]) -> Path | None:
    target = shortcut.get("target") if isinstance(shortcut, dict) else None
    if isinstance(target, str) and target:
        target_path = Path(target)
        sibling = target_path.with_name(
            "python.exe" if lexi_platform.is_windows() else "python"
        )
        if sibling.is_file():
            return sibling
        if target_path.is_file():
            return target_path
    return _venv_python_path(vault)


def probe_headless_model(
    cli: Path,
    dsh_home: Path,
    profile: str,
    vault: Path,
    extra_args: list[str] | None = None,
) -> tuple[bool, str]:
    if len(cli.parents) < 4:
        return False, "无法从 DSH CLI 路径反推出安装目录。"
    resources = cli.parents[3]
    exe = resources.parent / DSH_APP_NAME
    cli_js = (
        resources
        / "app.asar"
        / "dsh"
        / "node_modules"
        / "@deepseek-ai"
        / "dsh-desktop-host"
        / "lib"
        / "cli.js"
    )
    if not exe.is_file():
        return False, f"找不到 DSH 程序：{exe}"
    env = os.environ.copy()
    env["ELECTRON_RUN_AS_NODE"] = "1"
    env["DSH_HOME"] = str(dsh_home)
    env["PYTHONUTF8"] = "1"
    for key in ("DSH_SESSION_ID", "DSH_WEB_URL", "DSH_SHELL", "DSH_PROFILE", "DSH_PROFILE_DIR"):
        env.pop(key, None)
    python_dir = str(Path(sys.executable).resolve().parent)
    env["PATH"] = python_dir + os.pathsep + env.get("PATH", "")
    prompt = (
        "[LLM-WIKI-AUTOMATION] 这是一次部署自检。"
        "不要调用任何工具，只回复 READY。"
    )
    try:
        completed = subprocess.run(
            [
                str(exe),
                "--expose-internals",
                str(cli_js),
                "--profile",
                profile,
                *(extra_args or []),
                "-",
            ],
            input=prompt,
            cwd=str(vault),
            env=env,
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            timeout=240,
        )
    except subprocess.TimeoutExpired:
        return False, "headless 模型测试超过 240 秒，未完成。"
    if completed.returncode == 0:
        return True, "headless 请求成功。"
    detail = "\n".join(
        part.strip() for part in (completed.stderr, completed.stdout) if part and part.strip()
    )
    return False, detail[-4000:] if detail else "headless 请求失败，没有错误输出。"


def lexi_compat_version(vault: Path) -> int:
    """目标库里的 Lexi 自带的兼容层版本。

    0 = 没有兼容层；1 = 只恢复存储认证；2 = 还继承桌面 provider 配置。
    """
    button = vault / "tools" / "dsh_wiki_button.py"
    helper = vault / "tools" / "dsh_compat.py"
    if not helper.is_file() or "dsh_compat" not in read_text(button):
        return 0
    match = re.search(
        r"^COMPAT_VERSION\s*=\s*[\"'](\d+)[\"']", read_text(helper), re.MULTILINE
    )
    return int(match.group(1)) if match else 1


def run_checks(args: argparse.Namespace) -> int:
    report = Report()
    dsh_home = Path(args.dsh_home or default_dsh_home()).expanduser().resolve()
    obsidian_config = Path(args.obsidian_config or default_obsidian_config()).expanduser().resolve()
    vault = Path(args.vault).expanduser().resolve()
    probe_requested = bool(args.probe_model) and not bool(args.no_probe)

    report.add("INFO", "自检版本", DOCTOR_VERSION)
    report.add("INFO", "检查目标", f"库：{vault}\nDSH 配置目录：{dsh_home}")

    if sys.platform != "win32":
        if lexi_platform.is_macos():
            report.add("PASS", "操作系统", f"macOS / {sys.platform}（已支持）")
        else:
            report.add("PASS", "操作系统", f"Linux / {sys.platform}（已支持）")
    else:
        report.add("PASS", "操作系统", "Windows")

    if sys.version_info < (3, 14):
        report.add("FAIL", "自检运行 Python", f"{sys.version.split()[0]}；需要 Python 3.14+。")
    else:
        try:
            import compression.zstd  # noqa: F401
        except Exception:
            report.add("FAIL", "自检运行 Python", "当前 Python 缺少 compression.zstd。")
        else:
            report.add("PASS", "自检运行 Python", f"{sys.version.split()[0]}（含 compression.zstd）。")

    vault_exists = vault.is_dir()
    compat_version = lexi_compat_version(vault) if vault_exists else 0
    if not vault_exists:
        report.add(
            "FAIL",
            "库目录",
            f"找不到库目录：{vault}",
            "确认安装位置，或使用 --vault 指定正确路径。",
        )

    required_files = [
        "AGENTS.md",
        "README.md",
        "tools/llmwiki.py",
        "tools/dsh_sync.py",
        "tools/dsh_wiki_button.py",
        "prompts/整理DSH对话.md",
        "prompts/整理提交文件.md",
        ".llmwiki/README.md",
        "wiki/overview.md",
    ]
    if vault_exists:
        missing = [name for name in required_files if not (vault / name).is_file()]
        if missing:
            report.add(
                "FAIL",
                "库模板文件",
                "缺少：" + "、".join(missing),
                "从安装包重新复制 payload，或重新安装。",
            )
        else:
            report.add("PASS", "库模板文件", "核心工具、提示词和 wiki 入口都存在。")

    dsh_cli = find_dsh_cli()
    dsh_exe = find_dsh_exe(dsh_cli)
    if dsh_cli is None:
        report.add(
            "FAIL",
            "DSH 安装",
            "找不到 DSH CLI。",
            f"确认 DSH 桌面端仍安装，或设置 DSH_CLI 指向 {DSH_CLI_NAME}。",
        )
    else:
        report.add("PASS", "DSH 安装", f"CLI：{dsh_cli}")
        if dsh_exe is not None:
            report.add("PASS", "DSH 程序", str(dsh_exe))
        else:
            report.add("WARN", "DSH 程序", f"找到 CLI，但没有找到 {DSH_APP_NAME}。")
        env = dsh_env(dsh_home)
        try:
            version_run = run_dsh(dsh_cli, ["--version"], env)
            version_text = (version_run.stdout or version_run.stderr or "").strip()
            if version_run.returncode == 0 and version_text:
                report.add("PASS", "DSH 版本", version_text.splitlines()[0])
            else:
                report.add("WARN", "DSH 版本", version_text or "无法读取 DSH 版本。")
        except Exception as exc:  # noqa: BLE001
            report.add("WARN", "DSH 版本", f"读取 DSH 版本失败：{exc}")

    obsidian_exe = find_obsidian_exe()
    obsidian_name = "Obsidian.exe" if lexi_platform.is_windows() else "Obsidian"
    if obsidian_exe is None:
        report.add(
            "FAIL",
            "Obsidian 安装",
            f"找不到 {obsidian_name}。",
            f"安装 Obsidian，或设置 OBSIDIAN_EXE 指向 {obsidian_name}。",
        )
    else:
        report.add("PASS", "Obsidian 安装", str(obsidian_exe))

    if not (dsh_home / ".credentials.yaml").is_file():
        report.add(
            "FAIL",
            "DSH 凭据文件",
            f"找不到 {dsh_home / '.credentials.yaml'}。",
            "打开 DSH 桌面端并完成登录。",
        )
    else:
        report.add("PASS", "DSH 凭据文件", "存在账号凭据存储。")

    desktop_patch_path = dsh_home / "profiles" / "desktop" / "cordis.patch.yml"
    desktop_patch_text = read_text(desktop_patch_path)
    desktop_model = read_desktop_model(dsh_home)
    desktop_provider = desktop_model.get("provider", "")
    desktop_model_name = desktop_model.get("model", "")
    mirrors_desktop_model = bool(
        desktop_provider
        and compat_version >= 2
        and "agent-default-model" in dsh_compat.inherited_entry_ids(desktop_patch_text)
    )
    if desktop_provider:
        report.add(
            "PASS",
            "DSH 桌面端模型",
            f"provider={desktop_provider}，model={desktop_model_name or '（未写）'}",
        )
    else:
        report.add(
            "INFO",
            "DSH 桌面端模型",
            "没有在 desktop profile 的 cordis.patch.yml 中找到 agent-default-model；"
            "跳过与桌面端的 provider 对比。",
        )

    profile, config_exists, config_valid = read_profile_name(vault) if vault_exists else (
        DEFAULT_HEADLESS_PROFILE,
        False,
        True,
    )
    if vault_exists:
        if not config_exists:
            report.add(
                "INFO",
                "Lexi 配置文件",
                "没有 .llmwiki/lexi_config.json，按旧库默认使用 headless。",
            )
        elif not config_valid:
            report.add(
                "WARN",
                "Lexi 配置文件",
                "lexi_config.json 无法解析，Lexi 会回退到 headless。",
                "修正该 JSON，或重新运行安装器。",
            )
        else:
            report.add("PASS", "Lexi 配置文件", f"使用 DSH profile：{profile}")

    headless_provider = ""
    headless_model = ""
    headless_profile_ok = False
    compat_overlay = ""
    lexi_model_selection = read_lexi_model_selection(vault) if vault_exists else {}
    if lexi_model_selection:
        report.add(
            "PASS",
            "Lexi 整理模型",
            f"已手动选择 {lexi_model_selection['provider']} / {lexi_model_selection['model']}"
            + (
                f"（思考档位 {lexi_model_selection['reasoningEffort']}）"
                if lexi_model_selection.get("reasoningEffort")
                else ""
            )
            + "；运行时覆盖，重启沿用。",
        )
    elif vault_exists:
        report.add(
            "INFO",
            "Lexi 整理模型",
            "还没有在 Lexi 中选择整理模型；首次开始整理前需要选择一次。",
        )
    if dsh_cli is not None:
        profile_dir = dsh_home / "profiles" / profile
        needed = ["package.json", "cordis.yml", "cordis.patch.yml"]
        if not (profile_dir / "package.json").is_file():
            report.add(
                "FAIL",
                "DSH headless profile",
                f"找不到 {profile} profile 的 package.json。",
                "重新运行安装器，或手动创建该 profile。",
            )
        else:
            missing = [name for name in needed if not (profile_dir / name).is_file()]
            if missing:
                report.add(
                    "FAIL",
                    "DSH headless profile",
                    f"{profile} 缺少：" + "、".join(missing),
                    "重新运行安装器，或补齐该 profile 文件。",
                )
            else:
                report.add("PASS", "DSH headless profile", f"profile `{profile}` 存在。")
                package_data = read_json(profile_dir / "package.json", {})
                profile_data = package_data.get("dsh", {}).get("profile", {}) if isinstance(package_data, dict) else {}
                bundles = profile_data.get("bundles") if isinstance(profile_data, dict) else []
                needed_bundles = {"@deepseek-ai/dsh-base", "@deepseek-ai/dsh-headless"}
                if isinstance(bundles, list) and needed_bundles.issubset(set(bundles)):
                    report.add("PASS", "headless bundle", "profile 包含 dsh-base 和 dsh-headless。")
                else:
                    report.add(
                        "FAIL",
                        "headless bundle",
                        "profile 的 package.json 缺少 dsh-base 或 dsh-headless bundle。",
                        "重新运行安装器，或把缺失的 bundle 加到 package.json 的 dsh.profile.bundles。",
                    )
        try:
            dump = run_dsh(dsh_cli, ["--profile", profile, "--dump-config"], env)
            if dump.returncode != 0:
                detail = (dump.stderr or dump.stdout or "").strip()
                report.add(
                    "FAIL",
                    "DSH headless profile 加载",
                    detail[-3000:] or "dsh dump-config 失败。",
                    "检查该 profile 的 package.json / cordis.patch.yml。",
                )
            else:
                headless_profile_ok = True
                effective = extract_config(dump.stdout, "agent-default-model")
                headless_provider = effective.get("provider", "")
                headless_model = effective.get("model", "")
                if headless_provider:
                    report.add(
                        "PASS",
                        "Lexi headless 模型",
                        f"provider={headless_provider}，model={headless_model or '（未写）'}",
                    )
                else:
                    report.add(
                        "FAIL",
                        "Lexi headless 模型",
                        "无法从 profile 的 dump-config 中读取 agent-default-model。",
                        "检查 profile 的 cordis.patch.yml。",
                    )

                disabled_auth = dsh_compat.disabled_auth_ids(dump.stdout)
                if disabled_auth:
                    ids_text = "、".join(disabled_auth)
                    if compat_version >= 1:
                        report.add(
                            "PASS",
                            "headless 存储认证兼容",
                            f"DSH 当前默认禁用存储凭据（{ids_text}）；"
                            "Lexi 会在运行时自动通过 --patch overlay 恢复。",
                        )
                    else:
                        report.add(
                            "FAIL",
                            "headless 存储认证兼容",
                            f"DSH 当前禁用存储凭据（{ids_text}），但当前库的 Lexi 还没有兼容层，"
                            "headless 将无法使用已登录账号。",
                            "更新库内 tools/dsh_compat.py 和 tools/dsh_wiki_button.py（0.2.1+），"
                            "或按 @deepseek-ai/dsh-headless 的凭据说明，在 profile 中启用 "
                            "credentials、authorization、deepseek-account。",
                        )
                else:
                    report.add("PASS", "headless 存储认证", "当前组合没有禁用存储凭据 / 账号认证插件。")

                selected_provider = (
                    lexi_model_selection.get("provider", "")
                    or desktop_provider
                    or headless_provider
                )
                builtin_provider = selected_provider in (
                    "deepseek-account",
                    "deepseek-official",
                )
                inherited_ids = dsh_compat.inherited_entry_ids(
                    desktop_patch_text, dump.stdout
                )
                inherited_provider_ids = [
                    entry_id for entry_id in inherited_ids if entry_id != "agent-default-model"
                ]
                if inherited_provider_ids and compat_version >= 2:
                    ids_text = "、".join(inherited_provider_ids)
                    report.add(
                        "PASS",
                        "桌面 provider 配置继承",
                        f"检测到桌面端模型/provider 配置（{ids_text}）；"
                        "Lexi 会在运行时通过 overlay 继承给 headless。",
                    )
                if not builtin_provider and selected_provider:
                    if compat_version < 2 and inherited_provider_ids:
                        ids_text = "、".join(inherited_provider_ids)
                        report.add(
                            "FAIL",
                            "桌面 provider 配置继承",
                            f"桌面端有模型/provider 配置（{ids_text}），但当前库的 Lexi 尚未支持自动继承；"
                            "headless 会报 NO_ADAPTER。",
                            "更新到 0.2.2+ 的 tools/dsh_compat.py 和 tools/dsh_wiki_button.py"
                            "（或使用该版本安装包里的工具文件）。",
                        )
                    elif compat_version < 2:
                        report.add(
                            "WARN",
                            "桌面 provider 配置继承",
                            f"当前 provider 是 {selected_provider}，但当前库的 Lexi 尚未支持继承"
                            "桌面端模型/provider 配置。",
                            "更新到 0.2.2+ 的 Lexi 工具。",
                        )
                    elif not inherited_provider_ids:
                        report.add(
                            "WARN",
                            "桌面 provider 配置继承",
                            f"当前 provider 是 {selected_provider}，但在桌面 profile patch 中"
                            "没有找到可继承的 llm-pi-ai 等适配器配置。",
                            "在 DSH 桌面端“模型”设置里确认该 provider 已配置，或运行 "
                            "doctor --probe-model 查看实际错误。",
                        )
                elif builtin_provider and compat_version < 2 and inherited_provider_ids:
                    report.add(
                        "INFO",
                        "桌面 provider 配置继承",
                        "桌面端还有 qwen 等 provider 配置；当前使用 DeepSeek 内置 provider，"
                        "但切到 pi-ai provider 前需要 Lexi 0.2.2+。",
                    )

                if compat_version >= 2:
                    compat_overlay = dsh_compat.compat_overlay_text(
                        dump.stdout,
                        desktop_patch_text,
                        model_override=lexi_model_selection or None,
                    )
                elif compat_version >= 1:
                    # 0.2.1 的 Lexi 只恢复认证，不继承 provider 配置。
                    compat_overlay = dsh_compat.auth_overlay_text(dump.stdout)
        except Exception as exc:  # noqa: BLE001
            report.add("WARN", "DSH headless profile 加载", f"无法执行 dump-config：{exc}")

    if lexi_model_selection:
        report.add(
            "PASS",
            "Lexi 模型覆盖",
            "Lexi 会通过运行时 overlay 使用已选模型 "
            f"{lexi_model_selection['provider']} / {lexi_model_selection['model']}，"
            "不需要与桌面端当前默认相同。",
        )
    elif desktop_provider and headless_provider:
        if mirrors_desktop_model:
            report.add(
                "PASS",
                "桌面端与 Lexi provider 一致",
                f"Lexi 运行时通过 overlay 使用桌面端当前模型："
                f"{desktop_provider} / {desktop_model_name or '（未写）'}。",
            )
        elif desktop_provider != headless_provider:
            report.add(
                "FAIL",
                "桌面端与 Lexi provider 一致",
                f"桌面端：{desktop_provider}；Lexi：{headless_provider}。",
                "让 Lexi 使用的 headless profile 与桌面端使用同一 provider；"
                "可把桌面端 cordis.patch.yml 的 agent-default-model 配置复制到 "
                f"{dsh_home / 'profiles' / profile / 'cordis.patch.yml'}。",
            )
        elif desktop_model_name and headless_model and desktop_model_name != headless_model:
            report.add(
                "WARN",
                "桌面端与 Lexi 模型一致",
                f"桌面端：{desktop_model_name}；Lexi：{headless_model}。",
                "如需完全一致，修改 Lexi profile 的 model；否则可忽略。",
            )
        else:
            report.add("PASS", "桌面端与 Lexi provider 一致", "provider / model 一致。")

    active_provider = (
        lexi_model_selection.get("provider", "")
        or headless_provider
        or desktop_provider
    )
    if active_provider in ("deepseek-account",):
        if account_grant_present(dsh_home):
            report.add(
                "PASS",
                "DeepSeek 账号登录",
                "存在 deepseek-account-platform/default 授权记录。",
            )
        else:
            report.add(
                "FAIL",
                "DeepSeek 账号登录",
                "凭据存储中没有 deepseek-account-platform/default 授权记录。",
                "在 DSH 桌面端退出并重新登录 DeepSeek 账号，然后重新运行自检。",
            )
    elif active_provider in ("deepseek-official",):
        if api_key_looks_present(dsh_home):
            report.add(
                "PASS",
                "DeepSeek API Key",
                "发现 DEEPSEEK_API_KEY（环境变量或凭据存储）。",
            )
        else:
            report.add(
                "WARN",
                "DeepSeek API Key",
                "没有发现 DEEPSEEK_API_KEY 环境变量或凭据存储记录。",
                "确认 DSH 桌面端使用 API Key 并已保存，然后运行 --probe-model 验证。",
            )
    elif active_provider:
        report.add(
            "INFO",
            "模型供应商凭据",
            f"当前 provider 是 {active_provider}；没有内置的凭据检查。",
        )
    else:
        report.add(
            "WARN",
            "模型供应商",
            "无法确定桌面端或 Lexi 使用的 provider。",
            "在 DSH 桌面端确认模型设置，并用 --probe-model 做实际检查。",
        )

    if vault_exists:
        desktop_package = dsh_home / "profiles" / "desktop" / "package.json"
        package_data = read_json(desktop_package, None)
        plugin_installed = False
        plugin_bundled = False
        if isinstance(package_data, dict):
            deps = package_data.get("dependencies")
            if isinstance(deps, dict) and "dsh-obsidian" in deps:
                plugin_installed = True
            profile_data = package_data.get("dsh", {}).get("profile", {})
            bundles = profile_data.get("bundles") if isinstance(profile_data, dict) else None
            if isinstance(bundles, list) and "dsh-obsidian" in bundles:
                plugin_bundled = True
        if plugin_installed and plugin_bundled:
            report.add("PASS", "dsh-obsidian 插件", "已出现在 desktop profile 的依赖和 bundles 中。")
        else:
            report.add(
                "FAIL",
                "dsh-obsidian 插件",
                f"依赖已安装：{'是' if plugin_installed else '否'}；bundle 已注册："
                f"{'是' if plugin_bundled else '否'}。",
                "重新运行安装器，或执行 dsh plugin --profile desktop add dsh-obsidian。",
            )

        binding = read_obsidian_binding(dsh_home)
        bound_path = binding.get("vaultPath", "")
        if not bound_path:
            report.add(
                "WARN",
                "dsh-obsidian 库绑定",
                "desktop profile 的 cordis.patch.yml 中没有 id: obsidian 的 vaultPath。",
                "在 DSH 插件设置中指定库路径，或在 cordis.patch.yml 中添加 vaultPath。",
            )
        elif normalize_path(bound_path) != normalize_path(str(vault)):
            report.add(
                "FAIL",
                "dsh-obsidian 库绑定",
                f"绑定的路径：{bound_path}；当前库：{vault}",
                "把 dsh-obsidian 的 vaultPath 改成当前库，或确认 --vault 是否正确。",
            )
        else:
            report.add("PASS", "dsh-obsidian 库绑定", f"vaultPath 指向当前库：{bound_path}")

    if vault_exists:
        obsidian_data = read_json(obsidian_config, None)
        if not isinstance(obsidian_data, dict):
            report.add(
                "FAIL",
                "Obsidian 库注册",
                f"无法读取 {obsidian_config}。",
                "先打开一次 Obsidian，或确认使用正确的 Windows 用户。",
            )
        else:
            vaults = obsidian_data.get("vaults")
            found = False
            if isinstance(vaults, dict):
                for entry in vaults.values():
                    if isinstance(entry, dict) and isinstance(entry.get("path"), str):
                        if normalize_path(entry["path"]) == normalize_path(str(vault)):
                            found = True
                            break
            if found:
                report.add("PASS", "Obsidian 库注册", "当前库已在 Obsidian 的 vaults 注册。")
            else:
                report.add(
                    "FAIL",
                    "Obsidian 库注册",
                    f"{obsidian_config} 中没有当前库路径。",
                    "重新运行安装器，或在 Obsidian 中手动“打开文件夹作为仓库”。",
                )

        state_path = vault / ".llmwiki" / "dsh_state.json"
        if not state_path.is_file():
            report.add(
                "FAIL",
                "DSH 归档基线",
                "缺少 .llmwiki/dsh_state.json。",
                "在库根目录运行 python tools/dsh_sync.py init。",
            )
        else:
            state = read_json(state_path, None)
            if isinstance(state, dict) and state.get("since"):
                report.add("PASS", "DSH 归档基线", f"since={state['since']}")
            else:
                report.add(
                    "FAIL",
                    "DSH 归档基线",
                    "无法读取 dsh_state.json 的 since。",
                    "重新运行 python tools/dsh_sync.py init。",
                )

        venv_pip_hint = (
            f".llmwiki/venv/{'Scripts' if lexi_platform.is_windows() else 'bin'}/python -m pip install -r requirements.txt"
        )
        shortcut = read_shortcut_info()
        if lexi_platform.is_windows():
            # Windows 快捷方式检查
            if "error" in shortcut:
                report.add("WARN", "Lexi 快捷方式", f"读取快捷方式失败：{shortcut['error']}")
            elif not shortcut.get("exists"):
                report.add(
                    "WARN",
                    "Lexi 快捷方式",
                    "桌面上没有 Lexi.lnk。",
                    f"使用安装器重新创建，或手动用 {venv_pip_hint.replace('python -m pip', 'pythonw.exe')} 启动 tools/dsh_wiki_button.py。",
                )
            else:
                target = as_text(shortcut.get("target"))
                arguments = as_text(shortcut.get("arguments"))
                expected_script = str(vault / "tools" / "dsh_wiki_button.py")
                target_ok = Path(target).is_file() if target else False
                script_ok = normalize_path(expected_script) in normalize_path(arguments) if arguments else False
                if target_ok and script_ok:
                    report.add("PASS", "Lexi 快捷方式", f"目标：{target}")
                else:
                    report.add(
                        "FAIL",
                        "Lexi 快捷方式",
                        f"target={target or '（空）'}；arguments={arguments or '（空）'}",
                        "让 Lexi.lnk 指向当前库的 pythonw.exe 和 tools/dsh_wiki_button.py。",
                    )
        else:
            report.add("INFO", "Lexi 快捷方式", "非 Windows 平台，跳过 .lnk 检查。")

        lex_python = resolve_lexi_python(vault, shortcut)
        if lex_python is None:
            report.add(
                "FAIL",
                "Lexi Python",
                "找不到可用的 Python（快捷方式或 .llmwiki/venv）。",
                "确认 .llmwiki/venv 存在，或重新安装。",
            )
        else:
            try:
                version = run_vault_python(lex_python, ["-c", "import sys; print(sys.version.split()[0])"], vault)
                if version.returncode == 0:
                    report.add("PASS", "Lexi Python", f"{lex_python}\n{version.stdout.strip()}")
                else:
                    report.add(
                        "FAIL",
                        "Lexi Python",
                        f"无法执行 {lex_python}：{(version.stderr or version.stdout).strip()}",
                    )
                gui_deps = ["-c", "import customtkinter, PIL; print('OK')"]
                if lexi_platform.is_windows():
                    gui_deps[1] = "import customtkinter, tkinterdnd2, PIL; print('OK')"
                imports = run_vault_python(
                    lex_python, gui_deps, vault,
                )
                if imports.returncode == 0:
                    report.add("PASS", "Lexi 依赖", "customtkinter、Pillow 均可导入。" + ("（含 tkinterdnd2）" if lexi_platform.is_windows() else ""))
                else:
                    report.add(
                        "FAIL",
                        "Lexi 依赖",
                        (imports.stderr or imports.stdout or "导入失败").strip()[-2000:],
                        f"使用 {venv_pip_hint}。",
                    )
                extraction_imports = run_vault_python(
                    lex_python,
                    [
                        "-c",
                        "import pymupdf, docx, openpyxl, pptx, rapidocr_onnxruntime, numpy; print('OK')",
                    ],
                    vault,
                )
                if extraction_imports.returncode == 0:
                    report.add(
                        "PASS",
                        "来源抽取依赖",
                        "PyMuPDF、python-docx、openpyxl、python-pptx、RapidOCR 均可导入。",
                    )
                else:
                    report.add(
                        "WARN",
                        "来源抽取依赖",
                        "PDF / Office / OCR 自动抽取会降级或跳过："
                        + (extraction_imports.stderr or extraction_imports.stdout or "导入失败").strip()[-1200:],
                        f"使用 {venv_pip_hint}。",
                    )
            except Exception as exc:  # noqa: BLE001
                report.add("WARN", "Lexi Python", f"执行失败：{exc}")

        lint = run_vault_python(
            lex_python if lex_python is not None else Path(sys.executable),
            ["tools/llmwiki.py", "lint"],
            vault,
        )
        if lint.returncode == 0:
            report.add("PASS", "知识库 lint", (lint.stdout or "").strip().splitlines()[-1] if (lint.stdout or "").strip() else "通过")
        else:
            report.add(
                "FAIL",
                "知识库 lint",
                (lint.stdout or lint.stderr or "").strip()[-3000:],
                "运行 python tools/llmwiki.py lint 并修复错误。",
            )

    probe_ran = False
    if probe_requested:
        if dsh_cli is None or not headless_profile_ok:
            report.add(
                "WARN",
                "模型认证实测",
                "缺少 DSH CLI 或可加载的 headless profile，未运行。",
            )
        else:
            report.add("INFO", "模型认证实测", "正在向 DSH headless 发送最小测试请求…")
            probe_ran = True
            overlay_path: str | None = None
            try:
                if compat_overlay:
                    handle = tempfile.NamedTemporaryFile(
                        "w", suffix=".yml", delete=False, encoding="utf-8"
                    )
                    try:
                        handle.write(compat_overlay)
                    finally:
                        handle.close()
                    overlay_path = handle.name
                extra_args = ["--patch", overlay_path] if overlay_path else []
                ok, detail = probe_headless_model(
                    dsh_cli, dsh_home, profile, vault, extra_args=extra_args
                )
            except Exception as exc:  # noqa: BLE001
                report.add("FAIL", "模型认证实测", f"执行失败：{exc}")
            else:
                if ok:
                    report.add("PASS", "模型认证实测", detail)
                else:
                    fix = "在 DSH 桌面端确认已登录对应 provider，然后重试。"
                    if "ACCOUNT_SIGN_IN_REQUIRED" in detail:
                        fix = (
                            "DSH 没有可用的 DeepSeek 账号授权；在 DSH 桌面端重新登录账号后再试。"
                            "如果 headless 存储认证兼容项为 FAIL，先更新 Lexi 工具。"
                        )
                    elif "MISSING_CREDENTIAL" in detail:
                        fix = "当前 provider 缺少 API Key；在 DSH 中保存 API Key，或让 provider 与桌面端一致。"
                    elif "NO_ADAPTER" in detail:
                        fix = (
                            "headless 还没有当前 provider 的适配器配置。确认 DSH 桌面端“模型”设置里"
                            "该 provider 已配置，并更新到 Lexi 0.2.2+（会继承 llm-pi-ai 等配置）。"
                        )
                    report.add("FAIL", "模型认证实测", detail, fix)
            finally:
                if overlay_path:
                    try:
                        Path(overlay_path).unlink(missing_ok=True)
                    except OSError:
                        pass
    else:
        report.add("INFO", "模型认证实测", "未运行（可用 --probe-model 做实际请求检查）。")

    return report.render(probe_ran)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LLM Wiki + Lexi 部署自检")
    parser.add_argument("--vault", default=str(default_vault()))
    parser.add_argument("--dsh-home", default=os.environ.get("DSH_HOME"))
    parser.add_argument("--obsidian-config", default=None)
    parser.add_argument("--probe-model", action="store_true")
    parser.add_argument("--no-probe", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    try:
        return run_checks(args)
    except KeyboardInterrupt:
        print("\n已取消。", file=sys.stderr)
        return 130
    except Exception:
        import traceback

        traceback.print_exc()
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
