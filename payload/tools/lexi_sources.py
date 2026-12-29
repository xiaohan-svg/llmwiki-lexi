#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""来源资料处理：PDF / Office / 图片 OCR 抽取、长文分块与重复资料提示。

所有抽取结果只写到 `.llmwiki/extracted/`，不会改动 `sources/` 原件。
引用与脚注仍必须指向原始来源文件；抽取文本只是给模型的阅读辅助。
"""

from __future__ import annotations

import hashlib
import re
import shutil
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path

TEXT_EXTS = {
    ".md", ".markdown", ".txt", ".text", ".rst", ".csv", ".tsv", ".json", ".jsonl",
    ".yaml", ".yml", ".toml", ".ini", ".cfg", ".log", ".xml", ".html", ".htm",
    ".py", ".js", ".ts", ".jsx", ".tsx", ".css", ".tex", ".bib",
}
OCR_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"}
OFFICE_EXTS = {".docx", ".pptx", ".xlsx"}
SUPPORTED_BINARY_EXTS = {".pdf"} | OCR_EXTS | OFFICE_EXTS
EXTRACTED_REL = Path(".llmwiki") / "extracted"
DEFAULT_CHUNK_CHARS = 12000
CHUNK_OVERLAP = 300
_OCR_ENGINE = None


@dataclass
class Extraction:
    text: str = ""
    kind: str = ""
    pages: int = 0
    ocr_pages: int = 0
    warnings: list[str] = field(default_factory=list)


@dataclass
class PreparedSources:
    notes: dict[str, str] = field(default_factory=dict)
    texts: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    extracted: list[str] = field(default_factory=list)
    chunked: list[str] = field(default_factory=list)

    @property
    def summary(self) -> str:
        return (
            f"已抽取 {len(self.extracted)} 个二进制来源，"
            f"长文分块 {len(self.chunked)} 个"
        )


def _read_text(path: Path) -> str:
    data = path.read_bytes()
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "utf-16"):
        try:
            return data.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", errors="replace")


def _ocr_engine():
    global _OCR_ENGINE
    if _OCR_ENGINE is None:
        from rapidocr_onnxruntime import RapidOCR  # type: ignore
        _OCR_ENGINE = RapidOCR()
    return _OCR_ENGINE


def _ocr_text(image) -> str:
    try:
        from PIL import Image as PILImage  # type: ignore
        if isinstance(image, PILImage.Image):
            import numpy as np  # type: ignore

            # RapidOCR 的 ndarray 通道顺序与 OpenCV 一致（BGR）。
            image = np.array(image.convert("RGB"))[:, :, ::-1].copy()
    except ImportError:
        pass
    result, _elapsed = _ocr_engine()(image)
    lines: list[str] = []
    for item in result or []:
        if isinstance(item, (list, tuple)) and len(item) >= 2 and isinstance(item[1], str):
            text = item[1].strip()
            if text:
                lines.append(text)
    return "\n".join(lines)


def _extract_pdf(path: Path, allow_ocr: bool = True) -> Extraction:
    try:
        import pymupdf  # type: ignore
    except Exception as exc:  # pragma: no cover - optional dependency missing
        return Extraction(kind="pdf", warnings=[f"缺少 PyMuPDF，无法抽取 PDF：{exc}"])
    result = Extraction(kind="pdf")
    try:
        document = pymupdf.open(str(path))
    except Exception as exc:
        return Extraction(kind="pdf", warnings=[f"PDF 无法打开：{exc}"])
    try:
        result.pages = len(document)
        page_texts: list[str] = []
        for page_number, page in enumerate(document, start=1):
            try:
                text = (page.get_text("text") or "").strip()
            except Exception as exc:
                text = ""
                result.warnings.append(f"第 {page_number} 页文本读取失败：{exc}")
            if len(text) < 20 and allow_ocr:
                try:
                    pixmap = page.get_pixmap(dpi=150, alpha=False)
                    image = pixmap.pil_image()
                    ocr = _ocr_text(image)
                    if ocr.strip():
                        text = ocr.strip()
                        result.ocr_pages += 1
                except ImportError as exc:
                    if not any("OCR" in item for item in result.warnings):
                        result.warnings.append(
                            f"页面没有可提取文字，且 OCR 组件不可用（{exc}）；扫描页可能为空。"
                        )
                except Exception as exc:  # noqa: BLE001
                    result.warnings.append(f"第 {page_number} 页 OCR 失败：{exc}")
            page_texts.append(f"## 第 {page_number} 页\n\n{text or '（本页没有可用文字）'}")
        result.text = "\n\n".join(page_texts)
    finally:
        document.close()
    return result


def _extract_image(path: Path) -> Extraction:
    result = Extraction(kind="image")
    try:
        from PIL import Image  # type: ignore
        with Image.open(path) as image:
            result.pages = 1
            try:
                result.text = _ocr_text(image.convert("RGB"))
            except ImportError as exc:
                result.warnings.append(f"缺少 RapidOCR/onnxruntime，无法 OCR 图片：{exc}")
            except Exception as exc:  # noqa: BLE001
                result.warnings.append(f"图片 OCR 失败：{exc}")
            if result.text.strip():
                result.ocr_pages = 1
    except Exception as exc:  # noqa: BLE001
        result.warnings.append(f"图片无法打开：{exc}")
    return result


def _extract_docx(path: Path) -> Extraction:
    result = Extraction(kind="docx", pages=1)
    try:
        from docx import Document  # type: ignore
    except Exception as exc:
        result.warnings.append(f"缺少 python-docx，无法抽取 Word：{exc}")
        return result
    try:
        document = Document(str(path))
        lines: list[str] = []
        for paragraph in document.paragraphs:
            text = paragraph.text.strip()
            if not text:
                continue
            style = (paragraph.style.name if paragraph.style else "") or ""
            if style.lower().startswith("heading"):
                lines.append(f"### {text}")
            else:
                lines.append(text)
        for table_index, table in enumerate(document.tables, start=1):
            lines.append(f"\n#### 表格 {table_index}\n")
            for row in table.rows:
                lines.append(" | ".join(cell.text.strip().replace("\n", " ") for cell in row.cells))
        result.text = "\n\n".join(lines) if len(lines) < 2 else "\n".join(lines)
    except Exception as exc:  # noqa: BLE001
        result.warnings.append(f"Word 抽取失败：{exc}")
    return result


def _extract_pptx(path: Path) -> Extraction:
    result = Extraction(kind="pptx")
    try:
        from pptx import Presentation  # type: ignore
    except Exception as exc:
        result.warnings.append(f"缺少 python-pptx，无法抽取 PowerPoint：{exc}")
        return result
    try:
        presentation = Presentation(str(path))
        slides: list[str] = []
        for slide_index, slide in enumerate(presentation.slides, start=1):
            texts: list[str] = []
            for shape in slide.shapes:
                if getattr(shape, "has_text_frame", False):
                    text = shape.text_frame.text.strip()
                    if text:
                        texts.append(text)
                if getattr(shape, "has_table", False):
                    for row in shape.table.rows:
                        texts.append(" | ".join(cell.text.strip() for cell in row.cells))
            slides.append(f"## 第 {slide_index} 页\n\n" + ("\n".join(texts) or "（本页没有文字）"))
        result.pages = len(presentation.slides)
        result.text = "\n\n".join(slides)
    except Exception as exc:  # noqa: BLE001
        result.warnings.append(f"PowerPoint 抽取失败：{exc}")
    return result


def _extract_xlsx(path: Path) -> Extraction:
    result = Extraction(kind="xlsx")
    try:
        import openpyxl  # type: ignore
    except Exception as exc:
        result.warnings.append(f"缺少 openpyxl，无法抽取 Excel：{exc}")
        return result
    try:
        workbook = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
        sheets: list[str] = []
        result.pages = len(workbook.worksheets)
        for sheet in workbook.worksheets:
            lines = [f"## 工作表：{sheet.title}"]
            row_count = 0
            for row in sheet.iter_rows(values_only=True):
                row_count += 1
                if row_count > 2000:
                    result.warnings.append(f"工作表 {sheet.title} 行数超过 2000，后续已截断。")
                    break
                values = ["" if cell is None else str(cell) for cell in row[:80]]
                if any(values):
                    lines.append(" | ".join(values))
            sheets.append("\n".join(lines))
        workbook.close()
        result.text = "\n\n".join(sheets)
    except Exception as exc:  # noqa: BLE001
        result.warnings.append(f"Excel 抽取失败：{exc}")
    return result


def extract_path(path: Path) -> Extraction:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return _extract_pdf(path)
    if suffix in OCR_EXTS:
        return _extract_image(path)
    if suffix == ".docx":
        return _extract_docx(path)
    if suffix == ".pptx":
        return _extract_pptx(path)
    if suffix == ".xlsx":
        return _extract_xlsx(path)
    if suffix in TEXT_EXTS:
        return Extraction(text=_read_text(path), kind="text", pages=1)
    return Extraction(kind=suffix.lstrip("."), warnings=["该来源类型暂不支持自动抽取，请直接读取原文件。"])


def split_text(text: str, max_chars: int = DEFAULT_CHUNK_CHARS, overlap: int = CHUNK_OVERLAP) -> list[str]:
    """按自然边界把长文分成不超过 max_chars 的片段，保留少量重叠。"""
    text = (text or "").strip()
    if not text:
        return []
    if max_chars < 500:
        max_chars = 500
    if len(text) <= max_chars:
        return [text]
    overlap = max(0, min(overlap, max_chars // 5))
    chunks: list[str] = []
    start = 0
    length = len(text)
    while start < length:
        end = min(length, start + max_chars)
        if end < length:
            low = start + max_chars // 2
            candidates = [
                text.rfind("\n\n", low, end),
                text.rfind("\n", low, end),
                text.rfind("。", low, end),
                text.rfind(". ", low, end),
                text.rfind(" ", low, end),
            ]
            boundary = max(candidates)
            if boundary >= low:
                end = boundary + 1
        chunk = text[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end >= length:
            break
        next_start = max(start + 1, end - overlap)
        start = next_start
    return chunks


def _extraction_markdown(rel: str, extraction: Extraction) -> str:
    meta = [f"来源：`{rel}`", f"类型：{extraction.kind}"]
    if extraction.pages:
        meta.append(f"页数：{extraction.pages}")
    if extraction.ocr_pages:
        meta.append(f"OCR 页数：{extraction.ocr_pages}")
    notes = (
        "# 自动抽取文本（仅供阅读辅助）\n\n"
        + "> " + " · ".join(meta) + "\n"
        + "> 这是 Lexi 从原始来源抽取的文本；引用时必须写回原始来源文件"
        + f"`{rel}`，并使用原始页码/脚注链接。此文件不是知识来源，不能作为脚注目标。\n\n"
    )
    warnings = ""
    if extraction.warnings:
        warnings = "\n".join(f"- {item}" for item in extraction.warnings) + "\n\n"
    return notes + warnings + extraction.text.strip() + "\n"


def _write_extracted(vault: Path, rel: str, markdown: str, max_chars: int) -> tuple[list[Path], bool]:
    base = Path(vault) / EXTRACTED_REL / (rel + ".md")
    parts_dir = Path(vault) / EXTRACTED_REL / (rel + ".parts")
    chunks = split_text(markdown, max_chars=max_chars)
    if len(chunks) <= 1:
        base.parent.mkdir(parents=True, exist_ok=True)
        base.write_text(markdown, encoding="utf-8")
        if parts_dir.exists():
            shutil.rmtree(parts_dir, ignore_errors=True)
        return [base], False
    if parts_dir.exists():
        shutil.rmtree(parts_dir, ignore_errors=True)
    parts_dir.mkdir(parents=True, exist_ok=True)
    outputs: list[Path] = []
    total = len(chunks)
    header = (
        f"# 自动抽取文本 · 分段版\n\n> 来源：`{rel}`；共 {total} 个片段。"
        "引用必须写回原始来源，不能把本抽取文件作为脚注目标。\n\n"
    )
    for index, chunk in enumerate(chunks, start=1):
        target = parts_dir / f"part-{index:04d}.md"
        target.write_text(header + f"<!-- 片段 {index}/{total} -->\n\n" + chunk + "\n", encoding="utf-8")
        outputs.append(target)
    try:
        base.unlink(missing_ok=True)
    except OSError:
        pass
    return outputs, True


def _relative(vault: Path, path: Path) -> str:
    return path.relative_to(vault).as_posix()


def prepare_sources(
    vault: Path, pending_paths: list[str], *, max_chars: int = DEFAULT_CHUNK_CHARS
) -> PreparedSources:
    """抽取待整理来源，写入 `.llmwiki/extracted/`；返回给模型的来源说明。"""
    vault = Path(vault).resolve()
    prepared = PreparedSources()
    for rel in pending_paths:
        path = vault / rel
        if not path.is_file():
            continue
        suffix = path.suffix.lower()
        extraction = extract_path(path)
        if extraction.warnings and not extraction.text.strip():
            prepared.warnings.append(f"{rel}：{'; '.join(extraction.warnings)}")
        if extraction.text.strip():
            prepared.texts[rel] = extraction.text
        is_text = suffix in TEXT_EXTS
        # 普通小文本让模型直接读原文件；二进制文件和大文本提供抽取/分块副本。
        if is_text and not extraction.text.strip():
            continue
        needs_extract = (not is_text) or len(extraction.text) > max_chars
        if not needs_extract:
            continue
        try:
            if extraction.kind != "text" and not extraction.text.strip():
                note = (
                    f"来源 `{rel}` 无法自动抽取文本"
                    + ("：" + "；".join(extraction.warnings) if extraction.warnings else "")
                    + "。请尝试直接读取原文件。"
                )
                prepared.notes[rel] = note
                continue
            markdown = _extraction_markdown(rel, extraction)
            outputs, chunked = _write_extracted(vault, rel, markdown, max_chars)
            prepared.extracted.append(rel)
            if chunked:
                prepared.chunked.append(rel)
                first = _relative(vault, outputs[0])
                folder = _relative(vault, outputs[0].parent)
                note = (
                    f"来源 `{rel}` 的自动抽取文本较长，已切成 {len(outputs)} 个片段，"
                    f"位于 `{folder}/`（从 `{first}` 开始）；读取时请按文件名顺序读完全部片段。"
                )
            else:
                target = _relative(vault, outputs[0])
                note = (
                    f"来源 `{rel}` 的自动抽取文本已保存到 `{target}`"
                    + ("（含 OCR）" if extraction.ocr_pages else "")
                    + ("（含警告，见抽取文本开头）" if extraction.warnings else "")
                    + "；请阅读该文本，不要假设可以直接解析二进制原件。"
                )
            prepared.notes[rel] = note
        except Exception as exc:  # noqa: BLE001
            prepared.warnings.append(f"{rel} 抽取结果写入失败：{exc}")
            prepared.notes[rel] = f"来源 `{rel}` 抽取失败：{exc}"
    return prepared


# ---------------------------------------------------------------------------
# 重复资料检测
# ---------------------------------------------------------------------------


def _normalize(text: str, limit: int = 120000) -> str:
    value = (text or "")[:limit]
    value = re.sub(r"\s+", " ", value)
    return value.strip().lower()


def _read_for_similarity(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in TEXT_EXTS:
        try:
            return _read_text(path)
        except OSError:
            return ""
    # 只读取文件头部作为候选文本，避免为查重额外 OCR 所有历史文件。
    if suffix == ".docx":
        result = _extract_docx(path)
        return result.text
    if suffix in {".md", ".markdown"}:
        return ""
    return ""


def find_duplicates(
    vault: Path,
    pending_paths: list[str],
    prepared_texts: dict[str, str] | None = None,
) -> list[dict]:
    """查找待整理来源之间/与已有文本来源之间的重复或高度相似资料。

    精确重复按文件字节哈希比较所有来源；近似重复只比较待整理文本和
    已有文本类来源，避免对大量历史 PDF 反复 OCR。
    """
    vault = Path(vault).resolve()
    prepared_texts = prepared_texts or {}
    pending = [str(item).replace("\\", "/") for item in pending_paths]
    pending_set = set(pending)
    source_root = vault / "sources"
    try:
        all_paths = sorted(path for path in source_root.rglob("*") if path.is_file())
    except OSError:
        all_paths = []
    rel_paths = {path.relative_to(vault).as_posix(): path for path in all_paths}

    # 1) 字节级精确重复。
    hashes: dict[str, list[str]] = {}
    for rel, path in rel_paths.items():
        try:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError:
            continue
        hashes.setdefault(digest, []).append(rel)
    groups: list[dict] = []
    seen_pairs: set[tuple[str, str]] = set()
    for items in hashes.values():
        if len(items) > 1 and any(item in pending_set for item in items):
            groups.append({"kind": "exact", "similarity": 1.0, "files": items})
            for i in range(len(items)):
                for j in range(i + 1, len(items)):
                    seen_pairs.add(tuple(sorted((items[i], items[j]))))

    # 2) 文本近似重复（待整理来源之间 + 待整理 vs 已有文本来源）。
    normalized: dict[str, str] = {}
    for rel in pending:
        if rel in prepared_texts:
            normalized[rel] = _normalize(prepared_texts[rel])
        elif rel in rel_paths:
            normalized[rel] = _normalize(_read_for_similarity(rel_paths[rel]))
    existing_text: dict[str, str] = {}
    for rel, path in rel_paths.items():
        if rel in pending_set or rel in normalized:
            continue
        if path.suffix.lower() not in TEXT_EXTS:
            continue
        try:
            if path.stat().st_size > 2_000_000:
                # 只读前 500 KB 作为候选，不扫全库大文件。
                with path.open("rb") as handle:
                    raw = handle.read(500_000)
                text = raw.decode("utf-8", errors="replace")
            else:
                text = _read_text(path)
        except OSError:
            continue
        normalized_existing = _normalize(text)
        if len(normalized_existing) >= 80:
            existing_text[rel] = normalized_existing

    all_text = {**normalized, **existing_text}
    pending_text_items = [(rel, text) for rel, text in normalized.items() if len(text) >= 80]
    for i, (rel_a, text_a) in enumerate(pending_text_items):
        candidates = list(pending_text_items[i + 1:])
        len_a = len(text_a)
        for rel_b, text_b in existing_text.items():
            if len_a * 0.7 <= len(text_b) <= len_a * 1.3:
                candidates.append((rel_b, text_b))
        for rel_b, text_b in candidates:
            pair = tuple(sorted((rel_a, rel_b)))
            if pair in seen_pairs:
                continue
            if rel_b in normalized and pending.index(rel_b) <= i:
                pass
            seen_pairs.add(pair)
            if text_a == text_b:
                similarity = 1.0
            else:
                # 先比开头，再比结尾；大文档不整篇做 SequenceMatcher。
                prefix_a, prefix_b = text_a[:12000], text_b[:12000]
                similarity = SequenceMatcher(None, prefix_a, prefix_b, autojunk=False).ratio()
                if similarity < 0.88 and min(len(text_a), len(text_b)) > 12000:
                    suffix_a, suffix_b = text_a[-6000:], text_b[-6000:]
                    similarity = max(similarity, SequenceMatcher(None, suffix_a, suffix_b, autojunk=False).ratio())
            if similarity >= 0.9:
                groups.append({"kind": "near", "similarity": round(float(similarity), 3), "files": [rel_a, rel_b]})
    groups.sort(key=lambda item: (-float(item.get("similarity", 0)), item.get("files", [])))
    return groups


def duplicate_prompt(groups: list[dict], batch_sources: list[str]) -> str:
    """把和当前批次相关的重复提示加入提示词。"""
    batch = set(batch_sources)
    lines: list[str] = []
    for group in groups:
        files = [item for item in group.get("files", []) if item in batch]
        if not files:
            continue
        if group.get("kind") == "exact":
            lines.append(
                "- 字节完全相同的重复来源：" + " ↔ ".join(f"`{item}`" for item in group["files"])
                + "。请把它们视为同一资料，不要重复建页。"
            )
        else:
            lines.append(
                f"- 高度相似（相似度 {group.get('similarity')}）："
                + " ↔ ".join(f"`{item}`" for item in group["files"])
                + "。请合并相关叙述并注明两个来源，不要反复创建同一内容的页面。"
            )
    if not lines:
        return ""
    return (
        "\n[来源查重提示]\n"
        + "\n".join(lines)
        + "\n以上只是整理建议；不要删除或修改 `sources/` 中的任何文件。\n"
    )
