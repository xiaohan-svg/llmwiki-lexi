#!/usr/bin/env python3
"""LLM Wiki + Lexi MVP 安装器（Windows）。

由 install.ps1 在找到 Python 3.14+ 后调用。这个脚本只负责：
- 复制干净的 Obsidian 库模板；
- 创建独立 Python 环境并安装 Lexi 依赖；
- 初始化 DSH 归档基线和来源状态；
- 配置 DSH 的 llmwiki headless profile 与 dsh-obsidian 桌面插件；
- 在 Obsidian 配置中注册新库。

它不安装 Obsidian / DSH、不读取或改写账号凭据，也不启动应用。
应用启动和桌面快捷方式由 install.ps1 收尾。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
DEFAULT_PAYLOAD = PACKAGE_DIR / "payload"
DEFAULT_PROFILE = "llmwiki"
DSH_PLUGIN = "dsh-obsidian"
DSH_PLUGIN_SPEC = f"{DSH_PLUGIN}@1.0.0"
VERSION = "0.4.0"
DEFAULT_MODEL_CONFIG = {
    "provider": "deepseek-account",
    "model": "deepseek-flash",
    "reasoningEffort": "high",
}
ACCOUNT_RECORD = "deepseek-account-platform/default"

HEADLESS_FILES = {
    "package.json": """{
  "name": "dsh-profile-llmwiki",
  "private": true,
  "dependencies": {},
  "dsh": {
    "profile": {
      "bundles": [
        "@deepseek-ai/dsh-base",
        "@deepseek-ai/dsh-headless"
      ]
    }
  }
}
""",
    "cordis.yml": """# dsh profile root — an empty entry list. The tree is composed as patches:
# each bundle in package.json's dsh.profile.bundles, then cordis.patch.yml, then any
# --patch overlays. Edit cordis.patch.yml, not this file.
[]
""",
    "pnpm-workspace.yaml": """packages:
  - .

nodeLinker: hoisted
autoInstallPeers: false
""",
}


class SetupError(RuntimeError):
    pass


def log(message: str) -> None:
    print(message, flush=True)


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def read_json(path: Path, default: dict) -> dict:
    if not path.is_file():
        return default
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise SetupError(f"无法读取 {path}：{exc}") from exc
    if not isinstance(data, dict):
        raise SetupError(f"{path} 顶层必须是 JSON 对象")
    return data


def default_dsh_home() -> Path:
    env = os.environ.get("DSH_HOME")
    return Path(env).expanduser() if env else Path.home() / ".dsh"


def default_obsidian_config() -> Path:
    appdata = os.environ.get("APPDATA")
    base = Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"
    return base / "obsidian" / "obsidian.json"


def find_dsh_cli() -> Path:
    candidates: list[Path] = []
    env_cli = os.environ.get("DSH_CLI")
    if env_cli:
        candidates.append(Path(env_cli))
    which = shutil.which("dsh.cmd") or shutil.which("dsh")
    if which:
        candidates.append(Path(which))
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
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise SetupError(
        "找不到 DSH CLI。请确认 DSH 桌面端已安装，"
        "或设置环境变量 DSH_CLI 指向 dsh.cmd。"
    )


def find_dsh_exe(dsh_cli: Path) -> Path | None:
    candidates = [
        dsh_cli.parents[3].parent / "DeepSeek Harness.exe"
        if len(dsh_cli.parents) > 3
        else None,
    ]
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        candidates.append(
            Path(local_app_data)
            / "Programs"
            / "DeepSeek Harness"
            / "DeepSeek Harness.exe"
        )
    program_files = os.environ.get("ProgramFiles")
    if program_files:
        candidates.append(Path(program_files) / "DeepSeek Harness" / "DeepSeek Harness.exe")
    for candidate in candidates:
        if candidate and candidate.is_file():
            return candidate
    return None


def find_obsidian_exe() -> Path:
    candidates: list[Path] = []
    env_exe = os.environ.get("OBSIDIAN_EXE")
    if env_exe:
        candidates.append(Path(env_exe))
    which = shutil.which("Obsidian.exe")
    if which:
        candidates.append(Path(which))
    for root_name in ("LOCALAPPDATA", "ProgramFiles", "ProgramFiles(x86)"):
        root = os.environ.get(root_name)
        if not root:
            continue
        root_path = Path(root)
        candidates.append(root_path / "Obsidian" / "Obsidian.exe")
        candidates.append(root_path / "Programs" / "obsidian" / "Obsidian.exe")
        candidates.append(root_path / "Programs" / "Obsidian" / "Obsidian.exe")
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise SetupError(
        "找不到 Obsidian。请确认 Obsidian 桌面端已安装，"
        "或设置环境变量 OBSIDIAN_EXE 指向 Obsidian.exe。"
    )


def run_command(
    command: list[str] | str,
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    shell: bool = False,
    description: str = "",
) -> subprocess.CompletedProcess[str]:
    if description:
        log(f"  {description}")
    result = subprocess.run(
        command,
        cwd=str(cwd) if cwd else None,
        env=env,
        shell=shell,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
    )
    if result.returncode != 0:
        output = "\n".join(
            part.strip() for part in (result.stdout, result.stderr) if part and part.strip()
        )
        raise SetupError(
            f"{description or '命令'} 失败（退出码 {result.returncode}）。\n{output or '（没有输出）'}"
        )
    return result


def dsh_environment(dsh_home: Path) -> dict[str, str]:
    env = os.environ.copy()
    env["DSH_HOME"] = str(dsh_home)
    return env


def dsh_cli_command(dsh_cli: Path, args: list[str]) -> str:
    return f'"{dsh_cli}" ' + subprocess.list2cmdline(args)


def backup_copy(source: Path, backup_root: Path, relative: Path) -> None:
    if not source.is_file():
        return
    target = backup_root / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)


def check_payload(payload: Path) -> None:
    required = [
        payload / "tools" / "llmwiki.py",
        payload / "tools" / "dsh_sync.py",
        payload / "tools" / "dsh_wiki_button.py",
        payload / "tools" / "dsh_compat.py",
        payload / "tools" / "doctor.py",
        payload / "AGENTS.md",
        payload / "prompts" / "整理DSH对话.md",
        payload / "prompts" / "整理提交文件.md",
    ]
    missing = [str(path.relative_to(payload)) for path in required if not path.is_file()]
    if missing:
        raise SetupError("安装包不完整，缺少：" + "、".join(missing))


def check_vault_path(vault: Path, payload: Path) -> None:
    if vault == payload or payload in vault.parents:
        raise SetupError("不能把安装目标放进安装包的 payload 目录里。")
    for parent in [vault, *vault.parents]:
        if parent == vault:
            continue
        if (parent / ".obsidian").is_dir():
            raise SetupError(
                f"目标路径位于另一个 Obsidian 库（{parent}）内，"
                "请选择独立目录，避免嵌套 vault。"
            )
    if vault.exists():
        entries = list(vault.iterdir())
        if entries:
            raise SetupError(
                f"目标目录 {vault} 已存在且非空。请换一个目录，或先手动处理已有文件。"
            )


def read_lexi_profile(vault: Path) -> str:
    path = vault / ".llmwiki" / "lexi_config.json"
    data = read_json(path, {})
    value = data.get("dsh_profile")
    if isinstance(value, str):
        value = value.strip()
        if value and all(ch.isalnum() or ch in "-_." for ch in value):
            return value
    return DEFAULT_PROFILE


def copy_payload(payload: Path, vault: Path) -> None:
    vault.mkdir(parents=True, exist_ok=True)
    shutil.copytree(payload, vault, dirs_exist_ok=True)


def install_python_environment(vault: Path) -> tuple[Path, Path]:
    venv_dir = vault / ".llmwiki" / "venv"
    run_command(
        [sys.executable, "-m", "venv", str(venv_dir)],
        cwd=vault,
        description="创建本地 Python 环境 (.llmwiki/venv)",
    )
    venv_python = venv_dir / "Scripts" / "python.exe"
    venv_pythonw = venv_dir / "Scripts" / "pythonw.exe"
    if not venv_python.is_file():
        raise SetupError("Python 虚拟环境创建失败：找不到 Scripts\\python.exe")
    requirements = vault / "requirements.txt"
    if not requirements.is_file():
        raise SetupError("安装包缺少 requirements.txt")
    run_command(
        [
            str(venv_python),
            "-m",
            "pip",
            "install",
            "--disable-pip-version-check",
            "--no-input",
            "-r",
            str(requirements),
        ],
        cwd=vault,
        description="安装 Lexi 依赖（customtkinter、tkinterdnd2、Pillow；需要网络）",
    )
    run_command(
        [
            str(venv_python),
            "-c",
            "import customtkinter, tkinterdnd2, PIL; print('Lexi UI imports OK')",
        ],
        cwd=vault,
        description="检查 Lexi 依赖和 tkinter",
    )
    return venv_python, venv_pythonw


def initialize_vault(vault: Path, python: Path) -> None:
    run_command(
        [str(python), "tools/dsh_sync.py", "init"],
        cwd=vault,
        description="设置 DSH 归档基线为当前时间",
    )
    run_command(
        [str(python), "tools/llmwiki.py", "scan"],
        cwd=vault,
        description="扫描空来源目录",
    )
    run_command(
        [str(python), "tools/llmwiki.py", "lint"],
        cwd=vault,
        description="检查初始 wiki",
    )


def yaml_scalar(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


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


def patch_entry_id(block: list[str]) -> str:
    if not block:
        return ""
    match = re.match(r"^-\s+id:\s*(\S.*)$", block[0])
    if not match:
        return ""
    value = re.split(r"\s+#", match.group(1).strip(), maxsplit=1)[0].strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1]
    return value.strip()


def extract_entry_config(text: str, entry_id: str) -> dict[str, str]:
    for block in patch_entries(text):
        if patch_entry_id(block) != entry_id:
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


def read_desktop_model_config(dsh_home: Path) -> dict[str, str]:
    patch = dsh_home / "profiles" / "desktop" / "cordis.patch.yml"
    return extract_entry_config(patch.read_text(encoding="utf-8-sig"), "agent-default-model") if patch.is_file() else {}


def credential_records(dsh_home: Path) -> dict[str, str]:
    path = dsh_home / ".credentials.yaml"
    if not path.is_file():
        return {}
    records: dict[str, str] = {}
    lines = path.read_text(encoding="utf-8-sig").splitlines()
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


def api_key_looks_present(dsh_home: Path) -> bool:
    if os.environ.get("DEEPSEEK_API_KEY"):
        return True
    path = dsh_home / ".credentials.yaml"
    return path.is_file() and "DEEPSEEK_API_KEY" in path.read_text(encoding="utf-8-sig", errors="replace")


def headless_patch_text(model_config: dict[str, str]) -> str:
    lines = [
        "# DSH headless profile used by Lexi's Obsidian LLM-Wiki automation.",
        "# It reuses the desktop provider/model settings and isolates automation",
        "# sessions from the normal desktop session store.",
        "- id: agent-default-model",
        "  config:",
    ]
    for key in ("provider", "model", "reasoningEffort"):
        value = model_config.get(key, "").strip()
        if value:
            lines.append(f"    {key}: {yaml_scalar(value)}")
    lines.extend(
        [
            "- id: session-persistence-jsonl",
            "  config:",
            "    root: !!js dshHomePath('llmwiki-automation/sessions')",
            "",
        ]
    )
    return "\n".join(lines)


def write_headless_profile(
    dsh_home: Path, profile: str, backup_root: Path, model_config: dict[str, str]
) -> Path:
    profile_dir = dsh_home / "profiles" / profile
    files = dict(HEADLESS_FILES)
    files["cordis.patch.yml"] = headless_patch_text(model_config)
    for name, content in files.items():
        path = profile_dir / name
        backup_copy(path, backup_root, Path("dsh") / "profiles" / profile / name)
        write_text(path, content)
    return profile_dir


def update_obsidian_patch(path: Path, vault: Path) -> None:
    """在 DSH desktop 的 cordis.patch.yml 中配置 dsh-obsidian 的 vaultPath。"""
    if path.is_file():
        text = path.read_text(encoding="utf-8-sig")
    else:
        text = ""
    lines = text.splitlines()
    if text.strip() == "[]":
        lines = []

    quoted = "'" + str(vault).replace("'", "''") + "'"
    start: int | None = None
    for index, line in enumerate(lines):
        if re.match(r"^-\s+id:\s*['\"]?obsidian['\"]?\s*(?:#.*)?$", line):
            start = index
            break

    if start is None:
        if lines and lines[-1].strip():
            lines.append("")
        lines.extend(
            [
                "- id: obsidian",
                "  config:",
                f"    vaultPath: {quoted}",
                "    vaultWorkspaceOnly: false",
            ]
        )
    else:
        end = len(lines)
        for index in range(start + 1, len(lines)):
            if re.match(r"^-\s", lines[index]):
                end = index
                break
        config_index: int | None = None
        replaced = False
        for index in range(start + 1, end):
            if re.match(r"^\s*config\s*:\s*(?:#.*)?$", lines[index]):
                config_index = index
            match = re.match(r"^(\s*)vaultPath\s*:\s*(.*)$", lines[index])
            if match:
                indent = match.group(1)
                lines[index] = f"{indent}vaultPath: {quoted}"
                replaced = True
                break
        if not replaced:
            if config_index is not None:
                indent = re.match(r"^(\s*)", lines[config_index]).group(1) + "  "
                lines.insert(config_index + 1, f"{indent}vaultPath: {quoted}")
            else:
                lines[start + 1 : start + 1] = ["  config:", f"    vaultPath: {quoted}"]

    write_text(path, "\n".join(lines).rstrip() + "\n")


def configure_dsh_desktop(
    vault: Path,
    dsh_home: Path,
    dsh_cli: Path,
    backup_root: Path,
) -> None:
    desktop_dir = dsh_home / "profiles" / "desktop"
    package_file = desktop_dir / "package.json"
    if not package_file.is_file():
        raise SetupError(
            "DSH 的 desktop profile 不存在。请先打开 DSH 桌面端并完成登录。"
        )

    for name in ("package.json", "cordis.patch.yml", "pnpm-workspace.yaml", "pnpm-lock.yaml"):
        backup_copy(desktop_dir / name, backup_root, Path("dsh") / "desktop" / name)

    workspace_file = desktop_dir / "pnpm-workspace.yaml"
    if not workspace_file.is_file():
        write_text(
            workspace_file,
            "packages:\n  - .\n\nnodeLinker: hoisted\nautoInstallPeers: false\n",
        )

    env = dsh_environment(dsh_home)
    run_command(
        dsh_cli_command(
            dsh_cli,
            ["plugin", "--profile", "desktop", "add", DSH_PLUGIN_SPEC],
        ),
        cwd=vault,
        env=env,
        shell=True,
        description="安装 dsh-obsidian 到 DSH desktop profile（需要网络）",
    )

    package_data = read_json(package_file, {"dependencies": {}, "dsh": {"profile": {"bundles": []}}})
    dependencies = package_data.setdefault("dependencies", {})
    if isinstance(dependencies, dict):
        dependencies.setdefault(DSH_PLUGIN, "1.0.0")
    profile_data = package_data.setdefault("dsh", {}).setdefault("profile", {})
    if isinstance(profile_data, dict):
        bundles = profile_data.setdefault("bundles", [])
        if isinstance(bundles, list) and DSH_PLUGIN not in bundles:
            bundles.append(DSH_PLUGIN)
    write_text(package_file, json.dumps(package_data, ensure_ascii=False, indent=2) + "\n")

    patch_file = desktop_dir / "cordis.patch.yml"
    update_obsidian_patch(patch_file, vault)


def register_obsidian_vault(obsidian_config: Path, vault: Path, backup_root: Path) -> str:
    backup_copy(obsidian_config, backup_root, Path("obsidian") / "obsidian.json")
    data = read_json(obsidian_config, {"vaults": {}})
    vaults = data.setdefault("vaults", {})
    if not isinstance(vaults, dict):
        raise SetupError("Obsidian 配置的 vaults 字段不是对象")

    target = str(vault.resolve())
    target_norm = os.path.normcase(os.path.normpath(target))
    vault_id: str | None = None
    for existing_id, entry in vaults.items():
        if not isinstance(entry, dict):
            continue
        path = entry.get("path")
        if isinstance(path, str) and os.path.normcase(os.path.normpath(path)) == target_norm:
            vault_id = existing_id
            break

    if vault_id is None:
        while True:
            candidate = secrets.token_hex(8)
            if candidate not in vaults:
                vault_id = candidate
                break

    for existing_id, entry in vaults.items():
        if isinstance(entry, dict) and existing_id != vault_id:
            entry.pop("open", None)

    entry = vaults.setdefault(vault_id, {})
    entry["path"] = target
    entry["ts"] = int(time.time() * 1000)
    entry["open"] = True
    write_text(obsidian_config, json.dumps(data, ensure_ascii=False, separators=(",", ":")))
    return vault_id


def describe_result(
    vault: Path,
    profile: str,
    obsidian_id: str | None,
    obsidian_exe: Path | None,
    dsh_exe: Path | None,
    dsh_home: Path,
    venv_python: Path,
    venv_pythonw: Path,
    backup_root: Path,
    summary_path: Path,
) -> None:
    log("")
    log("部署完成。")
    log(f"- 库目录：{vault}")
    log(f"- Lexi DSH profile：{profile}")
    log(f"- Obsidian 库 ID：{obsidian_id or '（已跳过）'}")
    log(f"- DSH 配置目录：{dsh_home}")
    log(f"- Python 环境：{venv_python}")
    if dsh_exe:
        log(f"- DSH 程序：{dsh_exe}")
    if obsidian_exe:
        log(f"- Obsidian 程序：{obsidian_exe}")
    log(f"- 配置备份：{backup_root}")
    log(f"- 安装摘要：{summary_path}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LLM Wiki + Lexi MVP 安装器")
    parser.add_argument("--payload", default=str(DEFAULT_PAYLOAD))
    parser.add_argument("--vault", required=True)
    parser.add_argument("--dsh-home", default=None)
    parser.add_argument("--obsidian-config", default=str(default_obsidian_config()))
    parser.add_argument("--skip-dsh", action="store_true")
    parser.add_argument("--skip-obsidian", action="store_true")
    args = parser.parse_args(argv)

    try:
        if sys.platform != "win32":
            raise SetupError("这个 MVP 只支持 Windows。")
        if sys.version_info < (3, 14):
            raise SetupError("需要 Python 3.14 或更高版本。")
        try:
            import compression.zstd  # noqa: F401
        except Exception as exc:
            raise SetupError("当前 Python 缺少 compression.zstd，请使用 Python 3.14+。") from exc

        payload = Path(args.payload).expanduser().resolve()
        vault = Path(args.vault).expanduser().resolve()
        dsh_home = Path(args.dsh_home or default_dsh_home()).expanduser().resolve()
        obsidian_config = Path(args.obsidian_config).expanduser().resolve()
        check_payload(payload)
        check_vault_path(vault, payload)

        dsh_cli: Path | None = None
        dsh_exe: Path | None = None
        obsidian_exe: Path | None = None
        model_config: dict[str, str] = {}
        if not args.skip_dsh:
            dsh_cli = find_dsh_cli()
            dsh_exe = find_dsh_exe(dsh_cli)
            if not (dsh_home / ".credentials.yaml").is_file():
                raise SetupError(
                    "未找到 DSH 登录凭据。请先打开 DSH 并完成登录，然后再运行安装程序。"
                )
            if not (dsh_home / "profiles" / "desktop" / "package.json").is_file():
                raise SetupError(
                    "未找到 DSH desktop profile。请先打开 DSH 桌面端并完成登录。"
                )
            model_config = dict(DEFAULT_MODEL_CONFIG)
            desktop_model = read_desktop_model_config(dsh_home)
            model_config.update({k: v for k, v in desktop_model.items() if k in model_config and v})
            provider = model_config["provider"]
            if provider == "deepseek-account":
                if credential_records(dsh_home).get(ACCOUNT_RECORD) != "grant":
                    raise SetupError(
                        "DSH desktop profile 使用 deepseek-account，但在凭据存储中没有找到 "
                        f"{ACCOUNT_RECORD} 授权记录。请先在 DSH 桌面端登录 DeepSeek 账号，"
                        "或确认桌面端使用 API Key 后重新运行。"
                    )
            elif provider == "deepseek-official":
                if not api_key_looks_present(dsh_home):
                    log(
                        "提示：尚未发现 DEEPSEEK_API_KEY；如果 DSH 使用 API Key，"
                        "请在 DSH 中确认 API Key 已保存。安装后可运行 doctor 验证。"
                    )
            else:
                log(
                    f"提示：桌面端 provider 为 {provider}；安装器只验证内置的 "
                    "deepseek-account / deepseek-official 登录状态，其余 provider 可用 doctor --probe-model 检查。"
                )
        if not args.skip_obsidian:
            obsidian_exe = find_obsidian_exe()

        install_id = datetime.now().strftime("%Y%m%d-%H%M%S")
        backup_root = vault / ".llmwiki" / "install-backups" / install_id

        log(f"LLM Wiki + Lexi MVP {VERSION} 安装器")
        log(f"目标库：{vault}")
        log(f"DSH 配置目录：{dsh_home}")
        log("")

        log("[1/7] 复制干净模板")
        copy_payload(payload, vault)
        backup_root.mkdir(parents=True, exist_ok=True)

        log("[2/7] 创建 Python 环境和 Lexi 依赖")
        venv_python, venv_pythonw = install_python_environment(vault)

        log("[3/7] 初始化 DSH 归档基线与来源检查")
        initialize_vault(vault, venv_python)

        profile = read_lexi_profile(vault)
        if not args.skip_dsh:
            log(
                f"[4/7] 创建 DSH headless profile（{profile}，"
                f"{model_config['provider']} / {model_config['model']}）"
            )
            write_headless_profile(dsh_home, profile, backup_root, model_config)
            run_command(
                dsh_cli_command(dsh_cli, ["--profile", profile, "--dump-config"]),
                cwd=vault,
                env=dsh_environment(dsh_home),
                shell=True,
                description=f"检查 DSH profile {profile}",
            )

            log("[5/7] 配置 DSH desktop 的 dsh-obsidian 插件与库绑定")
            configure_dsh_desktop(vault, dsh_home, dsh_cli, backup_root)
        else:
            log("[4/7] 跳过 DSH headless profile")
            log("[5/7] 跳过 DSH 插件配置")

        obsidian_id: str | None = None
        if not args.skip_obsidian:
            log("[6/7] 注册 Obsidian 库")
            obsidian_id = register_obsidian_vault(obsidian_config, vault, backup_root)
        else:
            log("[6/7] 跳过 Obsidian 库注册")

        log("[7/7] 写入安装摘要")
        summary_path = vault / ".llmwiki" / "install-summary.json"
        summary = {
            "version": VERSION,
            "installed_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "vault": str(vault),
            "lexi_profile": profile,
            "lexi_provider": model_config.get("provider") if model_config else None,
            "lexi_model": model_config.get("model") if model_config else None,
            "dsh_home": str(dsh_home),
            "dsh_cli": str(dsh_cli) if dsh_cli else None,
            "dsh_exe": str(dsh_exe) if dsh_exe else None,
            "obsidian_config": str(obsidian_config),
            "obsidian_exe": str(obsidian_exe) if obsidian_exe else None,
            "obsidian_vault_id": obsidian_id,
            "venv_python": str(venv_python),
            "venv_pythonw": str(venv_pythonw),
            "backup_dir": str(backup_root),
        }
        write_text(summary_path, json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
        describe_result(
            vault,
            profile,
            obsidian_id,
            obsidian_exe,
            dsh_exe,
            dsh_home,
            venv_python,
            venv_pythonw,
            backup_root,
            summary_path,
        )
        return 0
    except SetupError as exc:
        print(f"\n安装失败：{exc}", file=sys.stderr, flush=True)
        return 1
    except KeyboardInterrupt:
        print("\n已取消。", file=sys.stderr, flush=True)
        return 130
    except Exception:
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
