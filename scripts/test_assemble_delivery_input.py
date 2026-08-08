#!/usr/bin/env python3
"""Tests for deterministic candidate-group linkage during delivery assembly."""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parent / "assemble_delivery_input.py"


class AssembleDeliveryTests(unittest.TestCase):
    def run_assemble(self, topics: list[dict]) -> tuple[subprocess.CompletedProcess, dict | None]:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "raw.json").write_text(json.dumps({"run": {}, "raw_materials": []}), encoding="utf-8")
            (root / "reviews.json").write_text(json.dumps({"reviews": []}), encoding="utf-8")
            (root / "dispositions.json").write_text(json.dumps({
                "editorial_material_dispositions": [
                    {"result_id": "r1", "decision": "promote", "candidate_group_id": "g1", "topic_id": None},
                    {"result_id": "r2", "decision": "promote", "candidate_group_id": "g1", "topic_id": None},
                    {"result_id": "r3", "decision": "drop", "candidate_group_id": "g2", "topic_id": "stale"},
                ]
            }), encoding="utf-8")
            (root / "topics.json").write_text(json.dumps({"topics": topics}), encoding="utf-8")
            output = root / "output.json"
            result = subprocess.run([
                "python", str(SCRIPT), "--raw", str(root / "raw.json"),
                "--reviews", str(root / "reviews.json"),
                "--dispositions", str(root / "dispositions.json"),
                "--topics", str(root / "topics.json"), "--output", str(output),
            ], capture_output=True, text=True, encoding="utf-8", check=False)
            payload = json.loads(output.read_text(encoding="utf-8")) if output.is_file() else None
            return result, payload

    def test_only_agent_confirmed_group_enters_delivery(self) -> None:
        result, payload = self.run_assemble([{
            "topic_id": "topic-1", "status": "submitted", "candidate_group_ids": ["g1"],
        }])
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = payload["editorial_material_dispositions"]
        self.assertEqual([row["topic_id"] for row in rows], ["topic-1", "topic-1"])
        self.assertTrue(all(row["decision"] == "promote" for row in rows))
        self.assertTrue(all(row["evaluated_by"] == "Agent editorial confirmation" for row in rows))

    def test_unselected_promote_groups_stay_out_of_delivery(self) -> None:
        result, payload = self.run_assemble([])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(payload["editorial_material_dispositions"], [])

    def test_rejected_topic_never_enters_delivery(self) -> None:
        result, payload = self.run_assemble([{
            "topic_id": "topic-1", "status": "rejected", "candidate_group_ids": ["g1"],
        }])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(payload["topics"], [])

    def test_feature_and_deep_selection_is_capped_at_ten(self) -> None:
        topics = [
            {
                "topic_id": f"topic-{index}",
                "status": "submitted",
                "candidate_group_ids": [f"g{index}"],
                "article_class": "information_feature" if index % 2 else "deep_feature",
            }
            for index in range(11)
        ]
        result, _ = self.run_assemble(topics)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("exceed the 10-topic cap: 11", result.stderr)

    def test_information_briefs_do_not_count_toward_the_word_cap(self) -> None:
        topics = [
            {
                "topic_id": f"brief-{index}",
                "status": "submitted",
                "candidate_group_ids": [f"g{index}"],
                "article_class": "information_brief",
            }
            for index in range(12)
        ]
        result, payload = self.run_assemble(topics)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(payload["topics"]), 12)
        self.assertTrue(all(
            str(item.get("article_class") or "") == "information_brief"
            for item in payload["topics"]
        ))


if __name__ == "__main__":
    unittest.main()
