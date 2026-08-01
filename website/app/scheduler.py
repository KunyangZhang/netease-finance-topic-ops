"""每日定时调度：APScheduler 后台调度器，jobstore 持久化到 website-data/apscheduler.sqlite。"""
import logging
import os
import uuid

from apscheduler.jobstores.sqlalchemy import SQLAlchemyJobStore
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from . import config, db, prompts

DAILY_JOB_ID = "daily_topic_run"
EARLY_RUN_CUTOFF = "06:00:00"
_scheduler = None
_manager = None  # 模块级引用，避免把带线程锁的 JobManager 序列化进 jobstore
logger = logging.getLogger(__name__)


def _daily_fire():
    date = config.today()
    samples = os.path.join(config.website_dir(), "sample-library", "topic-samples.md")
    _, text = prompts.render("scheduled", biz_date=date,
                             topic_samples=samples if os.path.isfile(samples) else "")
    earlier = db.full_daily_run_started_before(date, EARLY_RUN_CUTOFF)
    if earlier:
        stamp = config.now_iso()
        reason = (
            f"当天06:00前已有完整选题任务 {earlier['job_id']} 于 "
            f"{earlier['started_at']} 启动，本次定时任务自动跳过"
        )
        db.insert_job({
            "job_id": config.now().strftime("%Y%m%d") + "-skip-" + uuid.uuid4().hex[:8],
            "job_type": "scheduled",
            "biz_date": date,
            "status": "skipped",
            "prompt_text": text,
            "user_instruction": reason,
            "topic_ids_json": "[]",
            "retried": 0,
            "created_at": stamp,
            "finished_at": stamp,
        })
        logger.info(reason)
        return
    _manager.submit("scheduled", date, text, user_instruction="每日定时任务")


def start(manager) -> BackgroundScheduler:
    global _scheduler, _manager
    _manager = manager
    cfg = config.get()
    jobs_db = os.path.join(config.website_dir(), "apscheduler.sqlite")
    scheduler = BackgroundScheduler(
        jobstores={"default": SQLAlchemyJobStore(url="sqlite:///" + jobs_db)},
        timezone=config.tz(),
    )
    scheduler.add_job(
        _daily_fire,
        CronTrigger.from_crontab(cfg["schedule"]["cron"], timezone=config.tz()),
        id=DAILY_JOB_ID,
        name="每日选题",
        replace_existing=True,
    )
    scheduler.start()
    _scheduler = scheduler
    return scheduler


def reschedule(cron_expr: str) -> bool:
    if not _scheduler:
        return False
    _scheduler.reschedule_job(
        DAILY_JOB_ID,
        trigger=CronTrigger.from_crontab(cron_expr, timezone=config.tz()),
    )
    return True


def validate_cron(cron_expr: str, timezone=None) -> None:
    CronTrigger.from_crontab(cron_expr, timezone=timezone or config.tz())


def next_run() -> str:
    if not _scheduler:
        return ""
    job = _scheduler.get_job(DAILY_JOB_ID)
    if job and job.next_run_time:
        return job.next_run_time.isoformat(timespec="seconds")
    return ""


def stop() -> None:
    global _scheduler, _manager
    if _scheduler and _scheduler.running:
        _scheduler.shutdown(wait=False)
    _scheduler = None
    _manager = None
