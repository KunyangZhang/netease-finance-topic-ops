#!/usr/bin/env python3
"""Offline contract tests for grouped DeepSeek editorial triage."""

from __future__ import annotations

import argparse
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import review_editorial_groups_with_deepseek as editorial


def compact_item(result_id: str) -> dict:
    return {
        "result_id": result_id,
        "title": f"title {result_id}",
        "summary": "summary",
        "semantic_review": {"companies": ["测试公司"], "grade": "A"},
    }


def group(group_id: str) -> dict:
    return {
        "candidate_group_id": group_id,
        "subject": "测试公司",
        "event_type": "earnings",
        "event_key": "2026年上半年业绩",
        "report_period": "2026H1",
        "materials": [compact_item("a")],
    }


class FakeResponse:
    status_code = 200
    text = ""

    def __init__(self, payload: dict) -> None:
        self.payload = payload

    def json(self) -> dict:
        return {
            "choices": [{"message": {"content": json.dumps(self.payload, ensure_ascii=False)}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        }


def args_for(**overrides) -> argparse.Namespace:
    values = {
        "model": "deepseek-v4-flash",
        "base_url": "https://api.deepseek.com",
        "concurrency": 2,
        "timeout": 10,
        "retries": 0,
        "max_tokens": 1000,
    }
    values.update(overrides)
    return argparse.Namespace(**values)


class EditorialGroupTests(unittest.TestCase):
    def test_default_concurrency_matches_semantic_review(self) -> None:
        self.assertEqual(editorial.DEFAULT_CONCURRENCY, 1000)

    def test_group_id_uses_subject_event_and_period(self) -> None:
        first = {
            "subject": "礼来", "event_type": "earnings",
            "event_key": "2026年二季度业绩", "report_period": "2026Q2",
        }
        same = {**first, "event_key": "2026 年二季度业绩"}
        changed = {**first, "report_period": "2026H1"}
        self.assertEqual(editorial.candidate_group_id(first), editorial.candidate_group_id(same))
        self.assertNotEqual(editorial.candidate_group_id(first), editorial.candidate_group_id(changed))

    def test_uncertain_drop_is_rejected_so_model_must_promote(self) -> None:
        payload = {"decisions": [{
            "candidate_group_id": "g1", "decision": "drop", "story_route": "D_drop",
            "reason": "仍无法确认是否适合C类", "hard_gate": "no_substantive_consequence",
            "confidence": "medium",
        }]}
        with self.assertRaisesRegex(ValueError, "high-confidence hard gate"):
            editorial.validate_decisions([group("g1")], json.dumps(payload, ensure_ascii=False))

    def test_group_decision_is_propagated_to_every_material(self) -> None:
        grouping = [
            {"result_id": "a", "subject": "广汽集团", "event_type": "sales", "event_key": "7月汽车销量", "report_period": "2026-07"},
            {"result_id": "b", "subject": "广汽集团", "event_type": "sales", "event_key": "7月汽车销量", "report_period": "2026-07"},
        ]
        group_id = editorial.candidate_group_id(grouping[0])
        decisions = [{
            "candidate_group_id": group_id, "decision": "promote", "story_route": "C_newsflash",
            "reason": "广汽7月销量变化具备明确新闻触发", "hard_gate": "", "confidence": "medium",
        }]
        rows = editorial.make_dispositions(grouping, decisions, "deepseek-v4-flash")
        self.assertEqual([row["decision"] for row in rows], ["promote", "promote"])
        self.assertEqual({row["candidate_group_id"] for row in rows}, {group_id})
        self.assertTrue(all(row["topic_id"] is None for row in rows))

    def test_phase_splits_a_bad_batch_and_preserves_all_ids(self) -> None:
        requested_sizes: list[int] = []

        def fake_post(*_args, **kwargs):
            sent = json.loads(kwargs["json"]["messages"][1]["content"])
            requested_sizes.append(len(sent))
            if len(sent) > 1:
                return FakeResponse({"grouping": [{
                    "result_id": "wrong", "subject": "", "event_type": "other",
                    "event_key": "其他", "report_period": "unspecified", "reason": "错误批次",
                }]})
            result_id = sent[0]["result_id"]
            return FakeResponse({"grouping": [{
                "result_id": result_id, "subject": "测试公司", "event_type": "earnings",
                "event_key": "2026年上半年业绩", "report_period": "2026H1", "reason": "统一财报事件",
            }]})

        with tempfile.TemporaryDirectory() as directory, patch.object(
            editorial.requests, "post", side_effect=fake_post
        ):
            client = editorial.ApiClient(args_for(), "secret")
            rows = editorial.run_phase(
                phase="grouping", items=[compact_item("a"), compact_item("b")], batch_size=2,
                client=client, system_prompt=editorial.GROUPING_PROMPT,
                validator=editorial.validate_grouping,
                checkpoint=Path(directory) / "checkpoint.json", id_field="result_id",
            )
        self.assertEqual([row["result_id"] for row in rows], ["a", "b"])
        self.assertEqual(requested_sizes, [2, 1, 1])
        self.assertEqual(client.request_counts["grouping"], 3)
        self.assertEqual(len(client.failure_history), 1)

    def test_editorial_prompt_embeds_the_original_agent_rules(self) -> None:
        root = Path(__file__).resolve().parent.parent
        prompt = editorial.editorial_prompt(root, "")
        for name in editorial.RULE_FILES:
            self.assertIn((root / "references" / name).read_text(encoding="utf-8"), prompt)
        self.assertIn("Agent后续只复核promote", prompt)


if __name__ == "__main__":
    unittest.main()
