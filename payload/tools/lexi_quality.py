#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""知识质量回归的机械校验辅助。

这是 v0.5 的“回归集基础”，不是完整的自动评分器：
- `quality_cases.json` 中是合成的公开测试资料和可机械验证的期望；
- 真正跑模型的评测应在隔离的测试库里进行，本模块只对生成的 wiki/ 结果做检查；
- 语义抽查（引文是否真的支撑主张、是否过度概括等）仍需要评审模型或人工。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

CASE_FILE = Path(__file__).with_name("quality_cases.json")
_FOOTNOTE_DEF_RE = re.compile(r"(?m)^\[\^[^\]]+\]:\s+.*$")


def load_cases(path: Path = CASE_FILE) -> list[dict]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("cases"), list):
        raise ValueError("quality_cases.json 顶层必须包含 cases 数组")
    cases: list[dict] = []
    for item in data["cases"]:
        if not isinstance(item, dict) or not item.get("id"):
            raise ValueError("quality case 缺少 id")
        cases.append(item)
    return cases


def evaluate_wiki(case: dict, wiki_dir: Path) -> dict:
    """检查一个用例生成的 wiki 是否满足机械门槛。"""
    wiki_dir = Path(wiki_dir)
    pages = sorted(wiki_dir.rglob("*.md")) if wiki_dir.is_dir() else []
    texts: list[str] = []
    for page in pages:
        try:
            texts.append(page.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
    text = "\n\n".join(texts)
    missing_terms = [term for term in case.get("must_include", []) if term not in text]
    forbidden_terms = [term for term in case.get("must_not_include", []) if term in text]
    citations = len(_FOOTNOTE_DEF_RE.findall(text))
    min_citations = int(case.get("min_citations", 0) or 0)
    min_pages = int(case.get("min_pages", 0) or 0)
    frontmatter_pages = sum(1 for body in texts if body.lstrip().startswith("---"))
    checks = {
        "missing_terms": missing_terms,
        "forbidden_terms": forbidden_terms,
        "citations": citations,
        "min_citations": min_citations,
        "pages": len(pages),
        "min_pages": min_pages,
        "frontmatter_pages": frontmatter_pages,
    }
    passed = (
        not missing_terms
        and not forbidden_terms
        and citations >= min_citations
        and len(pages) >= min_pages
        and frontmatter_pages >= min_pages
    )
    return {"id": case.get("id", ""), "passed": passed, "checks": checks}


def evaluate_all(wiki_dir: Path, cases: list[dict] | None = None) -> dict:
    cases = cases if cases is not None else load_cases()
    results = [evaluate_wiki(case, wiki_dir) for case in cases]
    return {
        "wiki_dir": str(wiki_dir),
        "passed": sum(1 for item in results if item["passed"]),
        "total": len(results),
        "results": results,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="对生成的 wiki 做知识质量回归检查")
    parser.add_argument("--wiki", required=True, help="评测用的 wiki 目录")
    parser.add_argument("--case", default="", help="只检查某个用例；默认全部")
    parser.add_argument("--cases", default=str(CASE_FILE))
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    cases = load_cases(Path(args.cases))
    if args.case:
        cases = [case for case in cases if case.get("id") == args.case]
        if not cases:
            print(f"找不到用例：{args.case}", file=sys.stderr)
            return 2
    result = evaluate_all(Path(args.wiki), cases)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        for item in result["results"]:
            print(("PASS " if item["passed"] else "FAIL ") + item["id"])
            if not item["passed"]:
                print("  " + json.dumps(item["checks"], ensure_ascii=False))
        print(f"{result['passed']}/{result['total']} 通过（仅机械门槛；语义质量仍需人工复核）")
    return 0 if result["passed"] == result["total"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
