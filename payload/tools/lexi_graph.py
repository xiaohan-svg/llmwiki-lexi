#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 wiki 的 Markdown 双链计算一次任务前后的“知识增量地图”。

它不是 AI 的思维链：节点是 wiki 页面，边是页面里的 [[双链]]。快照在任务开始前
已有；成功后比较 before/after 就能得到新增/更新页面与新增/变化的连线，供 Lexi
的结果页展示。只读 wiki，不修改 Obsidian 配置，也不把地图写进知识本身。
"""

from __future__ import annotations

import hashlib
import json
import os
import posixpath
import re
import time
from pathlib import Path, PurePosixPath

WIKILINK_RE = re.compile(r"\[\[([^\[\]\n]+?)\]\]")
_FENCED_RE = re.compile(r"```.*?```|~~~.*?~~~", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`[^`\n]*`")
_TITLE_RE = re.compile(r"^\s*title\s*:\s*(.+?)\s*$", re.MULTILINE)


def _strip_nonpage(text: str) -> str:
    text = _FENCED_RE.sub("", text)
    text = _INLINE_CODE_RE.sub("", text)
    return text


def _title_from_text(path: Path, text: str) -> str:
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            block = text[3:end]
            match = _TITLE_RE.search(block)
            if match:
                value = match.group(1).strip().strip("'\"")
                if value:
                    return value
    return path.stem


def _clean_target(raw: str) -> str:
    target = raw.split("|", 1)[0]
    target = target.split("#", 1)[0].strip()
    return target


def _resolve_link(source_id: str, raw_target: str, node_ids: set[str]) -> str | None:
    target = _clean_target(raw_target).replace("\\", "/").strip()
    if not target or "://" in target or target.startswith("mailto:"):
        return None
    if target.startswith("wiki/"):
        target = target[5:]
    if target.startswith("/"):
        target = target.lstrip("/")
        if target.startswith("wiki/"):
            target = target[5:]
    if target.endswith(".md"):
        target = target[:-3]
    if target.startswith("./") or target.startswith("../"):
        base = posixpath.dirname(source_id)
        target = posixpath.normpath(posixpath.join(base, target))
    target = target.strip("/")
    if target in node_ids:
        return target
    # Obsidian 允许只用文件名；仅在唯一时接受，避免歧义误连。
    candidates = [
        node_id
        for node_id in node_ids
        if node_id.split("/")[-1] == target or node_id.endswith("/" + target)
    ]
    if len(candidates) == 1:
        return candidates[0]
    return None


def scan_wiki(wiki_dir: Path) -> dict:
    """返回 {'nodes': {id: {title, hash, path}}, 'edges': [[source,target],...]}。"""
    wiki_dir = Path(wiki_dir)
    texts: dict[str, str] = {}
    nodes: dict[str, dict] = {}
    if wiki_dir.is_dir():
        for path in sorted(wiki_dir.rglob("*.md")):
            if not path.is_file():
                continue
            relative = path.relative_to(wiki_dir).as_posix()
            node_id = relative[:-3] if relative.endswith(".md") else relative
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            texts[node_id] = text
            nodes[node_id] = {
                "title": _title_from_text(path, text),
                "hash": hashlib.sha256(text.encode("utf-8", "replace")).hexdigest(),
                "path": f"wiki/{relative}",
            }
    node_ids = set(texts)
    edges: set[tuple[str, str]] = set()
    for source_id, text in texts.items():
        for match in WIKILINK_RE.finditer(_strip_nonpage(text)):
            target = _resolve_link(source_id, match.group(1), node_ids)
            if target is not None and target != source_id:
                edges.add((source_id, target))
    return {"nodes": nodes, "edges": sorted(edges)}


def build_map(before: dict, after: dict, *, job_id: str = "", max_focus_nodes: int = 80) -> dict:
    """比较两个 scan_wiki 结果，返回可直接保存/展示的增量图数据。"""
    before_nodes = set(before.get("nodes", {}))
    after_nodes = set(after.get("nodes", {}))
    before_edges = {tuple(edge) for edge in before.get("edges", [])}
    after_edges = {tuple(edge) for edge in after.get("edges", [])}
    added = sorted(after_nodes - before_nodes)
    removed = sorted(before_nodes - after_nodes)
    updated = sorted(
        node_id
        for node_id in before_nodes & after_nodes
        if before["nodes"][node_id].get("hash") != after["nodes"][node_id].get("hash")
    )
    added_edges = sorted(after_edges - before_edges)
    removed_edges = sorted(before_edges - after_edges)
    changed = set(added) | set(updated) | set(removed)

    neighbors: set[str] = set()
    for source, target in before_edges | after_edges:
        if source in changed:
            neighbors.add(target)
        if target in changed:
            neighbors.add(source)
    focus = set(changed) | (neighbors - changed)
    if len(focus) > max_focus_nodes:
        degree: dict[str, int] = {}
        for source, target in before_edges | after_edges:
            degree[source] = degree.get(source, 0) + 1
            degree[target] = degree.get(target, 0) + 1
        keep_neighbors = sorted(neighbors - changed, key=lambda item: (-degree.get(item, 0), item))
        focus = set(changed) | set(keep_neighbors[: max(0, max_focus_nodes - len(changed))])

    def node_status(node_id: str) -> str:
        if node_id in added:
            return "new"
        if node_id in updated:
            return "updated"
        if node_id in removed:
            return "removed"
        return "existing"

    all_nodes = dict(before.get("nodes", {}))
    all_nodes.update(after.get("nodes", {}))
    nodes = []
    for node_id in sorted(focus):
        info = all_nodes[node_id]
        nodes.append(
            {
                "id": node_id,
                "title": info.get("title") or node_id.split("/")[-1],
                "status": node_status(node_id),
            }
        )
    edges = []
    for source, target in sorted(before_edges | after_edges):
        if source not in focus or target not in focus:
            continue
        if (source, target) in after_edges and (source, target) not in before_edges:
            status = "new"
        elif (source, target) in before_edges and (source, target) not in after_edges:
            status = "removed"
        else:
            status = "existing"
        edges.append({"source": source, "target": target, "status": status})

    summary = {
        "added_pages": len(added),
        "updated_pages": len(updated),
        "removed_pages": len(removed),
        "added_links": len(added_edges),
        "removed_links": len(removed_edges),
        "nodes_in_map": len(nodes),
    }
    return {
        "version": 1,
        "job_id": job_id,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "summary": summary,
        "nodes": nodes,
        "edges": edges,
        "added_pages": [
            {"id": node_id, "title": after["nodes"][node_id].get("title") or node_id}
            for node_id in added
        ],
        "updated_pages": [
            {"id": node_id, "title": after["nodes"][node_id].get("title") or node_id}
            for node_id in updated
        ],
        "removed_pages": [
            {"id": node_id, "title": before["nodes"][node_id].get("title") or node_id}
            for node_id in removed
        ],
        "added_links": [
            {"source": source, "target": target,
             "source_title": after["nodes"].get(source, {}).get("title", source),
             "target_title": after["nodes"].get(target, {}).get("title", target)}
            for source, target in added_edges
        ],
    }


def save_map(vault: Path, knowledge_map: dict) -> Path:
    folder = Path(vault) / ".llmwiki" / "knowledge-maps"
    folder.mkdir(parents=True, exist_ok=True)
    job_id = re.sub(r"[^A-Za-z0-9_.-]", "_", str(knowledge_map.get("job_id") or "job"))
    path = folder / f"{job_id or 'job'}.json"
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        json.dumps(knowledge_map, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    os.replace(temporary, path)
    return path


def load_map(path: Path | None) -> dict | None:
    if not path:
        return None
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def latest_map_for_job(vault: Path, job_id: str) -> Path | None:
    if not job_id:
        return None
    path = Path(vault) / ".llmwiki" / "knowledge-maps" / f"{re.sub(r'[^A-Za-z0-9_.-]', '_', job_id)}.json"
    return path if path.is_file() else None


def cleanup_maps(vault: Path, keep: int = 30) -> list[str]:
    """只保留最近 keep 个知识地图 JSON；返回被清理的文件名。"""
    folder = Path(vault) / ".llmwiki" / "knowledge-maps"
    try:
        files = [path for path in folder.iterdir() if path.is_file() and path.suffix.lower() == ".json"]
        files.sort(key=lambda path: path.stat().st_mtime, reverse=True)
    except OSError:
        return []
    removed: list[str] = []
    for path in files[max(0, int(keep)):]:
        try:
            path.unlink()
            removed.append(path.name)
        except OSError:
            continue
    return removed
