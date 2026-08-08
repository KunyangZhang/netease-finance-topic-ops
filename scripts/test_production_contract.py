#!/usr/bin/env python3
"""Regression tests for the fixed daily production contract."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import collect_named_sources as collector
from validate_outputs import (
    validate_contradictions, validate_editorial_group_artifacts, validate_web,
)


ROOT = Path(__file__).resolve().parent.parent


class ProductionContractTests(unittest.TestCase):
    def test_original_pool_is_exactly_twelve_named_sources(self) -> None:
        self.assertEqual(
            collector.REQUIRED_SOURCES,
            ("界面新闻", "澎湃新闻", "虎嗅", "36氪", "腾讯新闻 CLI", "同花顺财经",
             "新京报财经", "第一财经", "每日经济新闻", "凤凰财经", "央视财经", "新浪财经"),
        )
        source = (ROOT / "scripts" / "collect_named_sources.py").read_text(encoding="utf-8")
        self.assertNotIn("IT之家", source)
        self.assertNotIn("web_search", source.lower())

    def test_skill_declares_one_fixed_pipeline(self) -> None:
        text = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("固定十二源采集", text)
        self.assertIn("DeepSeek逐条语义审核", text)
        self.assertIn("DeepSeek一次性逐条审核并输出主体/事件/报告期", text)
        self.assertIn("Python确定性归组", text)
        self.assertIn("agent内部复核全部promote组", text)
        self.assertIn("并行一题一子agent质量闭环", text)
        self.assertIn("agent_type=luna_worker", text)
        self.assertIn("一次性并行提交`N`个上下文隔离的`luna_worker`子agent", text)
        self.assertIn("references/final-quality-loop.md", text)
        quality_loop = (ROOT / "references" / "final-quality-loop.md").read_text(encoding="utf-8")
        self.assertIn("agent_type=luna_worker", quality_loop)
        self.assertIn("仍须先提交全部N个任务", quality_loop)
        self.assertNotIn("2至3个递进矛盾", text)
        self.assertNotIn("test_named_sources.py", text)

    def test_grouped_editorial_triage_uses_original_agent_rules_and_hard_gated_drops(self) -> None:
        script = (ROOT / "scripts" / "review_editorial_groups_with_deepseek.py").read_text(encoding="utf-8")
        assembler = (ROOT / "scripts" / "assemble_delivery_input.py").read_text(encoding="utf-8")
        ingest = (ROOT / "scripts" / "topic_ops.py").read_text(encoding="utf-8")
        for name in (
            "selection-value-gate.md", "article-classification.md", "editorial-rules.md",
            "topic-selection-guidance.md", "source-reliability.md", "editorial-working-prompt.md",
        ):
            self.assertIn(name, script)
        self.assertIn("Agent后续只复核promote", script)
        self.assertIn("build_grouping_from_semantic_reviews", script)
        self.assertIn("DEFAULT_CONCURRENCY = 30", script)
        self.assertIn("confidence != \"high\"", script)
        self.assertIn('{"submitted", "approved"}', assembler)
        self.assertIn('"Agent editorial confirmation"', assembler)
        self.assertIn("--require-grouped-editorial-dispositions", ingest)

    def test_editorial_prompt_uses_evidence_driven_length_and_structure(self) -> None:
        text = (ROOT / "references" / "editorial-working-prompt.md").read_text(encoding="utf-8")
        self.assertIn("未注明时不设默认字数", text)
        self.assertIn("一条不断裂的完整主线", text)
        self.assertIn("不要求凑齐“结果、原因、检验”", text)
        self.assertNotIn("800 至 1300 字", text)
        self.assertNotIn("拆出 2 至 3 个板块", text)

    def test_core_data_must_be_listed_concisely_without_losing_comparability(self) -> None:
        skill = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        prompt = (ROOT / "references" / "editorial-working-prompt.md").read_text(encoding="utf-8")
        schema = (ROOT / "references" / "ledger-schema.md").read_text(encoding="utf-8")
        for text in (skill, prompt, schema):
            self.assertIn("最少充分数据", text)
            self.assertIn("可比口径", text)
        self.assertIn("一眼扫完的数据链", prompt)

    def test_outline_prompt_embeds_fixed_exemplars_for_both_deepseek_turns(self) -> None:
        outline = (ROOT / "references" / "writing-outline-prompt.md").read_text(encoding="utf-8")
        skill = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        website_prompt = (ROOT / "website" / "app" / "prompts.py").read_text(encoding="utf-8")
        self.assertIn("张小泉剪刀剪鲜鱼时手柄断裂", outline)
        self.assertIn("绝味鸭脖上市首亏，两年闭店超5000家", outline)
        self.assertIn("严禁把范文中的企业事实、数字、时间、因果、评价或结论移植", outline)
        self.assertIn("第一轮DeepSeek生成提纲初稿时", skill)
        self.assertIn("第二轮也必须保留两篇范文全文", skill)
        self.assertIn("实际放入发送给DeepSeek的system/user上下文", website_prompt)
        self.assertIn("其中包含两篇固定范文全文", website_prompt)
        self.assertIn("outline_rules=outline_rules", website_prompt)

    def test_removed_selection_vetoes_do_not_return(self) -> None:
        gate = (ROOT / "references" / "selection-value-gate.md").read_text(encoding="utf-8")
        guidance = (ROOT / "references" / "topic-selection-guidance.md").read_text(encoding="utf-8")
        ingest = (ROOT / "scripts" / "topic_ops.py").read_text(encoding="utf-8")
        self.assertNotIn("核心矛盾不是行业常态", gate)
        self.assertNotIn("non_routine_conflict", gate)
        self.assertNotIn("热度题优先满足", guidance)
        self.assertNotIn("企业具有公众认知度", guidance)
        self.assertNotIn("企业认知度低", guidance)
        self.assertNotIn("网易或其他媒体已完整覆盖", guidance)
        self.assertNotIn("争议性商业事件没有企业正式回应", guidance)
        self.assertNotIn('status = "duplicate"', ingest)

    def test_skill_requires_four_of_six_data_chain_stages(self) -> None:
        text = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("最新数据 -> 历史趋势 -> 同行参照 -> 原因拆解 -> 财务影响 -> 风险情景", text)
        self.assertIn("至少形成四个", text)

    def test_selection_requires_company_subject_and_china_business_for_foreign_companies(self) -> None:
        skill = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        rules = (ROOT / "references" / "editorial-rules.md").read_text(encoding="utf-8")
        reviewer = (ROOT / "scripts" / "review_with_deepseek.py").read_text(encoding="utf-8")
        for text in (skill, rules, reviewer):
            self.assertIn("纯政策", text)
            self.assertIn("中国区业务", text)
        self.assertIn("只有全球总部动态、海外业务或全球财务数据而没有中国区关联的一律排除", reviewer)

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
            (root / "audit.html").write_text("固定十二源审计", encoding="utf-8")
            self.assertTrue(validate_web(root, docx, xlsx, db)["complete"])

    def test_grouped_editorial_artifacts_require_hard_gate_audit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "deepseek-editorial-groups.json").write_text(json.dumps({
                "material_grouping": [{"result_id": "r1"}],
                "candidate_groups": [{"candidate_group_id": "g1"}],
            }), encoding="utf-8")
            (root / "deepseek-editorial-grouping-audit.json").write_text("{}", encoding="utf-8")
            (root / "deepseek-editorial-dispositions.json").write_text(json.dumps({
                "editorial_material_dispositions": [{"result_id": "r1"}],
            }), encoding="utf-8")
            (root / "deepseek-editorial-disposition-audit.json").write_text(json.dumps({
                "all_drop_decisions_are_high_confidence_hard_gates": True,
                "agent_review_scope": "promote_groups_only",
            }), encoding="utf-8")
            result = validate_editorial_group_artifacts(root, required=True)
            self.assertTrue(result["complete"])
            self.assertEqual(result["candidate_groups"], 1)

    def test_validation_accepts_trusted_citable_sources_without_an_official_page(self) -> None:
        source = (ROOT / "scripts" / "validate_outputs.py").read_text(encoding="utf-8")
        generator = (ROOT / "scripts" / "generate_report.py").read_text(encoding="utf-8")
        self.assertIn("d.actor='website-adhoc'", source)
        self.assertIn("upper(s.grade) IN ('S','A','B')", source)
        self.assertIn('TRUSTED_CORE_SOURCE_GRADES = {"S", "A", "B"}', generator)
        self.assertNotIn('upper() == "S"', generator)
        self.assertNotIn("候选补证后的S级资料不足20条", source)

        skill = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("官方原文和一手文件优先，但不是选题成立的硬门槛", skill)
        self.assertIn("不设置S级资料数量配额", skill)

    def test_daily_delivery_requires_at_least_two_topics_without_an_upper_limit(self) -> None:
        skill = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        validator = (ROOT / "scripts" / "validate_outputs.py").read_text(encoding="utf-8")
        self.assertIn("每日正式任务最终报送至少2条，整体不设数量上限", skill)
        self.assertNotIn("报送选题超过4条", (ROOT / "scripts" / "generate_report.py").read_text(encoding="utf-8"))
        self.assertIn("final_count_warning", validator)
        self.assertNotIn("0至4", skill)
        self.assertNotIn("final_count >", validator)

    def test_feature_and_deep_word_selection_is_strictly_capped_at_ten(self) -> None:
        skill = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        classification = (ROOT / "references" / "article-classification.md").read_text(encoding="utf-8")
        generator = (ROOT / "scripts" / "generate_report.py").read_text(encoding="utf-8")
        validator = (ROOT / "scripts" / "validate_outputs.py").read_text(encoding="utf-8")
        assembler = (ROOT / "scripts" / "assemble_delivery_input.py").read_text(encoding="utf-8")
        ingest = (ROOT / "scripts" / "topic_ops.py").read_text(encoding="utf-8")
        for text in (generator, validator, assembler, ingest):
            self.assertIn("WORD_MAX_TOPICS = 10", text)
            self.assertIn("WORD_ARTICLE_CLASSES", text)
        self.assertIn("最多10篇", skill)
        self.assertIn("只进前端", skill)
        self.assertIn("不生成Word", classification)
        self.assertIn("word_eligible", validator)
        self.assertIn("exceed the ", assembler)
        self.assertIn("-topic cap: ", assembler)
        self.assertIn("exceed the ", ingest)
        self.assertIn("-topic cap: ", ingest)

    def test_partial_source_coverage_is_a_warning_not_a_pipeline_blocker(self) -> None:
        skill = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        channel_rules = (ROOT / "references" / "channel-priority.md").read_text(encoding="utf-8")
        validator = (ROOT / "scripts" / "validate_outputs.py").read_text(encoding="utf-8")
        prompt = (ROOT / "website" / "app" / "prompts.py").read_text(encoding="utf-8")
        self.assertIn("不得阻断DeepSeek", skill)
        self.assertIn("继续使用现有原始池进入DeepSeek", channel_rules)
        self.assertNotIn("某一来源失败时停止进入DeepSeek阶段", channel_rules)
        self.assertIn('warnings.append(f"固定十二源覆盖受限', validator)
        self.assertNotIn('failures.append(f"固定十二源存在失败', validator)
        self.assertIn("只记覆盖警告，不得阻断DeepSeek", prompt)

    def test_submission_requires_familiar_consumer_companies_and_keeps_more_eligible_topics(self) -> None:
        skill = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        gate = (ROOT / "references" / "selection-value-gate.md").read_text(encoding="utf-8")
        workbook = (ROOT / "scripts" / "build_workbook.mjs").read_text(encoding="utf-8")
        classification = (ROOT / "references" / "article-classification.md").read_text(encoding="utf-8")
        self.assertIn("全国性知名企业、大众熟知品牌", skill)
        self.assertIn("小众或只在专业圈层有认知的企业一律不得进入", skill)
        self.assertIn("不得把合格结果压缩到少数几条", gate)
        self.assertIn("优先选择存在可证实同行对比", gate)
        self.assertIn("以前有报道且三天内无新增事实即淘汰", gate)
        self.assertNotIn("超过3天且无新增事实", workbook)
        self.assertNotIn("最近三日有明确新增事件", classification)

    def test_validation_rejects_generic_or_cross_topic_contradictions(self) -> None:
        rows = [
            ("topic-1", json.dumps(["现有资料能证明事件和直接后果，但仍需拆分形成机制与持续性"], ensure_ascii=False)),
            ("topic-2", json.dumps(["相同的具体矛盾"], ensure_ascii=False)),
            ("topic-3", json.dumps(["相同的具体矛盾"], ensure_ascii=False)),
        ]
        violations = validate_contradictions(rows)
        self.assertTrue(any("通用矛盾模板" in item for item in violations))
        self.assertTrue(any("跨题重复矛盾" in item for item in violations))


if __name__ == "__main__":
    unittest.main()
