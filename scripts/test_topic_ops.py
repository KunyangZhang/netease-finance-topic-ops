#!/usr/bin/env python3
"""Tests for the original-pool and post-candidate evidence gates."""

from __future__ import annotations

import unittest
from datetime import date

import topic_ops


class GateTests(unittest.TestCase):
    def test_grouped_dispositions_only_require_agent_review_for_promotes(self) -> None:
        promoted = {
            "result_id": "r1", "decision": "promote", "story_route": "C_newsflash",
            "topic_id": "2026-08-06-test", "candidate_group_id": "group-1",
            "subject": "测试品牌", "event_type": "regulatory", "event_key": "监管立案",
            "report_period": "2026-08-06", "hard_gate": "", "confidence": "medium",
            "evaluated_by": "Agent editorial confirmation",
        }
        topic_ops.validate_grouped_disposition(promoted)
        dropped = {
            "result_id": "r2", "decision": "drop", "story_route": "D_drop",
            "topic_id": None, "candidate_group_id": "group-2", "subject": "",
            "event_type": "other", "event_key": "行业泛论", "report_period": "unspecified",
            "hard_gate": "no_concrete_subject", "confidence": "high",
        }
        with self.assertRaisesRegex(ValueError, "preliminary drop must not enter delivery"):
            topic_ops.validate_grouped_disposition(dropped)
        with self.assertRaisesRegex(ValueError, "not reviewed and linked by Agent"):
            topic_ops.validate_grouped_disposition({**promoted, "topic_id": None})
        with self.assertRaisesRegex(ValueError, "not Agent-confirmed"):
            topic_ops.validate_grouped_disposition({**promoted, "evaluated_by": "DeepSeek"})

    def test_rejected_topic_requires_a_specific_current_reason(self) -> None:
        with self.assertRaisesRegex(ValueError, "missing topic-specific rejection reason"):
            topic_ops.outcome_decision_reason({"topic_id": "t1"}, "rejected")
        with self.assertRaisesRegex(ValueError, "obsolete source gate"):
            topic_ops.outcome_decision_reason({
                "topic_id": "t2",
                "rejection_reason": "具体官方落地页核验失败，无法满足S级原文硬门槛",
            }, "rejected")
        with self.assertRaisesRegex(ValueError, "verification result"):
            topic_ops.outcome_decision_reason({
                "topic_id": "t3",
                "dedupe_conclusion": "历史SQLite及网易公开检索未发现同事实匹配；公众号后台未授权",
            }, "duplicate")
        reason = "现有材料只有召回总量，缺少车型、缺陷和补救措施，无法形成准确快讯"
        self.assertEqual(topic_ops.outcome_decision_reason({
            "topic_id": "t4", "rejection_reason": reason,
        }, "rejected"), reason)

    def test_ingest_caps_feature_and_deep_submitted_topics_at_ten(self) -> None:
        base = {"status": "submitted", "article_class": "information_feature"}
        briefs = [
            {**base, "topic_id": f"b{index}", "article_class": "information_brief"}
            for index in range(12)
        ]
        topic_ops.validate_word_eligible_cap(briefs)
        with self.assertRaisesRegex(ValueError, "exceed the 10-topic cap: 11"):
            topic_ops.validate_word_eligible_cap([
                {**base, "topic_id": f"t{index}"} for index in range(11)
            ])
        mixed = briefs + [
            {**base, "topic_id": f"f{index}"} for index in range(5)
        ] + [
            {**base, "topic_id": f"d{index}", "article_class": "deep_feature"} for index in range(5)
        ]
        topic_ops.validate_word_eligible_cap(mixed)
        topic_ops.validate_word_eligible_cap([
            {**base, "topic_id": "candidate", "status": "candidate"} for _ in range(12)
        ])

    def test_ingest_contract_rejects_generic_cross_topic_contradictions(self) -> None:
        with self.assertRaisesRegex(ValueError, "generic contradiction template"):
            topic_ops.validate_topic_contradictions([{
                "topic_id": "t1",
                "status": "candidate",
                "contradictions": ["官方文件中的程序状态不能提前写成最终结论"],
            }])
        with self.assertRaisesRegex(ValueError, "duplicated across topics"):
            topic_ops.validate_topic_contradictions([
                {"topic_id": "t1", "status": "candidate", "contradictions": ["同一句具体矛盾"]},
                {"topic_id": "t2", "status": "rejected", "contradictions": ["同一句具体矛盾"]},
            ])

    def test_s_grade_aggregator_item_counts_its_direct_source_url(self) -> None:
        item = {
            "source_channel": "36氪",
            "source_url": "https://static.sse.com.cn/disclosure/notice.pdf",
            "grade": "S",
        }
        self.assertEqual(topic_ops.material_source_name(item), "上海证券交易所")

    def test_original_pool_does_not_require_s_grade_materials(self) -> None:
        sources = ["界面新闻", "澎湃新闻", "虎嗅", "36氪"]
        raw_materials = []
        reviews = []
        for index in range(100):
            source = sources[index % len(sources)]
            result_id = f"r{index:03d}"
            raw_materials.append({
                "result_id": result_id,
                "url": f"https://example.com/{result_id}",
                "published_at": "2026-07-29T08:00:00+08:00",
                "source_channel": source,
                "channel": "tencent_news_cli" if index == 0 else "source_page",
            })
            reviews.append({
                "result_id": result_id,
                "decision": "include",
                "industry": "零售",
                "source_channel": source,
                "channel_category": "authoritative_media" if index < 40 else "business_tech_media",
                "grade": "A",
                "reason": "消费企业经营资料",
                "screened_by": "model",
                "screened_at": "2026-07-29T10:00:00+08:00",
            })
        payload = {
            "raw_materials": raw_materials,
            "material_reviews": reviews,
            "searches": [{"source_channel": source} for source in topic_ops.REQUIRED_COLLECTION_SOURCES],
        }
        gate = topic_ops.search_gate(payload, date(2026, 7, 29))
        self.assertTrue(gate["ready"], gate["failures"])
        self.assertEqual(gate["s_grade_materials"], 0)

    def test_candidate_evidence_has_no_s_grade_quota(self) -> None:
        topics = [{"topic_id": "t1", "sources": [{
            "url": "https://authoritative.example.com/report",
            "published_at": "2026-07-29",
            "grade": "A",
            "directly_citable": True,
        }]}]
        gate = topic_ops.candidate_evidence_gate(topics, date(2026, 7, 29))
        self.assertTrue(gate["ready"], gate["failures"])
        self.assertEqual(gate["citable_evidence"], 1)
        self.assertEqual(gate["s_grade_evidence"], 0)

    def test_authoritative_media_can_support_current_core_event(self) -> None:
        sources = [{
            "url": "https://authoritative.example.com/original-report",
            "published_at": "2026-07-29",
            "grade": "A",
            "directly_citable": True,
            "is_current_trigger": True,
        }]
        ready, reason = topic_ops.source_gate(sources, date(2026, 7, 29))
        self.assertTrue(ready, reason)

    def test_search_summary_or_low_grade_clue_cannot_support_core_event(self) -> None:
        sources = [{
            "url": "https://aggregator.example.com/search-result",
            "published_at": "2026-07-29",
            "grade": "C",
            "directly_citable": True,
            "is_current_trigger": True,
        }]
        ready, reason = topic_ops.source_gate(sources, date(2026, 7, 29))
        self.assertFalse(ready)
        self.assertIn("可信核心来源", reason)

    def test_historical_financials_are_allowed_with_a_current_core_source(self) -> None:
        sources = [
            {
                "url": "https://official.example.com/current.pdf",
                "published_at": "2026-07-29",
                "grade": "S",
                "directly_citable": True,
                "is_current_trigger": True,
            },
            {
                "url": "https://official.example.com/annual-2025.pdf",
                "published_at": "2026-03-30",
                "grade": "S",
                "directly_citable": True,
                "is_current_trigger": False,
            },
        ]
        ready, reason = topic_ops.source_gate(sources, date(2026, 7, 29))
        self.assertTrue(ready, reason)


if __name__ == "__main__":
    unittest.main()
