from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "payload" / "tools"))

import lexi_sources  # noqa: E402


class SourceUtilityTests(unittest.TestCase):
    def test_split_long_text_in_bounded_chunks(self) -> None:
        text = ("这是一个用于验证分块功能的中文段落。" * 2000).strip()
        chunks = lexi_sources.split_text(text, max_chars=1000)
        self.assertGreater(len(chunks), 5)
        self.assertTrue(all(0 < len(chunk) <= 1000 for chunk in chunks))
        self.assertIn("验证分块功能", "".join(chunks))

    def test_duplicates_finds_normalized_similar_and_exact(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            vault = Path(td)
            sources = vault / "sources"
            sources.mkdir()
            base = "关于水的沸点与气压关系。" * 30
            (sources / "a.md").write_text(base, encoding="utf-8")
            (sources / "b.md").write_text(base.replace("。", "。\n"), encoding="utf-8")
            (sources / "other.md").write_text("完全无关的内容：" + "量子力学" * 60, encoding="utf-8")
            (sources / "exact.txt").write_bytes(b"identical payload bytes")
            (sources / "exact-copy.txt").write_bytes(b"identical payload bytes")
            texts = {rel: (sources / rel).read_text(encoding="utf-8", errors="replace") for rel in ("a.md", "b.md", "exact.txt")}
            groups = lexi_sources.find_duplicates(
                vault,
                ["sources/a.md", "sources/b.md", "sources/exact.txt"],
                texts,
            )
            near = {tuple(group["files"]) for group in groups if group["kind"] == "near"}
            exact = {tuple(group["files"]) for group in groups if group["kind"] == "exact"}
            self.assertIn(("sources/a.md", "sources/b.md"), near)
            self.assertIn(("sources/exact-copy.txt", "sources/exact.txt"), exact)
            prompt = lexi_sources.duplicate_prompt(groups, ["sources/a.md"])
            self.assertIn("来源查重提示", prompt)
            self.assertIn("sources/a.md", prompt)

    @unittest.skipUnless(
        all(importlib.util.find_spec(name) for name in ("fitz", "docx", "openpyxl", "pptx", "rapidocr_onnxruntime")),
        "document extraction optional dependencies are not installed",
    )
    def test_extracts_pdf_word_excel_ppt_and_ocr(self) -> None:
        from PIL import Image, ImageDraw, ImageFont
        from pptx import Presentation
        import docx
        import openpyxl
        import pymupdf

        with tempfile.TemporaryDirectory() as td:
            vault = Path(td)
            sources = vault / "sources"
            sources.mkdir()
            document = docx.Document()
            document.add_paragraph("Word 测试段落内容")
            document.save(sources / "a.docx")
            workbook = openpyxl.Workbook()
            workbook.active.append(["名称", "数值"])
            workbook.active.append(["沸点", 100])
            workbook.save(sources / "a.xlsx")
            presentation = Presentation()
            slide = presentation.slides.add_slide(presentation.slide_layouts[6])
            box = slide.shapes.add_textbox(0, 0, 3000000, 1000000)
            box.text_frame.text = "幻灯片测试文字"
            presentation.save(sources / "a.pptx")
            pdf = pymupdf.open()
            page = pdf.new_page()
            page.insert_text((72, 72), "PDF extraction alpha 42")
            pdf.save(sources / "a.pdf")
            pdf.close()
            image = Image.new("RGB", (640, 180), "white")
            ImageDraw.Draw(image).text((20, 50), "OCR knowledge 42", fill="black", font=ImageFont.load_default(size=36))
            image.save(sources / "a.png")
            paths = [f"sources/{name}" for name in ("a.docx", "a.xlsx", "a.pptx", "a.pdf", "a.png")]
            prepared = lexi_sources.prepare_sources(vault, paths, max_chars=5000)
            self.assertIn("Word 测试段落内容", prepared.texts["sources/a.docx"])
            self.assertIn("沸点", prepared.texts["sources/a.xlsx"])
            self.assertIn("幻灯片测试文字", prepared.texts["sources/a.pptx"])
            self.assertIn("PDF extraction alpha 42", prepared.texts["sources/a.pdf"])
            self.assertIn("OCR", prepared.texts["sources/a.png"].upper())
            for rel in paths:
                self.assertIn(rel, prepared.notes)
                self.assertIn(".llmwiki/extracted", prepared.notes[rel])


if __name__ == "__main__":
    unittest.main()
