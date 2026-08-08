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
        "story_route": "A_company",
        "selection_gate": {
            "recent_trigger": True,
            "substantive_consequence": True,
            "evidence_support_pct": 90,
            "passed": True,
            "direct_vetoes": [],
            "data_chain": {
                "latest_data": "最新经营数据已经披露",
                "historical_trend": "与上一年度经营结果比较",
                "causal_breakdown": "费用变化解释利润差额",
                "financial_impact": "利润和现金影响已经测算",
                "data_gaps": ["缺少同口径同行数据和压力情景"],
                "interview_questions": ["向公司核验同行口径和最坏情景承受能力"],
            },
        },
        "five_question_answers": ["重要事实", "财务后果", "证据充分"],
        "selection_reason": "事件具有实质后果且证据充分",
        "article_type": "company_deep_dive",
        "article_class": "information_feature",
        "article_class_label": "资讯-中深度/深度资讯",
        "writing_cycle": "1-2天",
        "section_plan": "围绕主线按需组织",
        "research_questions": ["最新事件发生了什么", "哪些数据可以检验直接影响"],
        "research_coverage": ["event_documents"],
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
            "directly_citable": True,
            "is_current_trigger": True,
            "material_layers": ["event_documents"],
            "source_use": "result",
            "relevance_note": "用于证明最新事件和直接经营结果",
        }, {
            "source_id": f"background-{index}",
            "name": "测试公司",
            "title": "2025年年度报告",
            "url": "https://example.com/annual.pdf",
            "published_at": "2026-04-29",
            "accessed_at": "2026-07-29",
            "grade": "S",
            "directly_citable": True,
            "is_current_trigger": False,
            "material_layers": ["financials"],
            "source_use": "explanation",
            "relevance_note": "用于解释最新事件形成的经营结果",
        }],
        "sections": [
            {
                "title": "同口径利润出现反差",
                "points": [{
                    "label": "异常结果",
                    "facts": [{"conclusion": "利润反差", "data": "上半年收入增长但归母净利润下降"}],
                    "source_ids": [f"background-{index}"],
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
    def test_zero_topics_is_a_valid_delivery(self) -> None:
        payload = {
            "run": {"search_date": "2026-07-29"},
            "search_gate": {"failures": []},
            "topics": [],
        }
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            input_path = root / "input.json"
            output_path = root / "topics.docx"
            input_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            generate_report.build(argparse.Namespace(input=str(input_path), output=str(output_path)))
            text = "\n".join(item.text for item in generate_report.Document(str(output_path)).paragraphs)
            self.assertIn("本批材料没有达到网易财经报送标准的选题", text)
            self.assertIn("完成状态：达标", text)

    def test_rejects_source_that_does_not_serve_mainline(self) -> None:
        item = topic(1)
        item["sources"].append({
            "source_id": "unused-peer",
            "name": "无关同行",
            "title": "2025年年度报告",
            "url": "https://example.com/unused.pdf",
            "grade": "S",
            "material_layers": ["financials"],
            "source_use": "test",
            "relevance_note": "没有被正文使用",
        })
        with self.assertRaisesRegex(ValueError, "sources not used by the mainline"):
            generate_report.validate_topic(item)

    def test_company_deep_dive_accepts_four_of_six_data_chain_stages(self) -> None:
        item = topic(1)
        item["article_type"] = "company_deep_dive"
        annual = {
            "source_id": "relevant-annual",
            "name": "测试公司",
            "title": "2025年年度报告",
            "url": "https://example.com/annual.pdf",
            "grade": "S",
            "material_layers": ["financials", "business_fundamentals"],
            "source_use": "explanation",
            "relevance_note": "用于解释最新事件对经营现金流的影响",
        }
        item["sources"].append(annual)
        item["sections"][1]["points"][0]["source_ids"].append("relevant-annual")
        generate_report.validate_topic(item)

    def test_accepts_current_citable_a_or_b_grade_core_source(self) -> None:
        for grade in ("A", "B"):
            with self.subTest(grade=grade):
                item = topic(1)
                item["sources"][0]["grade"] = grade
                generate_report.validate_topic(item)

    def test_rejects_untrusted_or_non_citable_current_core_source(self) -> None:
        for grade, directly_citable in (("C", True), ("A", False)):
            with self.subTest(grade=grade, directly_citable=directly_citable):
                item = topic(1)
                item["sources"][0].update({
                    "grade": grade,
                    "directly_citable": directly_citable,
                })
                with self.assertRaisesRegex(ValueError, "current citable S/A/B-grade core source"):
                    generate_report.validate_topic(item)

    def test_section_count_follows_mainline_instead_of_article_class_quota(self) -> None:
        for article_class, label, cycle in (
            ("information_feature", "资讯-中深度/深度资讯", "1-2天"),
            ("deep_feature", "深度稿件", "约1周"),
        ):
            with self.subTest(article_class=article_class):
                item = topic(1)
                item.update({
                    "article_class": article_class,
                    "article_class_label": label,
                    "writing_cycle": cycle,
                    "section_plan": "围绕主线按需组织",
                })
                item["sections"] = [{
                    "title": "一个板块完成证据闭环",
                    "points": [{
                        "facts": [{"conclusion": "证据闭环", "data": "同一板块同时说明结果并解释形成原因。"}],
                        "source_ids": ["source-1", "background-1"],
                    }],
                }]
                generate_report.validate_topic(item)

    def test_publishable_topic_requires_a_normal_section_structure(self) -> None:
        item = topic(1)
        item["sections"] = []
        with self.assertRaisesRegex(ValueError, "mainline-driven section structure"):
            generate_report.validate_topic(item)

    def test_information_brief_stays_out_of_word_and_frontend_only(self) -> None:
        item = topic(1)
        item.update({
            "story_route": "C_newsflash",
            "article_type": "newsflash",
            "article_class": "information_brief",
            "article_class_label": "资讯-小稿件",
            "writing_cycle": "1-2小时",
            "section_plan": "围绕主线按需组织",
            "quick_news_gate": {
                "recent_trigger": True,
                "current_primary_source": True,
                "facts_verified": True,
                "stands_without_speculation": True,
                "fits_one_to_two_hours": True,
                "passed": True,
            },
            "selection_gate": {
                **item["selection_gate"],
                "data_chain": {
                    "latest_data": "监管发布最新通报",
                    "historical_trend": "通报列明此前处置情况",
                    "causal_breakdown": "通报说明问题形成环节",
                    "risk_scenario": "通报列明直接风险边界",
                    "data_gaps": ["缺少同行参照和财务影响数据"],
                    "interview_questions": ["向公司核验整改成本和同类产品情况"],
                },
            },
            "research_questions": ["最新事件和直接影响是什么"],
            "sources": [item["sources"][0]],
            "news_trigger": [{"text": "7月29日，公司发布最新经营公告。", "source_ids": ["source-1"]}],
            "sections": [{
                "title": "事件与直接影响",
                "points": [{
                    "facts": [{"conclusion": "事件落地", "data": "监管部门发布最新通报，核心事实已经确认。"}],
                    "source_ids": ["source-1"],
                }],
            }],
            "outline": ["核验公告核心数字", "补充事件直接影响"],
        })
        feature = topic(2)
        payload = {
            "run": {"search_date": "2026-07-29"},
            "search_gate": {"failures": []},
            "topics": [item, feature],
        }
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            input_path = root / "input.json"
            output_path = root / "topics.docx"
            input_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            generate_report.build(argparse.Namespace(input=str(input_path), output=str(output_path)))
            text = "\n".join(paragraph.text for paragraph in generate_report.Document(str(output_path)).paragraphs)
            self.assertIn("稿件类型：资讯-中深度/深度资讯｜建议周期：1-2天｜结构：围绕主线按需组织", text)
            self.assertNotIn("稿件类型：资讯-小稿件", text)
            self.assertNotIn(item["suggested_title"], text)
            self.assertNotIn("写稿要点：", text)
            self.assertIn("另有1条资讯小稿仅展示于前端，不生成Word。", text)
            report = validate_docx(output_path, expected_topics=1)
            self.assertEqual(report["classified_topics"], 1)

    def test_word_keeps_only_feature_and_deep_topics_with_a_ten_topic_cap(self) -> None:
        items = []
        for index in range(1, 25):
            entry = topic(index)
            if index % 2 == 0:
                entry.update({
                    "story_route": "C_newsflash",
                    "article_type": "newsflash",
                    "article_class": "information_brief",
                    "article_class_label": "资讯-小稿件",
                    "writing_cycle": "1-2小时",
                    "section_plan": "围绕主线按需组织",
                    "quick_news_gate": {
                        "recent_trigger": True,
                        "current_primary_source": True,
                        "facts_verified": True,
                        "stands_without_speculation": True,
                        "fits_one_to_two_hours": True,
                        "passed": True,
                    },
                    "sources": [entry["sources"][0]],
                })
            items.append(entry)
        payload = {
            "run": {"search_date": "2026-07-29"},
            "search_gate": {"failures": []},
            "topics": items,
        }
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            input_path = root / "input.json"
            output_path = root / "topics.docx"
            input_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            generate_report.build(argparse.Namespace(input=str(input_path), output=str(output_path)))
            text = "\n".join(paragraph.text for paragraph in generate_report.Document(str(output_path)).paragraphs)
            self.assertEqual(sum(paragraph.startswith("稿件类型：") for paragraph in text.split("\n")), 10)
            self.assertNotIn("稿件类型：资讯-小稿件", text)
            self.assertIn("另有12条资讯小稿仅展示于前端，不生成Word。", text)
            self.assertIn("另有2条中深度/深度稿件因Word上限10篇未写入Word，仍展示于前端。", text)
            report = validate_docx(output_path, expected_topics=10)
            self.assertEqual(report["reported_topics"], 10)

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
                self.assertEqual(sum(item.startswith("稿件类型：") for item in paragraphs), 4)
                self.assertNotIn("【S】", "".join(paragraphs))
                self.assertEqual(sum(item.startswith("- ") for item in paragraphs), 8)
                page_breaks = [
                    item for item in document.findall(f".//{{{W}}}br")
                    if item.attrib.get(f"{{{W}}}type") == "page"
                ]
                self.assertEqual(len(page_breaks), 3)

    def test_docx_validation_rejects_count_mismatch_with_sqlite(self) -> None:
        payload = {
            "run": {"search_date": "2026-07-29"},
            "search_gate": {"failures": []},
            "topics": [],
        }
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            input_path = root / "input.json"
            output_path = root / "topics.docx"
            input_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            generate_report.build(argparse.Namespace(input=str(input_path), output=str(output_path)))
            with self.assertRaisesRegex(ValueError, "does not match SQLite Word-eligible topics: 0/1"):
                validate_docx(output_path, expected_topics=1)


if __name__ == "__main__":
    unittest.main()
