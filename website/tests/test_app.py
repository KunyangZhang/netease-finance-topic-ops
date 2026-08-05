from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import app


class TopicOpsAppTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.lifecycle_patches = [
            patch("app.main.db.recover_interrupted_jobs"),
            patch("app.main.sched.start"),
            patch("app.main.sched.stop"),
        ]
        for lifecycle_patch in cls.lifecycle_patches:
            lifecycle_patch.start()
        cls.client_ctx = TestClient(app)
        cls.client = cls.client_ctx.__enter__()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.client_ctx.__exit__(None, None, None)
        for lifecycle_patch in reversed(cls.lifecycle_patches):
            lifecycle_patch.stop()

    def test_dashboard_and_classification_are_rendered(self) -> None:
        response = self.client.get("/?date=2026-07-30")
        self.assertEqual(response.status_code, 200)
        self.assertIn("稿件分类", response.text)
        self.assertIn("资讯-小稿件", response.text)

    def test_summary_matches_real_ledger(self) -> None:
        payload = self.client.get("/api/summary?date=2026-07-30").json()
        self.assertFalse(payload["ledger_missing"])
        self.assertEqual(payload["submitted"], 4)
        self.assertEqual(payload["passed"], 3)
        self.assertGreaterEqual(payload["raw_materials"], 100)

    def test_dashboard_uses_ledger_for_selected_date(self) -> None:
        payload = self.client.get("/api/summary?date=2026-07-31").json()
        self.assertFalse(payload["ledger_missing"])
        submitted = self.client.get(
            "/api/topics?date=2026-07-31&group=submitted"
        ).json()["topics"]
        self.assertEqual(payload["submitted"], len(submitted))
        topics = self.client.get("/api/topics?date=2026-07-31&group=all").json()["topics"]
        self.assertEqual(len(topics), 7)
        self.assertTrue(all(item["discovered_date"] == "2026-07-31" for item in topics))

    def test_sqlite_download_uses_selected_date(self) -> None:
        response = self.client.get("/api/artifacts?date=2026-07-31&type=sqlite&check=1")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["exists"])

    def test_quality_status_is_available_for_daily_page(self) -> None:
        response = self.client.get("/api/quality?date=2026-07-31")
        self.assertEqual(response.status_code, 200)
        self.assertIn("complete", response.json())
        self.assertIn("files", response.json())

    def test_topics_include_article_class_fields(self) -> None:
        response = self.client.get("/api/topics?date=2026-07-30&group=submitted")
        self.assertEqual(response.status_code, 200)
        topics = response.json()["topics"]
        self.assertEqual(len(topics), 4)
        self.assertEqual(sum(item["article_class"] == "information_brief" for item in topics), 3)
        self.assertEqual(sum(item["article_class"] == "information_feature" for item in topics), 1)
        self.assertTrue(all(item["article_class_label"] for item in topics))

    def test_topic_detail_has_structured_editorial_data(self) -> None:
        response = self.client.get("/api/topics/2026-07-30-innolight-h-listing-buyback")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["editorial"]["article_class"], "information_brief")
        self.assertIn('"text"', payload["editorial"]["news_trigger_json"])

    def test_ledger_search_returns_materials_jobs_and_topic_outcomes(self) -> None:
        rejected = self.client.get(
            "/api/search", params={"q": "东鹏饮料"}
        )
        self.assertEqual(rejected.status_code, 200)
        rejected_payload = rejected.json()
        topic = next(item for item in rejected_payload["topics"] if item["company"] == "东鹏饮料")
        self.assertIn("尚未形成", topic["outcome_reason"])

        directed = self.client.get(
            "/api/search", params={"q": "渔翁信息"}
        )
        self.assertEqual(directed.status_code, 200)
        directed_payload = directed.json()
        self.assertTrue(directed_payload["materials"])
        self.assertTrue(directed_payload["sources"])
        self.assertTrue(directed_payload["jobs"])
        self.assertTrue(directed_payload["topics"][0]["outcome_reason"])

        self.assertEqual(
            self.client.get("/api/search", params={"q": "渔"}).status_code,
            400,
        )

        nike = self.client.get("/api/search", params={"q": "耐克"})
        self.assertEqual(nike.status_code, 200)
        nike_materials = nike.json()["materials"]
        self.assertTrue(nike_materials)
        self.assertTrue(any(
            "编辑去向未记录" in item["pipeline_outcome"] for item in nike_materials
        ))

        selected = self.client.get("/api/search", params={"q": "长安汽车"})
        self.assertEqual(selected.status_code, 200)
        selected_topic = next(
            item for item in selected.json()["topics"] if item["company"] == "长安汽车"
        )
        self.assertIn("入选依据", selected_topic["outcome_reason"])
        self.assertIn("网易财经", selected_topic["outcome_reason"])

    def test_ledger_search_is_unlimited_by_default_and_can_be_limited(self) -> None:
        empty = {"materials": [], "sources": [], "topics": [], "ledger_missing": False}
        with patch("app.main.db.search_ledger", return_value=empty) as search_ledger, \
             patch("app.main.db.search_jobs", return_value=[]) as search_jobs:
            response = self.client.get("/api/search", params={"q": "测试"})
            self.assertEqual(response.status_code, 200)
            search_ledger.assert_called_once_with("测试", None)
            search_jobs.assert_called_once_with("测试", None)

        with patch("app.main.db.search_ledger", return_value=empty) as search_ledger, \
             patch("app.main.db.search_jobs", return_value=[]) as search_jobs:
            response = self.client.get("/api/search", params={"q": "测试", "limit": 80})
            self.assertEqual(response.status_code, 200)
            search_ledger.assert_called_once_with("测试", 80)
            search_jobs.assert_called_once_with("测试", 80)

    def test_ledger_page_contains_keyword_search(self) -> None:
        response = self.client.get("/ledger?q=东鹏饮料")
        self.assertEqual(response.status_code, 200)
        self.assertIn("ledger-search-form", response.text)
        self.assertIn("原始资料来源结构", response.text)
        self.assertIn("选题去向", response.text)
        self.assertNotIn("原始台账", response.text)
        self.assertNotIn("ledger-search-date", response.text)

    def test_ledger_insights_reports_twelve_source_mix(self) -> None:
        response = self.client.get("/api/ledger-insights?date=2026-08-02")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertFalse(payload["missing"])
        self.assertEqual(
            [item["source"] for item in payload["sources"]],
            ["界面新闻", "澎湃新闻", "虎嗅", "36氪", "腾讯新闻", "同花顺财经",
             "新京报财经", "第一财经", "每日经济新闻", "凤凰财经", "央视财经", "新浪财经"],
        )
        self.assertEqual(sum(item["count"] for item in payload["sources"]), payload["raw_total"])
        self.assertAlmostEqual(sum(item["share"] for item in payload["sources"]), 100, delta=0.05)

    def test_nested_canonical_artifacts_are_downloadable(self) -> None:
        for kind, expected in (("word", "2026-07-30-finance-topics.docx"),
                               ("xlsx", "2026-07-30-topic-ledger.xlsx")):
            check = self.client.get(f"/api/artifacts?date=2026-07-30&type={kind}&check=1")
            self.assertEqual(check.status_code, 200)
            self.assertEqual(check.json()["name"], expected)
            download = self.client.get(f"/api/artifacts?date=2026-07-30&type={kind}")
            self.assertEqual(download.status_code, 200)
            self.assertGreater(len(download.content), 1000)

    def test_daily_and_adhoc_word_downloads_are_isolated(self) -> None:
        daily = self.client.get("/api/artifacts?date=2026-07-31&type=word")
        self.assertEqual(daily.status_code, 200)
        self.assertIn("2026-07-31-finance-topics.docx", daily.headers["content-disposition"])

        job_id = "20260731-38774b7b"
        task = self.client.get(f"/api/jobs/{job_id}/artifacts/word")
        self.assertEqual(task.status_code, 200)
        self.assertIn("yuwang-information-topic.docx", task.headers["content-disposition"])
        self.assertNotEqual(daily.content, task.content)

        detail = self.client.get(f"/jobs/{job_id}")
        self.assertEqual(detail.status_code, 200)

    def test_dates_and_table_names_are_validated(self) -> None:
        self.assertEqual(self.client.get("/api/artifacts?date=../../etc&type=word").status_code, 400)
        self.assertEqual(self.client.get("/api/db/not-a-table").status_code, 404)

    def test_prompt_requires_at_least_two_topics_without_an_upper_limit(self) -> None:
        response = self.client.post("/api/preview", json={"job_type": "manual", "biz_date": "2026-07-30"})
        self.assertEqual(response.status_code, 200)
        prompt = response.json()["prompt"]
        self.assertIn("选择至少2条，不设数量上限", prompt)
        self.assertIn("资讯小稿", prompt)
        self.assertIn("固定生产链", prompt)
        self.assertIn("同花顺财经", prompt)
        self.assertIn("新浪财经", prompt)
        self.assertIn("DeepSeek逐条语义审核", prompt)
        self.assertIn("只记覆盖警告，不得阻断DeepSeek", prompt)
        self.assertIn("Web Search定位一手资料、权威原创报道和交叉验证来源", prompt)
        self.assertIn("官方原文优先但不是硬门槛", prompt)
        self.assertIn("不得自动撤题", prompt)
        self.assertIn("不得扩展原始新闻池", prompt)
        self.assertIn("纯政策", prompt)
        self.assertIn("外国企业必须以中国区业务事实和影响为主线", prompt)
        self.assertIn("重写逐题contradictions", prompt)
        self.assertIn("重新入库、重建SQLite/Excel/Word/网页", prompt)
        self.assertIn("全国性知名企业、大众熟知品牌", prompt)
        self.assertIn("小众或公众认知很弱的企业一律不得进入报送题", prompt)
        self.assertIn("不得压缩到少数几条", prompt)
        self.assertIn("三天内没有新增量不得单独淘汰", prompt)
        self.assertNotIn("0至4条", prompt)

    def test_all_word_jobs_require_the_fixed_two_pass_quality_loop(self) -> None:
        cases = (
            ("manual", {}),
            ("redo_full", {"instruction": "重做"}),
            ("redo_editorial", {"instruction": "重做编辑判断"}),
            ("redo_partial", {"instruction": "重做", "topic_ids": ["topic-1"]}),
            ("adhoc", {"instruction": "直接写一版"}),
            ("writing_outline", {"instruction": "重点拆解现金流"}),
        )
        for job_type, extra in cases:
            response = self.client.post(
                "/api/preview",
                json={"job_type": job_type, "biz_date": "2026-07-31", **extra},
            )
            self.assertEqual(response.status_code, 200)
            prompt = response.json()["prompt"]
            self.assertIn("DeepSeek初改", prompt)
            self.assertIn("Codex范例复审", prompt)
            self.assertIn("DeepSeek终改", prompt)
            if job_type != "writing_outline":
                self.assertIn("一题一子agent", prompt)
                self.assertIn("Codex复审也必须由该题子agent完成", prompt)
                self.assertIn("主agent接管本题做一次最终重试", prompt)
                self.assertIn("全部合并后只统一生成一次最终Word", prompt)
        adhoc_prompt = self.client.post(
            "/api/preview",
            json={"job_type": "adhoc", "biz_date": "2026-07-31", "instruction": "直接写一版"},
        ).json()["prompt"]
        self.assertIn("--topic-id", adhoc_prompt)
        self.assertIn("adhoc/", adhoc_prompt)

    def test_editorial_redo_reuses_upstream_and_requires_real_outputs(self) -> None:
        response = self.client.post(
            "/api/preview",
            json={"job_type": "redo_editorial", "biz_date": "2026-07-31"},
        )
        self.assertEqual(response.status_code, 200)
        prompt = response.json()["prompt"]
        self.assertIn("编辑阶段重做，不是整体重做", prompt)
        self.assertIn("禁止重新采集固定十二源", prompt)
        self.assertIn("禁止重新调用DeepSeek逐条语义审核", prompt)
        self.assertIn("至少2条且不设上限", prompt)
        self.assertIn("全部高潜候选", prompt)
        self.assertIn("为何连C类快讯也不成立", prompt)
        self.assertIn("未查到历史重复", prompt)
        self.assertIn("A/B类对照宜家", prompt)
        self.assertIn("不得设置固定条数、字符数或字数阈值", prompt)
        self.assertIn("通用或跨题重复contradictions为0", prompt)
        self.assertIn("记录为继承的上游警告", prompt)
        self.assertIn("严禁把“准备执行”当作完成", prompt)

    def test_writing_outline_requires_word_and_preserves_two_deepseek_turns(self) -> None:
        response = self.client.post(
            "/api/preview",
            json={"job_type": "writing_outline", "biz_date": "2026-07-31",
                  "instruction": "重点拆解现金流"},
        )
        self.assertEqual(response.status_code, 200)
        prompt = response.json()["prompt"]
        self.assertIn("最终选题 Word", prompt)
        self.assertIn("修改后或未修改", prompt)
        self.assertIn("deepseek-first-pass.json", prompt)
        self.assertIn("Codex范例复审", prompt)
        self.assertIn("保留第一轮完整system/user/assistant前文", prompt)
        self.assertIn("第二版直接定稿", prompt)
        self.assertIn("2026-07-31-writing-outlines.docx", prompt)
        self.assertIn("张小泉、绝味鸭脖两篇固定范文全文", prompt)
        self.assertIn("实际放入发送给DeepSeek的system/user上下文", prompt)
        self.assertIn("禁止迁移任何事实、数字或结论", prompt)
        self.assertIn("张小泉剪刀剪鲜鱼时手柄断裂", prompt)
        self.assertIn("绝味鸭脖上市首亏，两年闭店超5000家", prompt)
        self.assertIn("<writing-outline-rules>", prompt)

        missing = self.client.post(
            "/api/preview",
            json={"job_type": "writing_outline", "biz_date": "2026-01-01"},
        )
        self.assertEqual(missing.status_code, 409)
        self.assertIn("先完成", missing.text)

    def test_modified_word_can_be_uploaded_for_outline_preview(self) -> None:
        source = Path(
            "/root/netease-finance-topic-ops/outputs/2026-07-31/delivery/"
            "2026-07-31-finance-topics.docx"
        )
        response = self.client.post(
            "/api/uploads/word?date=2026-07-31",
            content=source.read_bytes(),
            headers={
                "Content-Type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                "X-Filename": "%E4%BA%BA%E5%B7%A5%E4%BF%AE%E6%94%B9%E7%89%88.docx",
            },
        )
        self.assertEqual(response.status_code, 200)
        upload = response.json()
        self.assertEqual(upload["name"], "人工修改版.docx")
        self.assertRegex(upload["upload_id"], r"^[0-9a-f]{32}$")

        preview = self.client.post(
            "/api/preview",
            json={
                "job_type": "writing_outline",
                "biz_date": "2026-07-31",
                "upload_id": upload["upload_id"],
            },
        )
        self.assertEqual(preview.status_code, 200)
        prompt = preview.json()["prompt"]
        self.assertIn(upload["upload_id"] + ".docx", prompt)
        self.assertIn("人工修改版", prompt)
        self.assertIn("必须优先且完整读取", prompt)

        invalid = self.client.post(
            "/api/uploads/word?date=2026-07-31",
            content=b"not a docx",
            headers={"X-Filename": "bad.docx"},
        )
        self.assertEqual(invalid.status_code, 400)

    def test_sample_library_persists_and_routes_learning_by_type(self) -> None:
        page = self.client.get("/samples?sample_type=topic")
        self.assertEqual(page.status_code, 200)
        self.assertIn("通过样本库", page.text)
        self.assertIn("选题通过表", page.text)
        self.assertIn("提纲通过表", page.text)
        self.assertIn('id="topic-daily-table"', page.text)
        self.assertIn('id="outline-daily-table"', page.text)
        topic_sources = self.client.get(
            "/api/sample-sources?sample_type=topic&date=2026-07-30"
        ).json()["sources"]
        self.assertEqual(len(topic_sources), 4)
        self.assertEqual(topic_sources[0]["source_key"], "topic:2026-07-30:0")
        self.assertIn("H股首日破发", topic_sources[0]["title"])
        self.assertEqual(
            self.client.get("/api/sample-sources?sample_type=outline&date=2026-07-30").json()["sources"],
            [],
        )

        topic = self.client.post(
            "/api/samples",
            json={
                "sample_type": "topic",
                "approval_type": "direct",
                "source_key": topic_sources[0]["source_key"],
                "biz_date": "2026-07-30",
                "note": "测试样本：标题与主线直接通过",
            },
        )
        self.assertEqual(topic.status_code, 200)
        topic_sample = topic.json()

        source = Path(
            "/root/netease-finance-topic-ops/outputs/2026-07-31/delivery/"
            "2026-07-31-finance-topics.docx"
        )
        upload = self.client.post(
            "/api/uploads/word?date=2026-07-31",
            content=source.read_bytes(),
            headers={"X-Filename": "approved-outline.docx"},
        ).json()
        fake_outline = [{
            "source_key": "outline:test-job:0", "title": "测试完整提纲",
            "content_text": "【标题】\n测试完整提纲\n【导语】\n这是流程产出的完整提纲。",
            "source_filename": "2026-07-31-writing-outlines.docx",
            "source_path": str(source), "page_number": 1,
        }]
        with patch("app.main._sample_sources", return_value=fake_outline):
            outline = self.client.post(
                "/api/samples",
                json={
                    "sample_type": "outline", "approval_type": "direct",
                    "title": "测试修改后提纲", "source_key": "outline:test-job:0",
                    "biz_date": "2026-07-31",
                },
            )
        self.assertEqual(outline.status_code, 200)
        outline_sample = outline.json()

        try:
            samples = self.client.get("/api/samples").json()
            self.assertGreaterEqual(samples["counts"]["topic"], 1)
            self.assertGreaterEqual(samples["counts"]["outline"], 1)
            topic_detail = self.client.get(f"/api/samples/{topic_sample['sample_id']}").json()
            self.assertEqual(topic_detail["content_text"], topic_sources[0]["content_text"])
            self.assertNotIn("核心问题：", topic_detail["content_text"])

            daily_prompt = self.client.post(
                "/api/preview",
                json={"job_type": "manual", "biz_date": "2026-07-31"},
            ).json()["prompt"]
            self.assertIn("topic-samples.md", daily_prompt)
            self.assertNotIn("outline-samples.md", daily_prompt)

            outline_prompt = self.client.post(
                "/api/preview",
                json={"job_type": "writing_outline", "biz_date": "2026-07-31"},
            ).json()["prompt"]
            self.assertIn("outline-samples.md", outline_prompt)
            self.assertNotIn("topic-samples.md", outline_prompt)

            disabled = self.client.patch(
                f"/api/samples/{topic_sample['sample_id']}", json={"enabled": False}
            )
            self.assertEqual(disabled.status_code, 200)
            self.assertEqual(disabled.json()["enabled"], 0)
            detail = self.client.get(f"/api/samples/{outline_sample['sample_id']}")
            self.assertEqual(detail.json()["title"], "测试完整提纲")
            word = self.client.get(f"/api/samples/{outline_sample['sample_id']}/word")
            self.assertEqual(word.status_code, 200)
            self.assertGreater(len(word.content), 1000)
        finally:
            self.client.delete(f"/api/samples/{topic_sample['sample_id']}")
            self.client.delete(f"/api/samples/{outline_sample['sample_id']}")

    def test_modified_approval_requires_word_and_invalid_sample_types_fail(self) -> None:
        missing = self.client.post(
            "/api/samples",
            json={
                "sample_type": "topic", "approval_type": "modified",
                "source_key": "topic:2026-07-30:0",
                "biz_date": "2026-07-30",
            },
        )
        self.assertEqual(missing.status_code, 400)
        self.assertIn("必须上传", missing.text)
        self.assertEqual(self.client.get("/api/samples?sample_type=other").status_code, 400)

    def test_outline_cannot_use_topic_outline_or_save_without_workflow_word(self) -> None:
        sources = self.client.get(
            "/api/sample-sources?sample_type=outline&date=2026-07-30"
        )
        self.assertEqual(sources.status_code, 200)
        self.assertEqual(sources.json()["sources"], [])
        created = self.client.post(
            "/api/samples",
            json={
                "sample_type": "outline", "approval_type": "direct",
                "source_key": "topic:2026-07-30:2",
                "biz_date": "2026-07-30", "note": "提纲直接通过",
            },
        )
        self.assertEqual(created.status_code, 400)
        self.assertIn("书写提纲流程 Word", created.text)

    def test_invalid_cron_is_rejected_before_save(self) -> None:
        response = self.client.put("/api/config", json={"schedule": {"cron": "not a cron"}})
        self.assertEqual(response.status_code, 400)

    def test_company_rankings_use_deepseek_companies_and_deduplicate_result_ids(self) -> None:
        page = self.client.get("/rankings")
        self.assertEqual(page.status_code, 200)
        self.assertIn("热点公司排行", page.text)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for day in ("2026-07-30", "2026-07-31"):
                target = root / day
                target.mkdir()
                (target / "raw-materials.json").write_text(json.dumps({
                    "raw_materials": [{
                        "result_id": "same-news", "title": "公司最新动态",
                        "url": "https://example.com/news",
                        "published_at": f"{day}T10:00:00+08:00",
                        "source_channel": "界面新闻",
                    }]
                }, ensure_ascii=False), encoding="utf-8")
                (target / "deepseek-material-reviews.json").write_text(json.dumps({
                    "schema_version": 2, "reviews": [{
                        "result_id": "same-news", "decision": "include",
                        "industry": "零售", "companies": ["测试公司"],
                        "source_channel": "界面新闻",
                    }]
                }, ensure_ascii=False), encoding="utf-8")
            with patch("app.main.config.outputs_dir", side_effect=lambda day: str(root / day)):
                response = self.client.get(
                    "/api/company-rankings?period=week&date=2026-07-31"
                )
            self.assertEqual(response.status_code, 200)
            payload = response.json()
            self.assertEqual(payload["covered_days"], ["2026-07-30", "2026-07-31"])
            self.assertEqual(payload["unique_included_materials"], 1)
            self.assertEqual(payload["rankings"][0]["company"], "测试公司")
            self.assertEqual(payload["rankings"][0]["source_count"], 1)

            with patch("app.main.config.outputs_dir", side_effect=lambda day: str(root / day)):
                response = self.client.get(
                    "/api/company-rankings?period=day&date=2026-07-31"
                )
            self.assertEqual(response.status_code, 200)
            day_payload = response.json()
            self.assertEqual(day_payload["start"], "2026-07-31")
            self.assertEqual(day_payload["end"], "2026-07-31")
            self.assertEqual(day_payload["covered_days"], ["2026-07-31"])
            self.assertEqual(day_payload["rankings"][0]["source_count"], 1)

    def test_job_detail_page_is_addressable(self) -> None:
        jobs = self.client.get("/api/jobs?limit=1").json()["jobs"]
        self.assertTrue(jobs)
        response = self.client.get(f"/jobs/{jobs[0]['job_id']}")
        self.assertEqual(response.status_code, 200)
        self.assertIn("任务运行详情", response.text)
        self.assertEqual(self.client.get("/jobs/not-found").status_code, 404)
        with_log = next((item for item in self.client.get("/api/jobs?limit=100").json()["jobs"]
                         if item.get("log_path")), None)
        if with_log:
            log = self.client.get(f"/api/jobs/{with_log['job_id']}/log")
            self.assertEqual(log.status_code, 200)
            self.assertIn("text/plain", log.headers["content-type"])

    def test_basic_auth_can_protect_the_deployment(self) -> None:
        credentials = base64.b64encode(b"editor:secret").decode("ascii")
        with patch.dict(os.environ, {"TOPIC_OPS_USER": "editor", "TOPIC_OPS_PASSWORD": "secret"}):
            self.assertEqual(self.client.get("/").status_code, 401)
            response = self.client.get("/", headers={"Authorization": f"Basic {credentials}"})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["x-frame-options"], "DENY")


if __name__ == "__main__":
    unittest.main()
