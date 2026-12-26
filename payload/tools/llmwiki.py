#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LLM Wiki 本地维护工具（Obsidian 原生版）。

只依赖 Python 标准库，提供三个子命令：

    python tools/llmwiki.py scan
    python tools/llmwiki.py lint
    python tools/llmwiki.py mark --all-changed

工作目录自动定位为本脚本所在目录的上一级（即 Obsidian 库根目录）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from dataclasses import dataclass, field
from datetime import date as date_type
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote

VAULT = Path(__file__).resolve().parent.parent
WIKI_DIR = VAULT / "wiki"
SOURCES_DIR = VAULT / "sources"
STATE_FILE = VAULT / ".llmwiki" / "state.json"

ROOT_PAGES = frozenset({"overview.md", "index.md", "readme.md", "log.md", "plan.md"})
LEDGER_PAGES = frozenset({"log.md", "plan.md"})
IGNORED_SOURCE_NAMES = frozenset({".DS_Store", "Thumbs.db", "desktop.ini"})
EXTERNAL_TARGET_PREFIXES = ("http://", "https://", "mailto:", "data:", "obsidian://")

MIN_TAGS = 2
STATE_VERSION = 1


# ---------------------------------------------------------------------------
# 输出与通用工具
# ---------------------------------------------------------------------------


def configure_output() -> None:
    """在被管道/重定向捕获时强制 UTF-8，避免 Windows 控制台代码页导致中文乱码。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            is_tty = stream.isatty()
        except Exception:
            is_tty = False
        if not is_tty:
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (AttributeError, OSError, ValueError):
                pass


def is_hidden(path: Path) -> bool:
    return any(part.startswith(".") for part in path.parts)


def vault_rel(path: Path) -> str:
    return path.resolve().relative_to(VAULT).as_posix()


def list_sources() -> list[Path]:
    if not SOURCES_DIR.is_dir():
        return []
    result: list[Path] = []
    for path in SOURCES_DIR.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(SOURCES_DIR)
        if is_hidden(rel):
            continue
        # assets/ 下是来源附件（例如 DSH 对话中的截图），随来源文件一起保留，
        # 但不作为独立的知识来源参与 scan / 未引用来源检查。
        if any(part.lower() == "assets" for part in rel.parts[:-1]):
            continue
        if path.name in IGNORED_SOURCE_NAMES or path.name.startswith("~$"):
            continue
        result.append(path)
    return sorted(result, key=lambda p: vault_rel(p).lower())


def list_wiki_pages() -> list[Path]:
    if not WIKI_DIR.is_dir():
        return []
    result: list[Path] = []
    for path in WIKI_DIR.rglob("*.md"):
        if not path.is_file():
            continue
        rel = path.relative_to(WIKI_DIR)
        if is_hidden(rel):
            continue
        result.append(path)
    return sorted(result, key=lambda p: vault_rel(p).lower())


def list_vault_files() -> list[Path]:
    result: list[Path] = []
    for path in VAULT.rglob("*"):
        try:
            if not path.is_file():
                continue
            rel = path.relative_to(VAULT)
        except (OSError, ValueError):
            continue
        if is_hidden(rel):
            continue
        result.append(path)
    return sorted(result, key=lambda p: vault_rel(p).lower())


def strip_page_suffix(text: str) -> str:
    cleaned = text.rstrip(" \t\r\n。.;；")
    return _PAGE_SUFFIX_RE.sub("", cleaned).strip()


# ---------------------------------------------------------------------------
# Frontmatter
# ---------------------------------------------------------------------------

_FRONTMATTER_RE = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)


def split_frontmatter(text: str) -> tuple[dict | None, str]:
    if text.startswith("\ufeff"):
        text = text[1:]
    match = _FRONTMATTER_RE.match(text)
    if not match:
        return None, text
    return parse_frontmatter(match.group(1)), text[match.end():]


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1]
    return value.strip()


def _parse_inline_list(value: str) -> list[str]:
    inner = value.strip()
    if inner.startswith("[") and inner.endswith("]"):
        inner = inner[1:-1]
    if not inner.strip():
        return []
    return [item for item in (_unquote(part) for part in inner.split(",")) if item]


def parse_frontmatter(block: str) -> dict:
    data: dict = {}
    lines = block.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            i += 1
            continue
        match = re.match(r"^([A-Za-z0-9_-]+):(.*)$", line)
        if not match:
            i += 1
            continue
        key = match.group(1)
        value = match.group(2).strip()
        if key == "tags":
            if value.startswith("["):
                data[key] = _parse_inline_list(value)
            elif value:
                data[key] = [item for item in (_unquote(p) for p in value.split(",")) if item]
            else:
                items: list[str] = []
                j = i + 1
                while j < len(lines):
                    item_match = re.match(r"^\s*-\s+(.*)$", lines[j])
                    if not item_match:
                        break
                    item = _unquote(item_match.group(1))
                    if item:
                        items.append(item)
                    j += 1
                data[key] = items
                i = j
                continue
        elif key == "aliases":
            if value.startswith("["):
                data[key] = _parse_inline_list(value)
            elif value:
                data[key] = [_unquote(value)]
            else:
                items = []
                j = i + 1
                while j < len(lines):
                    item_match = re.match(r"^\s*-\s+(.*)$", lines[j])
                    if not item_match:
                        break
                    item = _unquote(item_match.group(1))
                    if item:
                        items.append(item)
                    j += 1
                data[key] = items
                i = j
                continue
        else:
            data[key] = _unquote(value)
        i += 1
    return data


# ---------------------------------------------------------------------------
# Markdown 内容剥离
# ---------------------------------------------------------------------------

_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_FENCED_CODE_RE = re.compile(r"(?ms)^[ \t]*(```+|~~~+)[^\n]*\n.*?^[ \t]*\1[ \t]*$")
_INLINE_CODE_RE = re.compile(r"`+[^`\n]*`+")


def _blank(match: re.Match) -> str:
    return "\n" * match.group(0).count("\n")


def strip_noncontent(text: str) -> str:
    """移除 HTML 注释、围栏代码块和行内代码，保留剩余正文用于链接/脚注/引用检查。"""
    text = _HTML_COMMENT_RE.sub(_blank, text)
    text = _FENCED_CODE_RE.sub(_blank, text)
    text = _INLINE_CODE_RE.sub("", text)
    return text


# ---------------------------------------------------------------------------
# 视觉元素
# ---------------------------------------------------------------------------

_MERMAID_FENCE_RE = re.compile(r"(?mi)^[ \t]*(?:`{3,}|~{3,})[ \t]*mermaid\b")
_IMAGE_RE = re.compile(r"!\[\[[^\]]+\]\]|!\[[^\]]*\]\([^)]+\)")
_TABLE_SEPARATOR_RE = re.compile(
    r"(?m)^[ \t]*\|?[ \t]*:?-{3,}:?[ \t]*(?:\|[ \t]*:?-{3,}:?[ \t]*)+\|?[ \t]*$"
)


def has_visual(body: str) -> bool:
    if _MERMAID_FENCE_RE.search(body):
        return True
    visible = strip_noncontent(body)
    return bool(_IMAGE_RE.search(visible) or _TABLE_SEPARATOR_RE.search(visible))


# ---------------------------------------------------------------------------
# 链接与来源解析
# ---------------------------------------------------------------------------


@dataclass
class LinkResolution:
    path: Path | None
    error: str | None = None


class VaultIndex:
    def __init__(self, files: list[Path]):
        self.files = files
        self.by_rel: dict[str, Path] = {}
        self.by_name: dict[str, list[Path]] = {}
        for path in files:
            rel_key = vault_rel(path).lower()
            self.by_rel[rel_key] = path
            self.by_name.setdefault(path.name.lower(), []).append(path)

    def _lookup_candidate(self, candidate: Path) -> Path | None:
        try:
            resolved = candidate.resolve(strict=False)
            rel = resolved.relative_to(VAULT)
        except (OSError, ValueError):
            return None
        if is_hidden(rel):
            return None
        return self.by_rel.get(rel.as_posix().lower())

    def resolve(self, raw_target: str, page_path: Path) -> LinkResolution:
        target = unquote(raw_target.strip())
        target = target.replace("\\", "/")
        if not target:
            return LinkResolution(None, "empty")
        if target.startswith("#") or target.startswith("^"):
            return LinkResolution(page_path)

        # 去掉 Obsidian 的标题/块引用；Markdown 链接的 PDF 页码参数也在这里去除。
        target = target.split("#", 1)[0].split("^", 1)[0].strip()
        if not target:
            return LinkResolution(page_path)

        if target.lower().startswith(EXTERNAL_TARGET_PREFIXES):
            return LinkResolution(None, "external")

        had_leading_slash = target.startswith("/")
        clean = target.lstrip("/")
        if not clean:
            return LinkResolution(None, "not-found")

        candidates: list[Path] = []
        if had_leading_slash:
            candidates.append(VAULT / clean)
        elif clean.startswith("./") or clean.startswith("../"):
            candidates.append(page_path.parent / clean)
        else:
            candidates.append(VAULT / clean)
            candidates.append(page_path.parent / clean)

        has_suffix = bool(Path(clean).suffix)
        for candidate in candidates:
            variants = [candidate]
            if not has_suffix and not clean.endswith("/"):
                variants.append(candidate.with_name(candidate.name + ".md"))
            for variant in variants:
                resolved = self._lookup_candidate(variant)
                if resolved is not None:
                    return LinkResolution(resolved)

        # 最后按文件名解析（Obsidian 的“最短路径”写法），仅当结果唯一时接受。
        basename = Path(clean).name.lower()
        names = [basename]
        if not has_suffix and not clean.endswith("/"):
            names.insert(0, basename + ".md")
        matches: list[Path] = []
        for name in names:
            matches = self.by_name.get(name, [])
            if matches:
                break
        if len(matches) == 1:
            return LinkResolution(matches[0])
        if len(matches) > 1:
            suffix = clean.lower().strip("/")
            filtered = []
            for match in matches:
                rel_lower = vault_rel(match).lower()
                if (
                    rel_lower == suffix
                    or rel_lower.endswith("/" + suffix)
                    or rel_lower.endswith("/" + suffix + ".md")
                ):
                    filtered.append(match)
            if len(filtered) == 1:
                return LinkResolution(filtered[0])
            return LinkResolution(None, "ambiguous")
        return LinkResolution(None, "not-found")


@dataclass
class SourceIndex:
    files: list[Path]
    by_rel: dict[str, Path] = field(default_factory=dict)
    by_name: dict[str, list[Path]] = field(default_factory=dict)

    @classmethod
    def build(cls) -> "SourceIndex":
        files = list_sources()
        index = cls(files=files)
        for path in files:
            index.by_rel[vault_rel(path).lower()] = path
            index.by_name.setdefault(path.name.lower(), []).append(path)
        return index

    def lookup(self, text: str) -> list[Path]:
        raw = unquote(text.strip()).strip("*_` ").replace("\\", "/")
        raw = raw.lstrip("/")
        if raw.startswith("./"):
            raw = raw[2:]
        low = raw.lower()
        keys = [low] if low.startswith("sources/") else ["sources/" + low, low]
        for key in keys:
            if key in self.by_rel:
                return [self.by_rel[key]]
        name = Path(raw).name.lower()
        return self.by_name.get(name, [])


# ---------------------------------------------------------------------------
# 脚注与引用
# ---------------------------------------------------------------------------

_FOOTNOTE_DEF_RE = re.compile(r"^[ \t]*\[\^([^\]]+)\]:[ \t]*(.*)$", re.MULTILINE)
_FOOTNOTE_USE_RE = re.compile(r"\[\^([^\]]+)\](?!:)")
_WIKILINK_START_RE = re.compile(r"^\[\[([^\]]+)\]\](.*)$")
_MARKDOWN_LINK_START_RE = re.compile(r"^\[([^\]]+)\]\(((?:[^()]|\([^()]*\))*)\)(.*)$")
_PAGE_SUFFIX_RE = re.compile(
    r"(?:\s*,\s*p{1,2}\.\s*\d+(?:\s*[-–—]\s*\d+)?|\s*[，,]\s*第\s*\d+(?:\s*[-–—]\s*\d+)?\s*页)\s*$",
    re.IGNORECASE,
)

_WIKILINK_RE = re.compile(r"(!?)\[\[([^\]]+)\]\]")


def extract_wikilinks(content: str) -> list[str]:
    targets: list[str] = []
    for match in _WIKILINK_RE.finditer(content):
        if match.group(1) == "!":
            continue
        # 表格里的别名通常写成 [[路径\|别名]]，先把转义竖线还原再解析。
        inner = match.group(2).replace("\\|", "|")
        target = inner.split("|", 1)[0]
        target = target.split("#", 1)[0].split("^", 1)[0].strip()
        if not target:
            continue
        if target.lower().startswith(EXTERNAL_TARGET_PREFIXES):
            continue
        targets.append(target)
    return targets


def _short(text: str) -> str:
    return text if len(text) <= 80 else text[:77] + "..."


def _parse_citation_definition(
    raw: str,
    page_path: Path,
    source_index: SourceIndex,
    vault_index: VaultIndex,
) -> tuple[str | None, str | None]:
    """返回 (被引用来源在 vault 中的相对路径小写, 错误信息)。"""
    text = raw.strip().strip("*_` ")

    wikilink_match = _WIKILINK_START_RE.match(text)
    if wikilink_match:
        inner = wikilink_match.group(1).replace("\\|", "|")
        parts = inner.split("|", 1)
        target_part = parts[0]
        alias = parts[1].strip() if len(parts) > 1 else ""
        target = target_part.split("#", 1)[0].strip()
        if not target:
            return None, "脚注缺少来源"
        if target.lower().startswith(EXTERNAL_TARGET_PREFIXES):
            return None, f"脚注来源必须是本地文件：{_short(target)}"
        resolved = vault_index.resolve(target, page_path)
        if resolved.error == "ambiguous":
            return None, f"来源链接有歧义：{_short(target)}"
        if resolved.path is None:
            return None, f"来源链接无法解析：{_short(target)}"
        if is_hidden(resolved.path.relative_to(VAULT)):
            return None, f"脚注来源不能位于隐藏目录中：{_short(target)}"
        expected_name = resolved.path.name
        display = alias or expected_name
        if display != expected_name:
            return None, f"脚注标签必须使用完整来源文件名：{expected_name}"
        key = vault_rel(resolved.path).lower()
        if key not in source_index.by_rel:
            return None, f"脚注只能指向 sources/ 中的来源：{_short(target)}"
        return key, None

    markdown_match = _MARKDOWN_LINK_START_RE.match(text)
    if markdown_match:
        label = markdown_match.group(1).strip().strip("*_` ")
        link_target = markdown_match.group(2).strip()
        if link_target.startswith("<") and ">" in link_target:
            link_target = link_target[1:link_target.index(">")]
        else:
            link_target = re.split(r'\s+(?:"|\')', link_target, maxsplit=1)[0].strip()
        if not link_target:
            return None, "脚注缺少来源链接"
        if link_target.lower().startswith(EXTERNAL_TARGET_PREFIXES):
            return None, f"脚注来源必须是本地文件：{_short(link_target)}"
        resolved = vault_index.resolve(link_target, page_path)
        if resolved.error == "ambiguous":
            return None, f"来源链接有歧义：{_short(link_target)}"
        if resolved.path is None:
            return None, f"来源链接无法解析：{_short(link_target)}"
        if is_hidden(resolved.path.relative_to(VAULT)):
            return None, f"脚注来源不能位于隐藏目录中：{_short(link_target)}"
        expected_name = resolved.path.name
        label_clean = label.replace("\\", "/")
        if label_clean != expected_name and not label_clean.endswith("/" + expected_name):
            return None, f"脚注标签必须使用完整来源文件名：{expected_name}（当前为 {_short(label)}）"
        key = vault_rel(resolved.path).lower()
        if key not in source_index.by_rel:
            return None, f"脚注只能指向 sources/ 中的来源：{_short(link_target)}"
        return key, None

    cleaned = strip_page_suffix(text).strip("*_` ")
    if not cleaned:
        return None, "脚注缺少来源文件名"
    matches = source_index.lookup(cleaned)
    if len(matches) == 1:
        return vault_rel(matches[0]).lower(), None
    if len(matches) > 1:
        return None, f"来源文件名不唯一：{_short(cleaned)}"
    return None, f"找不到来源：{_short(cleaned)}"


def _footnotes_at_tail(visible: str) -> bool:
    lines = visible.rstrip().splitlines()
    first_def: int | None = None
    for idx, line in enumerate(lines):
        if _FOOTNOTE_DEF_RE.match(line):
            first_def = idx
            break
    if first_def is None:
        return True
    for line in lines[first_def:]:
        if _FOOTNOTE_DEF_RE.match(line):
            continue
        if not line.strip() or line.startswith((" ", "\t")):
            continue
        return False
    return True


# ---------------------------------------------------------------------------
# lint
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Issue:
    severity: str
    code: str
    path: str
    message: str


@dataclass
class PageParse:
    path: Path
    rel: str
    text: str
    meta: dict | None
    body: str
    visible: str
    is_ledger: bool


def _check_frontmatter(page: PageParse, issues: list[Issue]) -> None:
    if page.meta is None:
        issues.append(
            Issue("error", "missing-frontmatter", page.rel, "wiki 页面缺少 YAML frontmatter")
        )
        return

    title = page.meta.get("title")
    description = page.meta.get("description")
    date_value = page.meta.get("date")
    tags = page.meta.get("tags")

    if not isinstance(title, str) or not title.strip():
        issues.append(Issue("error", "missing-title", page.rel, "frontmatter 缺少 `title`"))
    if not isinstance(description, str) or not description.strip():
        issues.append(
            Issue("warn", "missing-description", page.rel, "frontmatter 缺少 `description`")
        )
    if not isinstance(date_value, str) or not date_value.strip():
        issues.append(Issue("warn", "missing-date", page.rel, "frontmatter 缺少 `date`"))
    else:
        try:
            date_type.fromisoformat(date_value.strip())
        except ValueError:
            issues.append(
                Issue("warn", "invalid-date", page.rel, f"`date` 不是 YYYY-MM-DD 格式：{date_value}")
            )

    if not isinstance(tags, list):
        issues.append(Issue("error", "missing-tags", page.rel, "frontmatter 缺少 `tags`"))
    elif len([tag for tag in tags if str(tag).strip()]) < MIN_TAGS:
        issues.append(
            Issue(
                "warn",
                "too-few-tags",
                page.rel,
                f"frontmatter 的 `tags` 至少需要 {MIN_TAGS} 个标签",
            )
        )


def _check_footnotes_and_citations(
    page: PageParse,
    source_index: SourceIndex,
    vault_index: VaultIndex,
    issues: list[Issue],
    cited_sources: set[str],
) -> None:
    defs = _FOOTNOTE_DEF_RE.findall(page.visible)
    def_ids = [footnote_id for footnote_id, _ in defs]
    used_ids = _FOOTNOTE_USE_RE.findall(page.visible)

    for footnote_id in sorted({fid for fid in def_ids if def_ids.count(fid) > 1}):
        issues.append(
            Issue(
                "error",
                "duplicate-footnote",
                page.rel,
                f"脚注 `^{footnote_id}` 被定义了多次",
            )
        )

    for footnote_id in sorted(set(used_ids) - set(def_ids)):
        issues.append(
            Issue(
                "error",
                "footnote-without-definition",
                page.rel,
                f"脚注 `^{footnote_id}` 被引用但没有定义",
            )
        )

    for footnote_id in sorted(set(def_ids) - set(used_ids)):
        issues.append(
            Issue(
                "warn",
                "unused-footnote-definition",
                page.rel,
                f"脚注 `^{footnote_id}` 已定义但正文没有引用",
            )
        )

    if not _footnotes_at_tail(page.visible):
        issues.append(
            Issue(
                "warn",
                "footnotes-not-at-tail",
                page.rel,
                "脚注定义应集中在页面末尾",
            )
        )

    for footnote_id, raw in defs:
        cited, error = _parse_citation_definition(raw, page.path, source_index, vault_index)
        if error:
            issues.append(
                Issue(
                    "error",
                    "unresolved-citation",
                    page.rel,
                    f"脚注 `^{footnote_id}` 无法解析来源：{error}",
                )
            )
        elif cited:
            cited_sources.add(cited)


def _check_links(
    page: PageParse,
    vault_index: VaultIndex,
    wiki_pages_by_path: dict[Path, PageParse],
    incoming: dict[Path, set[Path]],
    issues: list[Issue],
) -> None:
    raw_links = extract_wikilinks(page.visible)
    for target in raw_links:
        resolved = vault_index.resolve(target, page.path)
        if resolved.error == "ambiguous":
            issues.append(
                Issue(
                    "error",
                    "ambiguous-link",
                    page.rel,
                    f"内部链接 `{target}` 有多个同名目标，请使用完整路径",
                )
            )
            continue
        if resolved.error == "external":
            continue
        if resolved.path is None:
            issues.append(
                Issue(
                    "error",
                    "dangling-link",
                    page.rel,
                    f"内部链接 `{target}` 找不到目标",
                )
            )
            continue
        target_page = wiki_pages_by_path.get(resolved.path.resolve())
        if target_page is not None and target_page.path.resolve() != page.path.resolve():
            incoming.setdefault(target_page.path.resolve(), set()).add(page.path.resolve())


def lint_vault() -> int:
    source_index = SourceIndex.build()
    vault_index = VaultIndex(list_vault_files())
    issues: list[Issue] = []

    if not WIKI_DIR.is_dir():
        issues.append(Issue("error", "missing-overview", "wiki/overview.md", "缺少 wiki 目录"))
    elif not (WIKI_DIR / "overview.md").is_file():
        issues.append(Issue("error", "missing-overview", "wiki/overview.md", "缺少总枢纽页 overview.md"))

    pages: list[PageParse] = []
    for path in list_wiki_pages():
        text = path.read_text(encoding="utf-8", errors="replace")
        meta, body = split_frontmatter(text)
        rel_wiki = path.relative_to(WIKI_DIR).as_posix()
        pages.append(
            PageParse(
                path=path,
                rel=vault_rel(path),
                text=text,
                meta=meta,
                body=body,
                visible=strip_noncontent(body),
                is_ledger=rel_wiki in LEDGER_PAGES,
            )
        )

    wiki_pages_by_path = {page.path.resolve(): page for page in pages}
    incoming: dict[Path, set[Path]] = {}
    cited_sources: set[str] = set()

    for page in pages:
        if not page.is_ledger:
            _check_frontmatter(page, issues)
            _check_footnotes_and_citations(
                page, source_index, vault_index, issues, cited_sources
            )
            if not has_visual(page.body):
                issues.append(
                    Issue(
                        "warn",
                        "page-without-visual",
                        page.rel,
                        "页面没有 Mermaid、表格或图片等视觉元素",
                    )
                )
        _check_links(page, vault_index, wiki_pages_by_path, incoming, issues)

    if len(pages) > 1:
        for page in pages:
            rel_wiki = page.path.relative_to(WIKI_DIR).as_posix()
            if rel_wiki in ROOT_PAGES:
                continue
            if not incoming.get(page.path.resolve()):
                issues.append(
                    Issue(
                        "warn",
                        "orphan-page",
                        page.rel,
                        "页面没有来自其他 wiki 页面的入链",
                    )
                )

    for source in source_index.files:
        key = vault_rel(source).lower()
        if key not in cited_sources:
            issues.append(
                Issue(
                    "warn",
                    "uncited-source",
                    vault_rel(source),
                    "来源尚未被任何 wiki 页面引用",
                )
            )

    # 去重并排序，保证输出稳定。
    unique: list[Issue] = []
    seen: set[tuple[str, str, str, str]] = set()
    for issue in issues:
        marker = (issue.severity, issue.code, issue.path, issue.message)
        if marker not in seen:
            seen.add(marker)
            unique.append(issue)
    unique.sort(key=lambda item: (item.path.lower(), item.severity != "error", item.code, item.message))

    errors = [issue for issue in unique if issue.severity == "error"]
    warnings = [issue for issue in unique if issue.severity == "warn"]
    print(
        f"LLM Wiki lint：检查 {len(pages)} 个页面，"
        f"{len(errors)} 个错误，{len(warnings)} 个警告。"
    )
    if not unique:
        print("检查通过。")
        return 0
    if errors:
        print("\n错误（必须修复）：")
        for issue in errors:
            print(f"- [{issue.code}] {issue.path} — {issue.message}")
    if warnings:
        print("\n警告（维护债务）：")
        for issue in warnings:
            print(f"- [{issue.code}] {issue.path} — {issue.message}")
    return 1 if errors else 0


# ---------------------------------------------------------------------------
# scan / mark
# ---------------------------------------------------------------------------


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _source_info(path: Path, cached: dict | None = None, force_hash: bool = False) -> dict:
    stat = path.stat()
    if (
        not force_hash
        and isinstance(cached, dict)
        and cached.get("sha256")
        and cached.get("size") == stat.st_size
        and cached.get("mtime_ns") == stat.st_mtime_ns
    ):
        digest = cached["sha256"]
    else:
        digest = sha256_file(path)
    return {
        "sha256": digest,
        "size": stat.st_size,
        "mtime_ns": stat.st_mtime_ns,
    }


def load_state() -> dict:
    if not STATE_FILE.is_file():
        return {"version": STATE_VERSION, "sources": {}}
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"无法读取 .llmwiki/state.json：{exc}") from exc
    if not isinstance(data, dict):
        raise RuntimeError(".llmwiki/state.json 顶层必须是 JSON 对象")
    if not isinstance(data.get("sources", {}), dict):
        raise RuntimeError(".llmwiki/state.json 的 sources 必须是 JSON 对象")
    data.setdefault("version", STATE_VERSION)
    data.setdefault("sources", {})
    return data


def save_state(state: dict) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    temp_file = STATE_FILE.with_suffix(".json.tmp")
    payload = json.dumps(state, ensure_ascii=False, indent=2) + "\n"
    temp_file.write_text(payload, encoding="utf-8")
    os.replace(temp_file, STATE_FILE)


def compute_changes(force_hash: bool = False) -> tuple[dict, dict[str, Path], list[str], list[str], list[str], list[str]]:
    state = load_state()
    records = state.get("sources", {})
    current = {vault_rel(path): path for path in list_sources()}
    infos: dict[str, dict] = {}
    for rel, path in current.items():
        infos[rel] = _source_info(path, records.get(rel), force_hash=force_hash)

    new: list[str] = []
    modified: list[str] = []
    unchanged: list[str] = []
    for rel in sorted(current, key=str.lower):
        old = records.get(rel)
        if not isinstance(old, dict):
            new.append(rel)
        elif old.get("sha256") != infos[rel]["sha256"]:
            modified.append(rel)
        else:
            unchanged.append(rel)

    missing = sorted(
        (rel for rel in records if rel not in current),
        key=str.lower,
    )
    return state, current, new, modified, missing, unchanged


def _print_paths(title: str, paths: list[str], marker: str) -> None:
    print(f"\n{title}（{len(paths)}）：")
    for path in paths:
        print(f"  {marker} {path}")


def cmd_scan(args: argparse.Namespace) -> int:
    _state, current, new, modified, missing, unchanged = compute_changes(force_hash=args.rehash)
    print("LLM Wiki 来源扫描")
    print(
        f"当前来源 {len(current)} 个；"
        f"已处理且未变化 {len(unchanged)} 个；"
        f"新增 {len(new)} 个；变更 {len(modified)} 个；缺失 {len(missing)} 个。"
    )
    if new:
        _print_paths("新增", new, "+")
    if modified:
        _print_paths("变更", modified, "~")
    if missing:
        _print_paths("缺失", missing, "-")

    if not current:
        print("\nsources/ 中还没有原始资料。把来源文件放入后重新运行。")
    if not new and not modified:
        print("\n没有新增或变更的来源。")
    if missing:
        print(
            "\n提示：缺失表示文件被移动或删除。不要捏造替代来源；"
            "确认不再需要后，可用 `mark --prune-missing` 清理状态。"
        )
    if new or modified:
        print("\n下一步：按 AGENTS.md 阅读并编译这些来源，然后运行：")
        print("  python tools/llmwiki.py mark --all-changed")
    return 0


def _resolve_source_argument(arg: str, current: dict[str, Path]) -> str:
    raw = arg.strip().replace("\\", "/")
    if not raw:
        raise ValueError("来源路径不能为空")
    for rel in current:
        if rel.lower() == raw.lower().lstrip("/"):
            return rel
    candidate = Path(arg)
    candidates = [candidate] if candidate.is_absolute() else [
        Path.cwd() / candidate,
        VAULT / candidate,
        SOURCES_DIR / candidate,
    ]
    for candidate_path in candidates:
        try:
            if not candidate_path.is_file():
                continue
            rel = "sources/" + candidate_path.resolve().relative_to(SOURCES_DIR.resolve()).as_posix()
        except (OSError, ValueError):
            continue
        for existing in current:
            if existing.lower() == rel.lower():
                return existing
    basename = raw.lstrip("/").split("/")[-1].lower()
    matches = [rel for rel in current if Path(rel).name.lower() == basename]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        raise ValueError(f"来源文件名不唯一，请使用从库根目录开始的完整路径：{arg}")
    raise ValueError(f"找不到 sources/ 下的来源：{arg}")


def cmd_mark(args: argparse.Namespace) -> int:
    if args.all_changed and args.paths:
        raise ValueError("--all-changed 不能和具体来源路径同时使用")
    if not args.all_changed and not args.paths and not args.prune_missing:
        raise ValueError("请提供来源路径，或使用 --all-changed / --prune-missing")

    state, current, new, modified, missing, _unchanged = compute_changes()
    records = state.setdefault("sources", {})
    targets: list[str] = []

    if args.all_changed:
        targets = new + modified

    for raw_path in args.paths:
        rel = _resolve_source_argument(raw_path, current)
        if rel not in targets:
            targets.append(rel)

    if not targets and not (args.prune_missing and missing):
        if args.all_changed:
            print("没有需要标记的新增或变更来源。")
        if args.prune_missing and not missing:
            print("没有需要清理的缺失来源记录。")
        return 0

    now = datetime.now().astimezone().isoformat(timespec="seconds")
    for rel in targets:
        path = current[rel]
        info = _source_info(path, records.get(rel), force_hash=True)
        records[rel] = {
            "sha256": info["sha256"],
            "size": info["size"],
            "mtime_ns": info["mtime_ns"],
            "processed_at": now,
        }
        print(f"已标记为已处理：{rel}")

    if args.prune_missing and missing:
        for rel in missing:
            records.pop(rel, None)
            print(f"已清理缺失记录：{rel}")

    state["version"] = STATE_VERSION
    state["updated_at"] = now
    save_state(state)
    print(f"\n状态已更新：{STATE_FILE.relative_to(VAULT).as_posix()}")
    return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="llmwiki.py",
        description="LLM Wiki 本地维护工具（Obsidian 原生版）",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    scan_parser = subparsers.add_parser("scan", help="扫描新增、变更和缺失的来源")
    scan_parser.add_argument(
        "--rehash",
        action="store_true",
        help="忽略大小和修改时间缓存，强制重新计算 SHA-256",
    )
    scan_parser.set_defaults(func=cmd_scan)

    lint_parser = subparsers.add_parser("lint", help="检查 wiki/ 是否符合 LLM Wiki 规范")
    lint_parser.set_defaults(func=lambda _args: lint_vault())

    mark_parser = subparsers.add_parser("mark", help="将来源标记为已处理")
    mark_parser.add_argument("paths", nargs="*", help="要标记的来源路径（sources/...）")
    mark_parser.add_argument(
        "--all-changed",
        action="store_true",
        help="将所有新增或变更的来源标记为已处理",
    )
    mark_parser.add_argument(
        "--prune-missing",
        action="store_true",
        help="从状态中移除已经缺失的来源记录",
    )
    mark_parser.set_defaults(func=cmd_mark)

    return parser


def main(argv: list[str] | None = None) -> int:
    configure_output()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except RuntimeError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\n已取消。", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
