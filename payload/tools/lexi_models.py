#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Lexi 的模型目录、持久化选择、任务难度评估与推荐。

设计原则：
- 目录来自 DSH 运行时实际注册的模型（headless 组合的 llm 注册表），不是写死的清单；
- 用户手动选择的 provider/model/思考档位写入 .llmwiki/lexi_config.json，重启沿用；
- 推荐只是建议，从不自动修改用户已经保存的选择；
- 本模块不保存任何凭据，只保存模型标识与展示名。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

MODEL_CACHE_FILE = "lexi_models.json"
CONFIG_FILE = "lexi_config.json"
PROBE_OUTPUT_ENV = "LEXI_MODEL_PROBE_OUT"

# DSH headless 里临时注入一个只读模型目录探针。它只调用 DSH 自己的
# llm 注册表接口，不向任何模型发送请求。插件通过 --patch 注入，不写入 DSH profile。
PROBE_PLUGIN_SOURCE = r"""
import { writeFileSync, renameSync } from 'node:fs';
export const name = 'lexi-model-probe';
export const inject = ['llm'];

export function apply(ctx) {
  const started = Date.now();
  let done = false;
  const finish = (value) => {
    if (done) return;
    done = true;
    try {
      const target = process.env.LEXI_MODEL_PROBE_OUT;
      const temporary = target + '.tmp';
      writeFileSync(temporary, JSON.stringify(value, null, 2), 'utf8');
      renameSync(temporary, target);
    } catch (_) {}
  };
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const run = async () => {
    try {
      let previousSignature = '';
      let stableScans = 0;
      let lastGroups = [];
      let lastFailures = [];
      while (Date.now() - started < 15000) {
        const providers = ctx.llm.listProviders();
        if (providers.length > 0) {
          const groups = [];
          const failures = [];
          for (const provider of providers) {
            try {
              const models = await ctx.llm.listModels(provider.id);
              const entries = [];
              for (const model of models) {
                let reasoning = null;
                let info = null;
                try {
                  info = await ctx.llm.resolveModelInfo(provider.id, model.id);
                  reasoning = info && info.reasoning ? info.reasoning : null;
                } catch (_) {}
                entries.push({
                  id: model.id,
                  name: model.name,
                  description: model.description ?? null,
                  reasoning,
                  input_modalities: (info && info.inputModalities) || model.inputModalities || null,
                  context_window: info && info.context ? info.context.contextWindow : null,
                  default_max_tokens: info ? info.defaultMaxTokens ?? null : null,
                });
              }
              if (entries.length > 0) groups.push({ id: provider.id, name: provider.name, models: entries });
            } catch (error) {
              failures.push({ id: provider.id, name: provider.name, message: String(error) });
            }
          }
          lastGroups = groups;
          lastFailures = failures;
          const providerIds = providers.map((provider) => provider.id).sort().join(',');
          const signature = providerIds + '||' + JSON.stringify(groups.map((group) => [group.id, group.models.map((model) => model.id)]));
          if (groups.length > 0 && signature === previousSignature) {
            stableScans += 1;
            if (stableScans >= 2) {
              finish({ groups, failures });
              return;
            }
          } else {
            stableScans = 0;
          }
          previousSignature = signature;
        }
        await sleep(350);
      }
      finish({
        groups: lastGroups,
        failures: lastFailures,
        error: lastGroups.length > 0 ? 'model catalog did not stabilize before timeout' : 'no usable models appeared before timeout',
      });
    } catch (error) {
      finish({ error: String((error && error.stack) || error) });
    }
  };
  void run();
}
"""

PROVIDER_LABELS = {
    "deepseek-account": "DeepSeek 账号",
    "deepseek-official": "DeepSeek API",
    "qwen-token-plan-individual-cn": "Token Plan（千问）",
    "qwen-token-plan-cn": "Token Plan（千问）",
}

_MODEL_PATH_RE = re.compile(r"^[A-Za-z0-9._:+/@-]+$")


class ModelCatalogError(RuntimeError):
    """模型目录无法从 DSH 获取时抛出的人类可读错误。"""


def summarize_dsh_error(stdout: str, stderr: str, limit: int = 600) -> str:
    """从 Node/DSH 堆栈里提取有用的错误行，不把最后一行 Node 版本号当错误。"""
    text = "\n".join(part for part in (stderr or "", stdout or "") if part)
    cleaned: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line == "^" or line.startswith("at ") or line == "throw err;":
            continue
        if line.startswith("Node.js v"):
            continue
        cleaned.append(line)
    preferred = [
        line
        for line in cleaned
        if any(word in line.lower() for word in ("error", "cannot", "enoent", "eacces", "failed"))
    ]
    chosen = preferred[:3] if preferred else cleaned[:3]
    return " | ".join(chosen)[:limit]


@dataclass(frozen=True)
class ModelOption:
    provider: str
    provider_name: str
    model: str
    name: str
    description: str = ""
    efforts: tuple[str, ...] = ()
    default_effort: str = ""
    input_modalities: tuple[str, ...] = ("text",)
    context_window: int = 0
    max_output_tokens: int = 0

    @property
    def key(self) -> tuple[str, str]:
        return (self.provider, self.model)

    @property
    def source_label(self) -> str:
        return PROVIDER_LABELS.get(self.provider, self.provider_name or self.provider)

    def with_effort(self, effort: str) -> "ModelOption":
        return self

    def effort_title(self, effort: str | None = None) -> str:
        value = effort if effort is not None else self.default_effort
        if not value:
            return ""
        return str(value).capitalize()

    def display_label(self, effort: str | None = None) -> str:
        value = self.default_effort if effort is None else effort
        return " ".join(part for part in (self.name, self.effort_title(value)) if part)


@dataclass(frozen=True)
class ModelSelection:
    provider: str
    provider_name: str
    model: str
    name: str
    effort: str = ""
    selected_at: str = ""

    @property
    def key(self) -> tuple[str, str]:
        return (self.provider, self.model)

    @property
    def source_label(self) -> str:
        return PROVIDER_LABELS.get(self.provider, self.provider_name or self.provider)

    @property
    def display_label(self) -> str:
        return " ".join(
            part
            for part in (
                self.name,
                self.effort.capitalize() if self.effort else "",
            )
            if part
        )

    def to_dict(self) -> dict:
        return {
            "provider": self.provider,
            "provider_name": self.provider_name,
            "model": self.model,
            "name": self.name,
            "reasoning_effort": self.effort,
            "selected_at": self.selected_at,
        }

    @classmethod
    def from_dict(cls, data: object) -> "ModelSelection | None":
        if not isinstance(data, dict):
            return None
        provider = str(data.get("provider") or "").strip()
        model = str(data.get("model") or "").strip()
        if not provider or not model:
            return None
        return cls(
            provider=provider,
            provider_name=str(data.get("provider_name") or ""),
            model=model,
            name=str(data.get("name") or model),
            effort=str(data.get("reasoning_effort") or ""),
            selected_at=str(data.get("selected_at") or ""),
        )


@dataclass(frozen=True)
class TaskAssessment:
    level: str  # none | light | medium | heavy
    label: str
    source_count: int
    text_chars: int
    binary_bytes: int
    image_count: int
    lint_errors: bool
    summary: str


@dataclass(frozen=True)
class Recommendation:
    option: ModelOption
    effort: str
    reason: str
    score: int
    strength: int
    cost: int


# ---------------------------------------------------------------------------
# 目录解析与缓存
# ---------------------------------------------------------------------------


def provider_label(provider_id: str, fallback: str = "") -> str:
    return PROVIDER_LABELS.get(provider_id, fallback or provider_id)


def _clean_id(value: object) -> str:
    text = str(value or "").strip()
    if len(text) > 200 or any(ord(char) < 32 for char in text):
        return ""
    return text


def _string_list(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    result: list[str] = []
    for item in value:
        text = _clean_id(item)
        if text and text not in result:
            result.append(text)
    return result


def normalize_probe_result(payload: object, *, detected_at: str | None = None) -> dict:
    """把探针返回的 groups 规范成可缓存、可测试的目录结构。"""
    now = detected_at or time.strftime("%Y-%m-%dT%H:%M:%S")
    groups: list[dict] = []
    failures: list[dict] = []
    if not isinstance(payload, dict):
        return {
            "version": 1,
            "detected_at": now,
            "groups": [],
            "failures": [],
            "error": "模型目录返回值不是对象。",
        }
    for raw_group in payload.get("groups", []) or []:
        if not isinstance(raw_group, dict):
            continue
        provider = _clean_id(raw_group.get("id"))
        provider_name = _clean_id(raw_group.get("name")) or provider
        if not provider:
            continue
        models: list[dict] = []
        seen: set[str] = set()
        for raw_model in raw_group.get("models", []) or []:
            if not isinstance(raw_model, dict):
                continue
            model_id = _clean_id(raw_model.get("id"))
            if not model_id or model_id in seen:
                continue
            seen.add(model_id)
            name = str(raw_model.get("name") or model_id).strip() or model_id
            reasoning = raw_model.get("reasoning")
            efforts: list[str] = []
            default_effort = ""
            if isinstance(reasoning, dict):
                for effort in reasoning.get("efforts", []) or []:
                    if isinstance(effort, dict):
                        effort_id = _clean_id(effort.get("id"))
                        if effort_id and effort_id not in efforts:
                            efforts.append(effort_id)
                candidate = _clean_id(reasoning.get("defaultEffort") or reasoning.get("default_effort"))
                if candidate in efforts:
                    default_effort = candidate
            modalities = _string_list(raw_model.get("input_modalities")) or ["text"]
            context_window = raw_model.get("context_window")
            max_tokens = raw_model.get("default_max_tokens")
            models.append(
                {
                    "id": model_id,
                    "name": name,
                    "description": str(raw_model.get("description") or ""),
                    "efforts": efforts,
                    "default_effort": default_effort,
                    "input_modalities": modalities,
                    "context_window": int(context_window) if isinstance(context_window, (int, float)) else 0,
                    "max_output_tokens": int(max_tokens) if isinstance(max_tokens, (int, float)) else 0,
                }
            )
        if models:
            groups.append(
                {
                    "id": provider,
                    "name": provider_name,
                    "source_label": provider_label(provider, provider_name),
                    "models": models,
                }
            )
    for raw_failure in payload.get("failures", []) or []:
        if isinstance(raw_failure, dict) and raw_failure.get("id"):
            failures.append(
                {
                    "id": str(raw_failure.get("id")),
                    "name": str(raw_failure.get("name") or ""),
                    "message": str(raw_failure.get("message") or ""),
                }
            )
    catalog = {
        "version": 1,
        "detected_at": now,
        "groups": groups,
        "failures": failures,
    }
    if payload.get("error"):
        catalog["error"] = str(payload.get("error"))
    return catalog


def _cache_path(vault: Path) -> Path:
    return Path(vault) / ".llmwiki" / MODEL_CACHE_FILE


def save_catalog(vault: Path, catalog: dict) -> None:
    path = _cache_path(vault)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        json.dumps(catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    os.replace(temporary, path)


def load_catalog(vault: Path) -> dict | None:
    try:
        data = json.loads(_cache_path(vault).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("groups"), list):
        return None
    return data


def catalog_options(catalog: dict | None) -> list[ModelOption]:
    options: list[ModelOption] = []
    if not isinstance(catalog, dict):
        return options
    for group in catalog.get("groups", []) or []:
        if not isinstance(group, dict):
            continue
        provider = str(group.get("id") or "")
        provider_name = str(group.get("name") or provider)
        for item in group.get("models", []) or []:
            if not isinstance(item, dict):
                continue
            model = str(item.get("id") or "")
            if not provider or not model:
                continue
            options.append(
                ModelOption(
                    provider=provider,
                    provider_name=provider_name,
                    model=model,
                    name=str(item.get("name") or model),
                    description=str(item.get("description") or ""),
                    efforts=tuple(str(x) for x in item.get("efforts", []) or []),
                    default_effort=str(item.get("default_effort") or ""),
                    input_modalities=tuple(str(x) for x in item.get("input_modalities", []) or ["text"]),
                    context_window=int(item.get("context_window") or 0),
                    max_output_tokens=int(item.get("max_output_tokens") or 0),
                )
            )
    return options


def find_option(catalog: dict | None, provider: str, model: str) -> ModelOption | None:
    for option in catalog_options(catalog):
        if option.provider == provider and option.model == model:
            return option
    return None


# ---------------------------------------------------------------------------
# 模型选择持久化
# ---------------------------------------------------------------------------


def _config_path(vault: Path) -> Path:
    return Path(vault) / ".llmwiki" / CONFIG_FILE


def load_config(vault: Path) -> dict:
    try:
        data = json.loads(_config_path(vault).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_config(vault: Path, data: dict) -> None:
    path = _config_path(vault)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    os.replace(temporary, path)


def load_model_selection(vault: Path) -> ModelSelection | None:
    return ModelSelection.from_dict(load_config(vault).get("model_selection"))


def save_model_selection(vault: Path, selection: ModelSelection) -> None:
    data = load_config(vault)
    stamped = ModelSelection(
        provider=selection.provider,
        provider_name=selection.provider_name,
        model=selection.model,
        name=selection.name,
        effort=selection.effort,
        selected_at=time.strftime("%Y-%m-%dT%H:%M:%S"),
    )
    data["model_selection"] = stamped.to_dict()
    save_config(vault, data)


def clear_model_selection(vault: Path) -> None:
    data = load_config(vault)
    if "model_selection" in data:
        del data["model_selection"]
        save_config(vault, data)


# ---------------------------------------------------------------------------
# 思考档位与模型族
# ---------------------------------------------------------------------------


def default_effort_for(option: ModelOption) -> str:
    if option.default_effort and option.default_effort in option.efforts:
        return option.default_effort
    for candidate in ("high", "medium", "xhigh", "low"):
        if candidate in option.efforts:
            return candidate
    return option.efforts[0] if option.efforts else ""


def selection_for(option: ModelOption, effort: str | None = None) -> ModelSelection:
    value = default_effort_for(option) if effort is None else effort
    if option.efforts and value not in option.efforts:
        value = default_effort_for(option)
    return ModelSelection(
        provider=option.provider,
        provider_name=option.provider_name,
        model=option.model,
        name=option.name,
        effort=value,
    )


def option_for_selection(catalog: dict | None, selection: ModelSelection | None) -> ModelOption | None:
    if selection is None:
        return None
    return find_option(catalog, selection.provider, selection.model)


def model_family(option: ModelOption) -> str:
    text = f"{option.provider} {option.name} {option.model}".lower()
    if "deepseek" in text:
        return "deepseek"
    if "qwen" in text:
        return "qwen"
    if "glm" in text or "zhipu" in text:
        return "glm"
    return "other"


def model_profile(option: ModelOption) -> dict:
    """已知模型的保守画像：strength 1..4，cost 1..3；未知模型按名称兜底。"""
    text = f"{option.name} {option.model}".lower()
    strength = 2
    cost = 1
    score = 50
    if "deepseek" in text:
        if "flash" in text:
            strength, cost = 2, 1
            score = 78
            if "v4.1" in text or "v4.1" in option.model:
                score += 8
            if "0731" in text or "1017" in text:
                score -= 4
        elif "pro" in text:
            strength, cost = 4, 3
            score = 84
            if "0813" in text:
                score += 8
        else:
            score = 62
    elif "qwen" in text:
        if "flash" in text:
            strength, cost = 2, 1
            score = 60
            if "3.8" in text:
                score += 6
            elif "3.6" in text:
                score -= 8
        elif "max" in text:
            strength, cost = 4, 3
            score = 68
            if "qwen4" in text:
                score += 3
            elif "3.7" in text:
                score -= 8
        else:
            strength, cost = 3, 2
            score = 56
    elif "glm" in text:
        strength, cost = 4, 3
        score = 66 if "5.3" in text else 56
    else:
        if any(word in text for word in ("pro", "max", "opus", "ultra")):
            strength, cost, score = 4, 3, 62
        elif "flash" in text or "mini" in text or "lite" in text:
            strength, cost, score = 2, 1, 54
    return {"strength": strength, "cost": cost, "score": score}


def adaptation_prompt(option: ModelOption) -> str:
    """模型族提示包：只在已知容易漂移的模型族上追加，不复制核心规则。"""
    family = model_family(option)
    if family == "deepseek":
        return ""
    family_label = {"qwen": "Qwen", "glm": "GLM"}.get(family, option.name)
    return (
        "\n\n[模型适配检查 · "
        + family_label
        + "]\n"
        "本次由 Lexi 自动整理。请把下面的校验当成硬性完成条件，不要只给计划或总结：\n"
        "1. 实际使用文件工具写入 wiki 文件，不要只输出内容。\n"
        "2. 每个页面必须有合法 YAML frontmatter（title、description、date、tags），不要写 H1。\n"
        "3. 每一条事实性陈述必须有脚注；脚注只能引用 sources/ 中真实存在的完整文件名；脚注定义一行一条并连续编号、放在页尾。\n"
        "4. 修改后必须运行 python tools/llmwiki.py lint，并修完所有 error；只有 lint 通过且所有新增/变更来源都处理完，才运行 mark --all-changed。\n"
        "[模型适配检查结束]\n"
    )


# ---------------------------------------------------------------------------
# 任务量 / 难度评估与推荐
# ---------------------------------------------------------------------------

_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
_TEXT_SUFFIXES = {".md", ".txt", ".json", ".jsonl", ".yaml", ".yml", ".csv", ".tsv", ".html", ".htm", ".xml", ".py", ".js", ".ts", ".tex", ".rst"}


def assess_sources(paths: list[Path], lint_errors: bool = False) -> TaskAssessment:
    """按可解释的文件信号估算任务量，不读取模型内部状态。"""
    text_chars = 0
    binary_bytes = 0
    image_count = 0
    for path in paths:
        path = Path(path)
        suffix = path.suffix.lower()
        try:
            size = path.stat().st_size
        except OSError:
            continue
        if suffix in _IMAGE_SUFFIXES:
            image_count += 1
            binary_bytes += size
        elif suffix in _TEXT_SUFFIXES:
            try:
                text_chars += len(path.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                binary_bytes += size
        else:
            binary_bytes += size

    count = len(paths)
    if count == 0:
        level = "light" if lint_errors else "none"
        label = "仅修复 lint" if lint_errors else "当前没有待整理来源"
    elif (
        count <= 2
        and text_chars <= 30_000
        and binary_bytes <= 300_000
        and not lint_errors
        and image_count == 0
    ):
        level, label = "light", "轻量"
    elif (
        count <= 8
        and text_chars <= 150_000
        and binary_bytes <= 1_500_000
    ):
        level, label = "medium", "中等"
    else:
        level, label = "heavy", "繁重"

    pieces: list[str] = []
    if count:
        pieces.append(f"{count} 个来源")
    if text_chars:
        rounded = max(100, int(round(text_chars / 100.0)) * 100)
        pieces.append(f"纯文本约 {rounded:,} 字")
    if binary_bytes:
        if binary_bytes >= 1024 * 1024:
            pieces.append(f"其他文件约 {binary_bytes / (1024 * 1024):.1f} MB")
        else:
            pieces.append(f"其他文件约 {max(1, binary_bytes // 1024)} KB")
    if image_count:
        pieces.append(f"含 {image_count} 张图片")
    if lint_errors:
        pieces.append("lint 有错误")
    elif count:
        pieces.append("lint 通过")
    summary = "，".join(pieces) if pieces else "没有待整理内容"
    return TaskAssessment(
        level=level,
        label=label,
        source_count=count,
        text_chars=text_chars,
        binary_bytes=binary_bytes,
        image_count=image_count,
        lint_errors=bool(lint_errors),
        summary=summary,
    )


def _task_phrase(assessment: TaskAssessment) -> str:
    if assessment.level == "none":
        return "当前没有待整理来源，按一般整理任务估算"
    if assessment.level == "light" and assessment.source_count == 0:
        return f"{assessment.summary}，属于小范围修复"
    return f"本次待整理 {assessment.summary}，属于{assessment.label}任务"


def recommend_model(catalog: dict | None, assessment: TaskAssessment) -> Recommendation | None:
    """在用户已有的模型中给一个可解释的推荐；只建议、不修改选择。"""
    options = catalog_options(catalog)
    if not options:
        return None
    candidates = options
    if assessment.image_count:
        vision = [option for option in options if "image" in option.input_modalities]
        if vision:
            candidates = vision
    profiles = [(option, model_profile(option)) for option in candidates]
    if assessment.level in ("none", "light", "medium"):
        pool = [item for item in profiles if item[1]["strength"] >= 2 and item[1]["cost"] <= 2]
        if not pool:
            pool = profiles
        best_option, best = max(
            pool,
            key=lambda pair: (
                pair[1]["score"],
                -pair[1]["cost"],
                -options.index(pair[0]),
            ),
        )
        if best["cost"] <= 1:
            why = "这类任务用 Flash 级模型就足够，速度快、成本较低；Pro/Max 的额外成本不值得。"
        else:
            why = "当前可用列表里没有更轻的 Flash 级模型，这个选项是较稳妥的平衡。"
    else:
        pool = [item for item in profiles if item[1]["strength"] >= 3]
        if not pool:
            pool = profiles
        best_option, best = max(
            pool,
            key=lambda pair: (
                pair[1]["strength"],
                pair[1]["score"],
                -pair[1]["cost"],
                -options.index(pair[0]),
            ),
        )
        why = "来源多或体量大，需要更强的长文综合和稳定性；这个模型适合承担这种任务，但会消耗更多 Token Plan/账号额度。"
    effort = default_effort_for(best_option)
    reason = (
        f"{_task_phrase(assessment)}。\n"
        f"推荐 {best_option.name}{(' ' + effort.capitalize()) if effort else ''}（{best_option.source_label}）：{why}"
    )
    return Recommendation(
        option=best_option,
        effort=effort,
        reason=reason,
        score=int(best["score"]),
        strength=int(best["strength"]),
        cost=int(best["cost"]),
    )


# ---------------------------------------------------------------------------
# DSH 实时候选目录探针
# ---------------------------------------------------------------------------


def probe_catalog(
    command_prefix: list[str],
    env: dict[str, str],
    cwd: Path,
    overlay_text: str = "",
    *,
    timeout: float = 30.0,
) -> dict:
    """启动一个短暂 DSH headless 组合，从 llm 注册表读实际可用模型。

    command_prefix 不含 --patch/--json，是 DSH 的 Electron + cli.js + profile 部分。
    不发送模型请求；stdin 保持打开，拿到探针输出后结束整个进程树。
    """
    import lexi_jobs

    root = Path(tempfile.mkdtemp(prefix="lexi-model-probe-"))
    output = root / "catalog.json"
    process: subprocess.Popen[str] | None = None
    try:
        plugin = root / "probe.mjs"
        plugin.write_text(PROBE_PLUGIN_SOURCE, encoding="utf-8")
        patch = root / "probe.patch.yml"
        patch.write_text(
            "- insert:\n"
            "    - id: lexi-model-probe\n"
            f"      name: {json.dumps(plugin.as_posix(), ensure_ascii=False)}\n",
            encoding="utf-8",
        )
        cmd = [*command_prefix]
        if overlay_text:
            compat = root / "compat.yml"
            compat.write_text(overlay_text, encoding="utf-8")
            cmd.extend(["--patch", str(compat)])
        cmd.extend(["--patch", str(patch), "--json", "-"])
        env = dict(env)
        env[PROBE_OUTPUT_ENV] = str(output)
        process = subprocess.Popen(
            cmd,
            cwd=str(cwd),
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        deadline = time.monotonic() + max(5.0, float(timeout))
        while time.monotonic() < deadline:
            if output.is_file():
                break
            if process.poll() is not None:
                break
            time.sleep(0.2)
        if not output.is_file():
            diagnostic = ""
            if process.poll() is not None and process.stderr is not None:
                try:
                    diagnostic = process.stderr.read()[-600:].strip()
                except Exception:
                    diagnostic = ""
            raise ModelCatalogError(
                "DSH 没有返回可用模型列表。"
                + (f"诊断：{diagnostic}" if diagnostic else "请稍后刷新重试。")
            )
        try:
            payload = json.loads(output.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ModelCatalogError(f"模型列表返回值无法解析：{exc}") from exc
        catalog = normalize_probe_result(payload)
        if catalog.get("error"):
            raise ModelCatalogError(f"模型列表探针失败：{catalog['error']}")
        if not catalog.get("groups"):
            failure_text = "；".join(
                str(item.get("message") or item.get("id") or "")
                for item in catalog.get("failures", [])
            )
            raise ModelCatalogError(
                "没有检测到任何可用模型。" + failure_text
            )
        return catalog
    finally:
        if process is not None:
            try:
                if process.stdin is not None:
                    process.stdin.close()
            except Exception:
                pass
            try:
                lexi_jobs.kill_process_tree(process)
            except Exception:
                pass
            try:
                process.wait(timeout=5)
            except Exception:
                pass
        import shutil

        try:
            shutil.rmtree(root, ignore_errors=True)
        except Exception:
            pass


def has_valid_model_path(value: str) -> bool:
    return bool(value) and bool(_MODEL_PATH_RE.fullmatch(value))
