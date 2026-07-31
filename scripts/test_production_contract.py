#!/usr/bin/env python3
"""Regression tests for the fixed daily production contract."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import collect_named_sources as collector
from validate_outputs import validate_web


ROOT = Path(__file__).resolve().parent.parent


class ProductionContractTests(unittest.TestCase):
    def test_original_pool_is_exactly_six_named_sources(self) -> None:
        self.assertEqual(
            collector.REQUIRED_SOURCES,
            ("界面新闻", "澎湃新闻", "虎嗅", "36氪", "金错刀", "腾讯新闻 CLI"),
        )
        source = (ROOT / "scripts" / "collect_named_sources.py").read_text(encoding="utf-8")
        self.assertNotIn("IT之家", source)
        self.assertNotIn("web_search", source.lower())

    def test_skill_declares_one_fixed_pipeline(self) -> None:
        text = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("固定六源全量采集", text)
        self.assertIn("DeepSeek语义审核", text)
        self.assertIn("DeepSeek初改 -> Codex范例复审 -> DeepSeek终改", text)
        self.assertIn("references/final-quality-loop.md", text)
        self.assertNotIn("2至3个递进矛盾", text)
        self.assertNotIn("test_named_sources.py", text)

    def test_deepseek_is_a_required_portable_credential(self) -> None:
        manifest = json.loads((ROOT / "assets" / "portable-manifest.json").read_text(encoding="utf-8"))
        names = {item["name"] for item in manifest["required_api_keys_for_full_coverage"]}
        self.assertEqual(names, {"Tencent News API Key", "DEEPSEEK_API_KEY"})

    def test_web_dashboard_must_link_matching_delivery_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = root / "topic-ledger.sqlite"
            xlsx = root / "2026-07-31-topic-ledger.xlsx"
            docx = root / "2026-07-31-finance-topics.docx"
            for path in (db, xlsx, docx):
                path.write_bytes(b"test")
            (root / "index.html").write_text(
                f"{db.name} {xlsx.name} {docx.name}", encoding="utf-8"
            )
            (root / "audit.html").write_text("固定六源审计", encoding="utf-8")
            self.assertTrue(validate_web(root, docx, xlsx, db)["complete"])

    def test_directed_topics_use_the_directed_source_exception(self) -> None:
        source = (ROOT / "scripts" / "validate_outputs.py").read_text(encoding="utf-8")
        self.assertIn("d.actor='website-adhoc'", source)
        self.assertIn("upper(s.grade)='S' AND s.directly_citable=1", source)


if __name__ == "__main__":
    unittest.main()
