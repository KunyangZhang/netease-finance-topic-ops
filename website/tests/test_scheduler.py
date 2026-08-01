from __future__ import annotations

import os
import tempfile
import unittest
from unittest.mock import Mock, patch

from app import db, scheduler


class DailySchedulerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.old_manager = scheduler._manager

    def tearDown(self) -> None:
        scheduler._manager = self.old_manager

    def test_early_full_run_is_detected_but_adhoc_is_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "website.db")
            with patch("app.db.config.website_db_path", return_value=path):
                db.init_website_db()
                db.insert_job({
                    "job_id": "adhoc", "job_type": "adhoc", "biz_date": "2026-07-31",
                    "status": "succeeded", "prompt_text": "", "retried": 0,
                    "created_at": "2026-07-31T04:00:00+08:00",
                    "started_at": "2026-07-31T04:01:00+08:00",
                })
                db.insert_job({
                    "job_id": "early", "job_type": "manual", "biz_date": "2026-07-31",
                    "status": "succeeded", "prompt_text": "", "retried": 0,
                    "created_at": "2026-07-31T05:30:00+08:00",
                    "started_at": "2026-07-31T05:31:00+08:00",
                })
                db.insert_job({
                    "job_id": "late", "job_type": "manual", "biz_date": "2026-07-31",
                    "status": "running", "prompt_text": "", "retried": 0,
                    "created_at": "2026-07-31T06:00:00+08:00",
                    "started_at": "2026-07-31T06:00:00+08:00",
                })
                found = db.full_daily_run_started_before("2026-07-31")
        self.assertEqual(found["job_id"], "early")

    @patch("app.scheduler.db.insert_job")
    @patch("app.scheduler.db.full_daily_run_started_before")
    @patch("app.scheduler.prompts.render", return_value=("daily", "prompt"))
    @patch("app.scheduler.config.today", return_value="2026-07-31")
    @patch("app.scheduler.config.now_iso", return_value="2026-07-31T06:00:00+08:00")
    @patch("app.scheduler.config.now")
    def test_scheduler_records_skip_without_submitting_codex(
            self, now, _now_iso, _today, _render, earlier, insert_job) -> None:
        now.return_value.strftime.return_value = "20260731"
        earlier.return_value = {
            "job_id": "early", "started_at": "2026-07-31T05:31:00+08:00"
        }
        scheduler._manager = Mock()

        scheduler._daily_fire()

        scheduler._manager.submit.assert_not_called()
        record = insert_job.call_args.args[0]
        self.assertEqual(record["status"], "skipped")
        self.assertIn("early", record["user_instruction"])

    @patch("app.scheduler.db.full_daily_run_started_before", return_value=None)
    @patch("app.scheduler.prompts.render", return_value=("daily", "prompt"))
    @patch("app.scheduler.config.today", return_value="2026-07-31")
    def test_scheduler_submits_when_no_early_run(self, _today, _render, _earlier) -> None:
        scheduler._manager = Mock()

        scheduler._daily_fire()

        scheduler._manager.submit.assert_called_once_with(
            "scheduled", "2026-07-31", "prompt", user_instruction="每日定时任务"
        )


if __name__ == "__main__":
    unittest.main()
