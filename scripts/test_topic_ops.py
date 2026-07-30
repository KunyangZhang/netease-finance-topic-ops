#!/usr/bin/env python3
"""Tests for the original-pool and post-candidate evidence gates."""

from __future__ import annotations

import unittest
from datetime import date

import topic_ops


class GateTests(unittest.TestCase):
    def test_s_grade_aggregator_item_counts_its_direct_source_url(self) -> None:
        item = {
            "source_channel": "36氪",
            "source_url": "https://static.sse.com.cn/disclosure/notice.pdf",
            "grade": "S",
        }
        self.assertEqual(topic_ops.material_source_name(item), "上海证券交易所")

    def test_original_pool_does_not_require_s_grade_materials(self) -> None:
        sources = ["界面新闻", "澎湃新闻", "虎嗅", "36氪", "金错刀"]
        raw_materials = []
        reviews = []
        for index in range(100):
            source = sources[index // 20]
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
            "searches": [{"source_channel": source} for source in [*sources, "腾讯新闻 CLI"]],
        }
        gate = topic_ops.search_gate(payload, date(2026, 7, 29))
        self.assertTrue(gate["ready"], gate["failures"])
        self.assertEqual(gate["s_grade_materials"], 0)

    def test_twenty_s_sources_are_checked_after_candidates_exist(self) -> None:
        def source(index: int) -> dict:
            return {
                "url": f"https://official.example.com/{index}",
                "published_at": "2026-07-29",
                "grade": "S",
                "directly_citable": True,
            }

        topics = [{"topic_id": "t1", "sources": [source(index) for index in range(19)]}]
        self.assertFalse(topic_ops.candidate_evidence_gate(topics, date(2026, 7, 29))["ready"])
        topics[0]["sources"].append(source(19))
        self.assertTrue(topic_ops.candidate_evidence_gate(topics, date(2026, 7, 29))["ready"])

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
