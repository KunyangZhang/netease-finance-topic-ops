#!/usr/bin/env python3
"""Offline validation tests for the editorial quality loop."""

from __future__ import annotations

import copy
import unittest

import refine_topics_with_deepseek as quality


def topic() -> dict:
    return {
        "topic_id": "2026-07-31-example",
        "status": "submitted",
        "suggested_title": "样例公司：投入10亿元建设新项目",
        "core_question": "项目如何影响经营",
        "thesis": "投资已经落地，回报仍需检验",
        "main_number": "10亿元",
        "news_trigger": [{
            "text": "7月31日，公司公告投入10亿元建设新项目。",
            "source_ids": ["source-1"],
        }],
        "sections": [{
            "title": "投资进入建设阶段",
            "points": [{
                "label": "资金与回报需拆分",
                "facts": [
                    {"conclusion": "投资规模", "data": "项目总投资10亿元"},
                    {"conclusion": "建设周期", "data": "项目计划建设36个月"},
                ],
                "source_ids": ["source-1"],
            }],
        }],
        "outline": ["核验10亿元投资的资金来源和建设进度"],
        "sources": [{"source_id": "source-1", "title": "项目公告"}],
    }


class QualityValidationTests(unittest.TestCase):
    def test_accepts_short_sourced_revision(self) -> None:
        original = topic()
        revised = copy.deepcopy(original)
        revised["news_trigger"][0]["conclusion"] = "项目落地"
        result = quality.build_topic(original, revised)
        self.assertEqual(result["status"], "submitted")
        self.assertEqual(result["sources"], original["sources"])

    def test_rejects_new_number(self) -> None:
        original = topic()
        revised = copy.deepcopy(original)
        revised["sections"][0]["points"][0]["facts"][0]["data"] = "项目总投资99亿元"
        with self.assertRaisesRegex(ValueError, "new numeric claims"):
            quality.build_topic(original, revised)

    def test_rejects_long_paragraph(self) -> None:
        original = topic()
        revised = copy.deepcopy(original)
        revised["news_trigger"][0]["text"] = "项目进展" * 50
        with self.assertRaisesRegex(ValueError, "exceeds 150"):
            quality.build_topic(original, revised)


if __name__ == "__main__":
    unittest.main()
