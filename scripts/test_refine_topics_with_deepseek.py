#!/usr/bin/env python3
"""Offline validation tests for the editorial quality loop."""

from __future__ import annotations

import copy
import argparse
import tempfile
import unittest
from pathlib import Path

import refine_topics_with_deepseek as quality


def topic() -> dict:
    return {
        "topic_id": "2026-07-31-example",
        "status": "submitted",
        "article_class": "information_brief",
        "story_route": "C_newsflash",
        "suggested_title": "样例公司：投入10亿元建设新项目",
        "core_question": "项目如何影响经营",
        "thesis": "投资已经落地，回报仍需检验",
        "main_number": "10亿元",
        "contradictions": ["10亿元投资已经落地，但项目回报仍需由新增收入和现金回收验证"],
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
                    {"conclusion": "资金安排", "data": "公司公告说明项目资金将按建设进度分阶段投入，并持续披露实际投入、资金来源、付款节点以及后续资本开支变化"},
                    {"conclusion": "建设内容", "data": "项目建设范围包括生产设施和配套系统，具体设备采购、安装、试生产和正式投产时间仍以公司后续公告为准"},
                    {"conclusion": "产能边界", "data": "现有公告只披露规划产能，尚不能把规划值写成已经实现的销售规模、收入贡献、客户订单或市场占有率"},
                    {"conclusion": "回报检验", "data": "项目回报需要结合投产节奏、产品价格、新增订单、产能利用率和现金回收检验，当前材料不能直接确认盈利结果"},
                    {"conclusion": "风险边界", "data": "建设期内仍存在进度和市场变化风险，报道应区分已经发生的投资与尚未实现的经营回报，并跟踪实际投产结果"},
                    {"conclusion": "后续披露", "data": "后续报道需要继续核对项目建设进度、资金实际投入、主要设备到位、试生产安排、客户验证和经营现金流变化，避免只复述规划目标"},
                ],
                "source_ids": ["source-1"],
            }],
        }],
        "outline": ["核验10亿元投资的资金来源和建设进度"],
        "sources": [{"source_id": "source-1", "title": "项目公告"}],
    }


class QualityValidationTests(unittest.TestCase):
    def test_reads_markdown_draft_without_word(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            draft = Path(tmp) / "draft.md"
            draft.write_text("# 单题草稿\n\n结构化正文", encoding="utf-8")
            args = argparse.Namespace(draft_markdown=str(draft), draft_docx=None)
            self.assertEqual(quality.read_draft(args), "# 单题草稿\n\n结构化正文")

    def test_quality_prompts_require_a_complete_non_mechanical_storyline(self) -> None:
        initial = quality.initial_system()
        final = quality.final_system()
        self.assertIn("完整、不断裂的主线", initial)
        self.assertIn("不要求凑齐，不限定顺序和数量", initial)
        self.assertIn('"contradictions"', initial)
        self.assertIn("核心数据必须极精简罗列", initial)
        self.assertIn("最少充分数据 + 直接意义", initial)
        self.assertIn("不得删除必要的时间、主体、指标及可比口径", initial)
        self.assertIn("完整主线", final)
        self.assertIn("不机械套用固定板块", final)
        self.assertIn("不得保留通用占位句", final)
        self.assertIn("核心数据必须以“短结论：最少充分数据 + 直接意义”", final)

    def test_accepts_short_sourced_revision(self) -> None:
        original = topic()
        revised = copy.deepcopy(original)
        revised["news_trigger"][0]["conclusion"] = "项目落地"
        result = quality.build_topic(original, revised)
        self.assertEqual(result["status"], "submitted")
        self.assertEqual(result["sources"], original["sources"])

    def test_accepts_conclusion_without_length_or_character_type_gate(self) -> None:
        original = topic()
        revised = copy.deepcopy(original)
        revised["news_trigger"][0]["conclusion"] = "项目落地：资金与回报"
        revised["sections"][0]["points"][0]["facts"][0]["conclusion"] = (
            "项目建设资金安排及后续经营回报检验"
        )
        result = quality.build_topic(original, revised)
        self.assertEqual(
            result["sections"][0]["points"][0]["facts"][0]["conclusion"],
            "项目建设资金安排及后续经营回报检验",
        )

    def test_rejects_empty_fact_conclusion(self) -> None:
        original = topic()
        revised = copy.deepcopy(original)
        revised["sections"][0]["points"][0]["facts"][0]["conclusion"] = ""
        with self.assertRaisesRegex(ValueError, "fact conclusion is empty"):
            quality.build_topic(original, revised)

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

    def test_rejects_generic_contradiction_template(self) -> None:
        original = topic()
        revised = copy.deepcopy(original)
        revised["contradictions"] = ["现有资料能证明事件和直接后果，但仍需拆分形成机制与持续性"]
        with self.assertRaisesRegex(ValueError, "generic contradiction template"):
            quality.build_topic(original, revised)

    def test_rejects_shared_contradictions_across_topics(self) -> None:
        first = topic()
        second = copy.deepcopy(first)
        second["topic_id"] = "2026-07-31-example-2"
        with self.assertRaisesRegex(ValueError, "duplicated across topics"):
            quality.validate_no_shared_contradictions([first, second])

    def test_revision_must_explicitly_include_contradictions(self) -> None:
        original = topic()
        revised = copy.deepcopy(original)
        revised.pop("contradictions")
        with self.assertRaisesRegex(ValueError, "explicitly rewrite contradictions"):
            quality.build_topic(original, revised)


if __name__ == "__main__":
    unittest.main()
