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

    def test_promote_group_is_linked_without_agent_editing_each_material(self) -> None:
        result, payload = self.run_assemble([{
            "topic_id": "topic-1", "candidate_group_ids": ["g1"],
        }])
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = payload["editorial_material_dispositions"]
        self.assertEqual([row["topic_id"] for row in rows], ["topic-1", "topic-1", None])

    def test_unreviewed_promote_group_fails_assembly(self) -> None:
        result, payload = self.run_assemble([])
        self.assertNotEqual(result.returncode, 0)
        self.assertIsNone(payload)
        self.assertIn("promote groups were not reviewed by Agent", result.stderr)


if __name__ == "__main__":
    unittest.main()
