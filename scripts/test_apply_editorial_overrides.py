#!/usr/bin/env python3
"""Tests for evidence-preserving editorial topic rewrites."""

from __future__ import annotations

import unittest

from apply_editorial_overrides import apply_overrides


def base_payload(status: str = "submitted") -> dict:
    return {
        "topics": [{
            "topic_id": "topic-1",
            "status": status,
            "suggested_title": "旧标题",
            "sources": [{"source_id": "source-1", "title": "公告"}],
            "sections": [],
        }]
    }


class ApplyEditorialOverridesTests(unittest.TestCase):
    def test_rewrites_editorial_fields_and_preserves_evidence(self) -> None:
        result = apply_overrides(base_payload(), {
            "topics": [{
                "topic_id": "topic-1",
                "suggested_title": "新标题",
                "news_trigger": [{"text": "最新事实", "source_ids": ["source-1"]}],
                "sections": [{"points": [{"facts": [], "source_ids": ["source-1"]}]}],
            }]
        })
        topic = result["topics"][0]
        self.assertEqual(topic["suggested_title"], "新标题")
        self.assertEqual(topic["status"], "submitted")
        self.assertEqual(topic["sources"], [{"source_id": "source-1", "title": "公告"}])

    def test_rejects_unknown_evidence(self) -> None:
        with self.assertRaisesRegex(ValueError, "unknown source_ids"):
            apply_overrides(base_payload(), {
                "topics": [{
                    "topic_id": "topic-1",
                    "news_trigger": [{"text": "最新事实", "source_ids": ["unknown"]}],
                }]
            })

    def test_rejects_non_final_topic(self) -> None:
        with self.assertRaisesRegex(ValueError, "not an audited final topic"):
            apply_overrides(base_payload("candidate"), {
                "topics": [{"topic_id": "topic-1", "suggested_title": "新标题"}]
            })

    def test_rejects_audit_field_override(self) -> None:
        with self.assertRaisesRegex(ValueError, "non-editorial fields"):
            apply_overrides(base_payload(), {
                "topics": [{"topic_id": "topic-1", "status": "approved"}]
            })


if __name__ == "__main__":
    unittest.main()
