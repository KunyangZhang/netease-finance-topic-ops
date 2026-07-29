#!/usr/bin/env python3
"""Regression tests for the editorial topic DOCX generator."""

from __future__ import annotations

import argparse
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

import generate_report
from validate_outputs import validate_docx


W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def topic(index: int) -> dict:
    source_id = f"source-{index}"
    return {
        "topic_id": f"topic-{index}",
        "status": "submitted",
        "score_total": 90 - index,
        "suggested_title": f"测试公司{index}：主数字揭示同口径经营反差",
        "latest_event": "7月29日，公司发布最新经营数据，主数字出现明显变化。",
        "increment": "按同期间公开数据测算，常规报道忽略了一项结构性反差。",
        "sources": [{
            "source_id": source_id,
            "name": "测试公司",
            "title": "2026年半年度经营公告",
            "url": "https://example.com/report.pdf",
            "published_at": "2026-07-29",
            "accessed_at": "2026-07-29",
            "grade": "S",
        }],
        "sections": [
            {
                "title": "同口径利润出现反差",
                "points": [{
                    "label": "异常结果",
                    "facts": [{"conclusion": "利润反差", "data": "上半年收入增长但归母净利润下降"}],
                    "source_ids": [source_id],
                }],
            },
            {
                "title": "费用变化解释利润差额",
                "points": [{
                    "label": "形成原因",
                    "facts": [{"conclusion": "费用增加", "data": "同期非经常性支出明显增加"}],
                    "source_ids": [source_id],
                }],
            },
        ],
    }


class GenerateReportTests(unittest.TestCase):
    def test_generates_hyphen_items_without_notes_or_native_bullets(self) -> None:
        payload = {
            "run": {"search_date": "2026-07-29"},
            "search_gate": {"failures": []},
            "topics": [topic(index) for index in range(1, 5)],
        }
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            input_path = root / "input.json"
            output_path = root / "topics.docx"
            input_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            generate_report.build(argparse.Namespace(input=str(input_path), output=str(output_path)))

            report = validate_docx(output_path)
            self.assertEqual(report["notes"], 0)
            self.assertEqual(report["superscript"], 0)
            self.assertEqual(report["subscript"], 0)
            self.assertEqual(report["native_bullets"], 0)
            self.assertEqual(report["hyphen_items"], 8)
            self.assertEqual(report["fact_paragraphs"], 8)

            with zipfile.ZipFile(output_path) as archive:
                self.assertNotIn("word/footnotes.xml", archive.namelist())
                document = ET.fromstring(archive.read("word/document.xml"))
                paragraphs = ["".join(item.itertext()) for item in document.findall(f".//{{{W}}}p")]
                self.assertIn("7.29选题", paragraphs)
                self.assertIn("主要信源", paragraphs)
                self.assertEqual(sum(item.startswith("- ") for item in paragraphs), 8)
                page_breaks = [
                    item for item in document.findall(f".//{{{W}}}br")
                    if item.attrib.get(f"{{{W}}}type") == "page"
                ]
                self.assertEqual(len(page_breaks), 3)


if __name__ == "__main__":
    unittest.main()
