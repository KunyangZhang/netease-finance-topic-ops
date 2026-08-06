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
    def test_group_triage_uses_conservative_default_concurrency(self) -> None:
        self.assertEqual(editorial.DEFAULT_CONCURRENCY, 30)

    def test_grouping_uses_fields_from_first_semantic_review(self) -> None:
        items = [{
            "result_id": "a", "raw": {},
            "review": {
                "subject": "海尔智家", "event_type": "earnings",
                "event_key": "2026年上半年业绩", "report_period": "2026H1",
            },
        }]
        row = editorial.build_grouping_from_semantic_reviews(items)[0]
        group_id = row.pop("candidate_group_id")
        self.assertEqual(row, {
            "result_id": "a", "subject": "海尔智家", "event_type": "earnings",
            "event_key": "2026年上半年业绩", "report_period": "2026H1",
            "reason": "由第一次DeepSeek语义审核同步输出，Python确定性归组",
        })
        self.assertTrue(group_id.startswith("editorial-group-"))

    def test_similar_event_wording_merges_only_with_same_subject_type_and_period(self) -> None:
        def item(result_id: str, event_key: str, period: str = "unspecified") -> dict:
            return {"result_id": result_id, "raw": {}, "review": {
                "subject": "麦当劳", "event_type": "consumer_rights",
                "event_key": event_key, "report_period": period,
            }}
        rows = editorial.build_grouping_from_semantic_reviews([
            item("a", "麦当劳餐盘回收服务责任归属"),
            item("b", "麦当劳餐盘回收责任讨论"),
            item("c", "麦当劳餐盘回收责任讨论", "2026-08"),
        ])
        self.assertEqual(rows[0]["candidate_group_id"], rows[1]["candidate_group_id"])
        self.assertNotEqual(rows[0]["candidate_group_id"], rows[2]["candidate_group_id"])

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

    def test_phase_does_not_split_transport_failures(self) -> None:
        with tempfile.TemporaryDirectory() as directory, patch.object(
            editorial.requests, "post", side_effect=TimeoutError("write operation timed out")
        ):
            client = editorial.ApiClient(args_for(), "secret")
            with self.assertRaises(editorial.BatchTransportError):
                editorial.run_phase(
                    phase="editorial_triage", items=[group("a"), group("b")], batch_size=2,
                    client=client, system_prompt="rules", validator=editorial.validate_decisions,
                    checkpoint=Path(directory) / "checkpoint.json", id_field="candidate_group_id",
                )
        self.assertEqual(client.request_counts["editorial_triage"], 1)

    def test_editorial_prompt_embeds_the_original_agent_rules(self) -> None:
        root = Path(__file__).resolve().parent.parent
        prompt = editorial.editorial_prompt(root, "")
        for name in editorial.RULE_FILES:
            self.assertIn((root / "references" / name).read_text(encoding="utf-8"), prompt)
        self.assertIn("Agent后续只复核promote", prompt)


if __name__ == "__main__":
    unittest.main()
