#!/usr/bin/env python3
"""Offline tests for DeepSeek review recovery and checkpoint resume."""

from __future__ import annotations

import argparse
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import review_with_deepseek as review


class FakeResponse:
    status_code = 200
    text = ""

    def __init__(self, rows: list[dict]) -> None:
        self.rows = rows

    def json(self) -> dict:
        return {
            "choices": [{"message": {"content": json.dumps({"reviews": self.rows})}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        }


def item(result_id: str) -> dict:
    return {"result_id": result_id, "title": f"title {result_id}", "url": f"https://example.com/{result_id}"}


def included(result_id: str) -> dict:
    return {
        "result_id": result_id,
        "decision": "include",
        "industry": "零售",
        "companies": ["测试公司"],
        "source_channel": "测试来源",
        "channel_category": "authoritative_media",
        "grade": "A",
        "subject": "测试公司",
        "event_type": "earnings",
        "event_key": "2026年上半年业绩",
        "report_period": "2026H1",
        "reason": "资料讨论零售企业经营事件",
    }


def args_for(root: Path, **overrides) -> argparse.Namespace:
    values = {
        "output": str(root / "reviews.json"),
        "audit": str(root / "audit.json"),
        "checkpoint": str(root / "checkpoint.json"),
        "no_resume": False,
        "model": "deepseek-v4-flash",
        "base_url": "https://api.deepseek.com",
        "batch_size": 3,
        "repair_batch_size": 1,
        "repair_rounds": 2,
        "concurrency": 1,
        "retries": 0,
        "timeout": 10,
        "max_tokens": 1000,
    }
    values.update(overrides)
    return argparse.Namespace(**values)


class ReviewRecoveryTests(unittest.TestCase):
    def test_include_company_array_is_deterministically_truncated(self) -> None:
        row = included("a")
        row["companies"] = [f"公司{i}" for i in range(7)]
        normalized = review.validate_batch([item("a")], [row])[0]
        self.assertEqual(normalized["companies"], [f"公司{i}" for i in range(5)])
        self.assertTrue(normalized["companies_truncated"])

    def test_default_concurrency_is_fully_opened_to_1000(self) -> None:
        self.assertEqual(review.DEFAULT_CONCURRENCY, 1000)

    def test_system_prompt_uses_a_broad_consumer_material_gate(self) -> None:
        self.assertIn("进行宽口径语义判断", review.SYSTEM_PROMPT)
        self.assertIn("就优先include", review.SYSTEM_PROMPT)
        self.assertIn("已有历史报道", review.SYSTEM_PROMPT)
        self.assertIn("企业知名度待编辑判断", review.SYSTEM_PROMPT)
        self.assertIn("纯工业制造、企业服务", review.SYSTEM_PROMPT)

    def test_source_metadata_is_sent_to_reviewer(self) -> None:
        material = item("a")
        material.update({
            "is_original": True,
            "source_label": "原创",
            "source_url": "https://example.com/original",
        })
        sent: list[dict] = []

        def fake_post(*_args, **kwargs):
            sent.extend(json.loads(kwargs["json"]["messages"][1]["content"]))
            return FakeResponse([included("a")])

        with tempfile.TemporaryDirectory() as directory, patch.object(
            review.requests, "post", side_effect=fake_post
        ):
            reviewer = review.Reviewer(args_for(Path(directory)), "secret")
            reviewer.request_batch(1, [material])
        self.assertIs(sent[0]["is_original"], True)
        self.assertEqual(sent[0]["source_label"], "原创")
        self.assertEqual(sent[0]["source_url"], "https://example.com/original")

    def test_bad_batch_is_automatically_repaired_in_smaller_batches(self) -> None:
        materials = [item("a"), item("b"), item("c")]
        request_sizes: list[int] = []

        def fake_post(*_args, **kwargs):
            sent = json.loads(kwargs["json"]["messages"][1]["content"])
            request_sizes.append(len(sent))
            if len(sent) > 1:
                return FakeResponse([included("wrong-id")])
            return FakeResponse([included(sent[0]["result_id"])])

        with tempfile.TemporaryDirectory() as directory, patch.object(review.requests, "post", side_effect=fake_post):
            payload, audit = review.execute_review(args_for(Path(directory)), "secret", materials)
            self.assertEqual(payload["schema_version"], review.REVIEW_SCHEMA_VERSION)
            self.assertEqual(payload["company_statistics"]["included_materials"], 3)
            self.assertEqual(payload["company_statistics"]["companies"][0], {
                "company": "测试公司", "source_count": 3,
            })
            self.assertEqual([row["result_id"] for row in payload["reviews"]], ["a", "b", "c"])
            self.assertEqual(request_sizes, [3, 1, 1, 1])
            self.assertEqual(audit["missing_ids"], [])
            self.assertEqual(audit["failed_batches"], [])
            self.assertEqual(len(audit["failure_history"]), 1)
            checkpoint = json.loads((Path(directory) / "checkpoint.json").read_text(encoding="utf-8"))
            self.assertEqual(len(checkpoint["reviews"]), 3)

    def test_resume_skips_ids_already_in_checkpoint(self) -> None:
        materials = [item("a"), item("b"), item("c")]
        requested_ids: list[str] = []

        def fake_post(*_args, **kwargs):
            sent = json.loads(kwargs["json"]["messages"][1]["content"])
            requested_ids.extend(row["result_id"] for row in sent)
            return FakeResponse([included(row["result_id"]) for row in sent])

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            resumed = included("a")
            resumed.update({"screened_by": "prior-run", "screened_at": "2026-07-29T10:00:00+08:00"})
            review.atomic_write_json(root / "checkpoint.json", {
                "schema_version": review.REVIEW_SCHEMA_VERSION, "reviews": [resumed]
            })
            with patch.object(review.requests, "post", side_effect=fake_post):
                payload, audit = review.execute_review(args_for(root), "secret", materials)
            self.assertEqual(requested_ids, ["b", "c"])
            self.assertEqual(audit["resumed_count"], 1)
            self.assertEqual(len(payload["reviews"]), 3)


if __name__ == "__main__":
    unittest.main()
