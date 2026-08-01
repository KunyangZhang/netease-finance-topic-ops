"""数据访问层。

台账库 topic-ledger.sqlite 一律只读打开（URI mode=ro），结构归选题仓库所有；
网站自身数据（job_runs）存 website.db。
"""
import json
import os
import shutil
import sqlite3
import tempfile
from collections import OrderedDict

from . import config

# 台账 9 张表（白名单，页面只读预览用）
LEDGER_TABLES = OrderedDict([
    ("topics", "选题"),
    ("topic_editorial", "编辑策划"),
    ("sources", "信源"),
    ("topic_sources", "选题-信源"),
    ("decisions", "状态流转"),
    ("search_logs", "搜索日志"),
    ("search_materials", "合格资料"),
    ("raw_search_materials", "原始资料"),
    ("material_reviews", "资料审核"),
    ("editorial_material_dispositions", "编辑去向"),
])

# 看板三分区状态映射
STATUS_GROUPS = {
    "submitted": ["submitted", "approved", "published"],
    "candidate": ["candidate", "needs_verification", "shortlisted"],
    "passed": ["rejected", "duplicate", "expired"],
}

JOB_SCHEMA = """
CREATE TABLE IF NOT EXISTS job_runs (
  job_id TEXT PRIMARY KEY,
  job_type TEXT NOT NULL,
  biz_date TEXT NOT NULL,
  status TEXT NOT NULL,
  prompt_text TEXT NOT NULL,
  user_instruction TEXT,
  topic_ids_json TEXT,
  command TEXT,
  exit_code INTEGER,
  log_path TEXT,
  artifacts_json TEXT,
  error_text TEXT,
  retried INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  started_at TEXT,
  finished_at TEXT
);
"""

SAMPLE_SCHEMA = """
CREATE TABLE IF NOT EXISTS approved_samples (
  sample_id TEXT PRIMARY KEY,
  sample_type TEXT NOT NULL CHECK(sample_type IN ('topic','outline')),
  approval_type TEXT NOT NULL CHECK(approval_type IN ('direct','modified','adhoc')),
  title TEXT NOT NULL,
  topic_id TEXT,
  biz_date TEXT,
  source_filename TEXT,
  source_path TEXT,
  content_text TEXT NOT NULL,
  note TEXT,
  enabled INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_approved_samples_type_enabled
  ON approved_samples(sample_type, enabled, updated_at);
"""


# ---------- 台账（只读） ----------

def ledger_exists(date_str: str = "") -> bool:
    return os.path.exists(config.ledger_db_path(date_str))


def ledger_ro(date_str: str = "") -> sqlite3.Connection:
    path = config.ledger_db_path(date_str)
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _rows(conn, sql, args=()):
    return [dict(r) for r in conn.execute(sql, args).fetchall()]


def topics_for_date(date_str: str) -> list:
    if not ledger_exists(date_str):
        return []
    sql = """
    SELECT t.*,
      e.article_type, e.article_class, e.article_class_label,
      e.writing_cycle, e.section_plan, e.story_route,
      (SELECT COUNT(*) FROM topic_sources ts JOIN sources s ON s.source_id = ts.source_id
        WHERE ts.topic_id = t.topic_id) AS source_count,
      (SELECT COUNT(*) FROM topic_sources ts JOIN sources s ON s.source_id = ts.source_id
        WHERE ts.topic_id = t.topic_id AND s.grade = 'S') AS s_count
    FROM topics t
    LEFT JOIN topic_editorial e ON e.topic_id = t.topic_id
    WHERE t.discovered_date = ?
    ORDER BY t.score_total DESC, t.created_at
    """
    with ledger_ro(date_str) as conn:
        return _rows(conn, sql, (date_str,))


def topic_detail(topic_id: str):
    topic_date = topic_id[:10] if len(topic_id) >= 10 else ""
    if not ledger_exists(topic_date):
        return None
    with ledger_ro(topic_date) as conn:
        topic = conn.execute("SELECT * FROM topics WHERE topic_id = ?", (topic_id,)).fetchone()
        if not topic:
            return None
        detail = dict(topic)
        ed = conn.execute("SELECT * FROM topic_editorial WHERE topic_id = ?", (topic_id,)).fetchone()
        detail["editorial"] = dict(ed) if ed else None
        detail["sources"] = _rows(conn, """
            SELECT s.* FROM sources s
            JOIN topic_sources ts ON ts.source_id = s.source_id
            WHERE ts.topic_id = ? ORDER BY s.grade, s.published_at DESC
        """, (topic_id,))
        detail["decisions"] = _rows(conn, """
            SELECT * FROM decisions WHERE topic_id = ? ORDER BY decided_at
        """, (topic_id,))
        return detail


def _like_pattern(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def search_ledger(query: str, limit: int | None = None) -> dict:
    """Search source material and topic outcomes without mutating the ledger."""
    if not ledger_exists():
        return {"materials": [], "sources": [], "topics": [], "ledger_missing": True}
    pattern = _like_pattern(query)
    match = "LIKE ? ESCAPE '\\'"
    with ledger_ro() as conn:
        has_dispositions = bool(conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='editorial_material_dispositions'"
        ).fetchone())
        disposition_columns = (
            "d.decision AS editorial_decision, d.reason AS editorial_reason, "
            "d.story_route AS editorial_story_route, d.topic_id AS candidate_topic_id, "
            "d.evaluated_by, d.evaluated_at, "
            "dt.suggested_title AS candidate_topic_title, "
            "dt.status AS candidate_topic_status, "
            "dt.rejection_reason AS candidate_rejection_reason"
            if has_dispositions else
            "NULL AS editorial_decision, NULL AS editorial_reason, "
            "NULL AS editorial_story_route, NULL AS candidate_topic_id, "
            "NULL AS evaluated_by, NULL AS evaluated_at, "
            "NULL AS candidate_topic_title, NULL AS candidate_topic_status, "
            "NULL AS candidate_rejection_reason"
        )
        disposition_join = (
            "LEFT JOIN editorial_material_dispositions d "
            "ON d.search_date = r.search_date AND d.result_id = r.result_id "
            "LEFT JOIN topics dt ON dt.topic_id = d.topic_id"
            if has_dispositions else ""
        )
        limit_sql = " LIMIT ?" if limit is not None else ""
        limit_args = (limit,) if limit is not None else ()
        materials = _rows(conn, f"""
            WITH matched AS (
              SELECT r.result_id, r.search_date, r.query, r.channel, r.source_channel,
                     r.title, r.summary_text, r.url, r.normalized_url,
                     r.published_at, r.accessed_at,
                     m.decision, m.industry, m.channel_category, m.grade,
                     m.reason AS review_reason, m.screened_by, m.screened_at,
                     {disposition_columns},
                     ROW_NUMBER() OVER (
                       PARTITION BY r.normalized_url ORDER BY r.search_date DESC, r.accessed_at DESC
                     ) AS row_rank
              FROM raw_search_materials r
              LEFT JOIN material_reviews m
                ON m.search_date = r.search_date AND m.result_id = r.result_id
              {disposition_join}
              WHERE r.title {match} OR r.summary_text {match} OR r.query {match}
                 OR r.source_channel {match} OR m.reason {match} OR m.industry {match}
            )
            SELECT * FROM matched WHERE row_rank = 1
            ORDER BY CASE decision WHEN 'include' THEN 0 WHEN 'exclude' THEN 1 ELSE 2 END,
                     published_at DESC, result_id
            {limit_sql}
        """, (pattern, pattern, pattern, pattern, pattern, pattern, *limit_args))
        sources = _rows(conn, f"""
            SELECT DISTINCT s.source_id, s.name, s.source_type, s.grade, s.title,
                   s.url, s.published_at, s.accessed_at, s.supports, s.quote_text,
                   s.source_use, s.relevance_note, t.topic_id, t.company,
                   t.suggested_title AS topic_title, t.status AS topic_status
            FROM sources s
            JOIN topic_sources ts ON ts.source_id = s.source_id
            JOIN topics t ON t.topic_id = ts.topic_id
            WHERE s.title {match} OR s.name {match} OR s.supports {match}
              OR s.quote_text {match} OR s.relevance_note {match}
              OR t.company {match} OR t.suggested_title {match}
            ORDER BY s.grade, s.published_at DESC, s.source_id
            {limit_sql}
        """, (pattern, pattern, pattern, pattern, pattern, pattern, pattern, *limit_args))
        topics = _rows(conn, f"""
            SELECT t.topic_id, t.discovered_date, t.company, t.industry, t.event_type,
                   t.latest_event, t.suggested_title, t.status, t.grade,
                   t.rejection_reason, t.editor_feedback, t.dedupe_conclusion,
                   t.override_reason, t.score_total, e.article_class_label,
                   (SELECT d.reason FROM decisions d WHERE d.topic_id = t.topic_id
                    ORDER BY d.decision_id DESC LIMIT 1) AS latest_decision_reason,
                   (SELECT d.new_status FROM decisions d
                    WHERE d.topic_id = t.topic_id AND d.new_status <> 'expired'
                    ORDER BY d.decision_id DESC LIMIT 1) AS previous_outcome_status,
                   (SELECT d.reason FROM decisions d
                    WHERE d.topic_id = t.topic_id AND d.new_status <> 'expired'
                    ORDER BY d.decision_id DESC LIMIT 1) AS previous_outcome_reason,
                   (SELECT d.reason FROM decisions d
                     WHERE d.topic_id = t.topic_id
                       AND d.new_status IN ('submitted','approved','published')
                     ORDER BY d.decision_id DESC LIMIT 1) AS final_entry_reason
            FROM topics t
            LEFT JOIN topic_editorial e ON e.topic_id = t.topic_id
            WHERE t.company {match} OR t.suggested_title {match} OR t.latest_event {match}
              OR t.semantic_summary {match} OR t.keywords_json {match}
              OR t.rejection_reason {match} OR t.editor_feedback {match}
              OR t.dedupe_conclusion {match}
            ORDER BY CASE WHEN t.status IN ('submitted','approved','published') THEN 1 ELSE 0 END,
                     t.discovered_date DESC, t.score_total DESC, t.topic_id
            {limit_sql}
        """, (pattern, pattern, pattern, pattern, pattern, pattern, pattern, pattern, *limit_args))

    final_statuses = {"submitted", "approved", "published"}
    pending_statuses = {"candidate", "needs_verification", "shortlisted"}
    for topic in topics:
        if topic["status"] in final_statuses:
            entry_reason = topic.get("final_entry_reason")
            topic["outcome_reason"] = (
                f"已进入当天报送题；入选依据：{entry_reason}"
                if entry_reason else "已进入当天报送题；台账未记录具体入选理由"
            )
        elif topic["status"] == "expired" and topic.get("latest_decision_reason") == "整体重做":
            previous_status = topic.get("previous_outcome_status")
            previous_reason = topic.get("previous_outcome_reason")
            if previous_status in final_statuses:
                topic["outcome_reason"] = "整体重做任务已将原报送题置为过期；此前状态为已报送"
            elif previous_reason:
                topic["outcome_reason"] = f"整体重做任务已将原记录置为过期；此前未入选原因：{previous_reason}"
            else:
                topic["outcome_reason"] = "整体重做任务已将原记录置为过期"
        else:
            reason = (
                topic.get("rejection_reason")
                or topic.get("editor_feedback")
                or topic.get("latest_decision_reason")
                or topic.get("dedupe_conclusion")
            )
            if not reason and topic["status"] in pending_statuses:
                reason = "仍在候选或待核状态，尚未进入报送"
            topic["outcome_reason"] = reason or "台账未记录具体原因"
    for material in materials:
        review_decision = material.get("decision")
        material["deepseek_outcome"] = (
            "纳入语义合格池" if review_decision == "include"
            else "语义排除" if review_decision == "exclude"
            else "未完成审核"
        )
        material["deepseek_reason"] = material.get("review_reason") or "未记录DeepSeek判断理由"
        if material.get("decision") == "exclude":
            material["pipeline_outcome"] = "未进入agent编辑阶段"
            material["pipeline_reason"] = "DeepSeek已在语义审核阶段排除"
        elif material.get("editorial_decision") == "promote":
            status = material.get("candidate_topic_status")
            if status in final_statuses:
                material["pipeline_outcome"] = "agent提升为候选并进入报送"
            elif status:
                material["pipeline_outcome"] = f"agent提升为候选，当前状态：{status}"
            else:
                material["pipeline_outcome"] = "agent提升为高潜候选"
            reasons = [material.get("editorial_reason")]
            if status not in final_statuses and material.get("candidate_rejection_reason"):
                reasons.append(f"最终未报送：{material['candidate_rejection_reason']}")
            material["pipeline_reason"] = "；".join(filter(None, reasons)) or "未记录提升理由"
        elif material.get("editorial_decision") == "drop":
            material["pipeline_outcome"] = "agent编辑淘汰"
            material["pipeline_reason"] = material.get("editorial_reason") or "未记录编辑淘汰理由"
        elif material.get("decision") == "include":
            material["pipeline_outcome"] = "DeepSeek已纳入，编辑去向未记录"
            material["pipeline_reason"] = "该批次未保存agent逐条价值判断，无法确认未进入候选的具体理由"
        else:
            material["pipeline_outcome"] = "尚未完成语义审核"
            material["pipeline_reason"] = "没有找到完整审核记录"
    return {
        "materials": materials,
        "sources": sources,
        "topics": topics,
        "ledger_missing": False,
    }


def summary(date_str: str) -> dict:
    result = {
        "date": date_str,
        "ledger_missing": not ledger_exists(date_str),
        "raw_materials": 0,
        "qualified_materials": 0,
        "searches": 0,
        "submitted": 0,
        "candidate": 0,
        "passed": 0,
        "needs_verification": 0,
    }
    if result["ledger_missing"]:
        return result
    with ledger_ro(date_str) as conn:
        result["raw_materials"] = conn.execute(
            "SELECT COUNT(*) FROM raw_search_materials WHERE search_date = ?", (date_str,)).fetchone()[0]
        result["qualified_materials"] = conn.execute(
            "SELECT COUNT(*) FROM material_reviews WHERE search_date = ? AND decision = 'include'",
            (date_str,)).fetchone()[0]
        result["searches"] = conn.execute(
            "SELECT COUNT(*) FROM search_logs WHERE search_date = ?", (date_str,)).fetchone()[0]
        rows = conn.execute(
            "SELECT status, COUNT(*) AS n FROM topics WHERE discovered_date = ? GROUP BY status",
            (date_str,)).fetchall()
    for row in rows:
        status, n = row["status"], row["n"]
        for group, members in STATUS_GROUPS.items():
            if status in members:
                result[group] += n
        if status == "needs_verification":
            result["needs_verification"] += n
    return result


def issue_number() -> int:
    if not ledger_exists():
        return 1
    with ledger_ro() as conn:
        n = conn.execute("SELECT COUNT(DISTINCT discovered_date) FROM topics").fetchone()[0]
    return max(1, n)


def table_columns(name: str) -> list:
    if name not in LEDGER_TABLES or not ledger_exists():
        return []
    with ledger_ro() as conn:
        return [r["name"] for r in conn.execute(f'PRAGMA table_info("{name}")').fetchall()]


def table_rows(name: str, page: int = 1, per: int = 50,
               filter_col: str = "", filter_val: str = "",
               sort: str = "", direction: str = "asc") -> dict:
    """白名单表的分页只读查询；列名经 PRAGMA 校验，杜绝注入。"""
    if name not in LEDGER_TABLES:
        return {"error": "unknown table", "columns": [], "rows": [], "total": 0}
    columns = table_columns(name)
    if not columns:
        return {"columns": [], "rows": [], "total": 0, "missing": True}
    where, args = "", []
    if filter_col and filter_col in columns and filter_val != "":
        where = f'WHERE "{filter_col}" = ?'
        args.append(filter_val)
    order = ""
    if sort and sort in columns:
        order = f'ORDER BY "{sort}" {"DESC" if direction.lower() == "desc" else "ASC"}'
    page = max(1, int(page))
    per = min(200, max(10, int(per)))
    with ledger_ro() as conn:
        total = conn.execute(f'SELECT COUNT(*) FROM "{name}" {where}', args).fetchone()[0]
        rows = _rows(conn, f'SELECT * FROM "{name}" {where} {order} LIMIT ? OFFSET ?',
                     args + [per, (page - 1) * per])
    return {"columns": columns, "rows": rows, "total": total, "page": page, "per": per}


def copy_ledger_to_temp(date_str: str = "") -> str:
    """复制台账到临时文件再下载，避免直接读正在写入的库。"""
    fd, tmp = tempfile.mkstemp(suffix=".sqlite")
    os.close(fd)
    shutil.copy(config.ledger_db_path(date_str), tmp)
    return tmp


# ---------- 网站任务表 ----------

def website() -> sqlite3.Connection:
    conn = sqlite3.connect(config.website_db_path(), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_website_db():
    with website() as conn:
        conn.execute(JOB_SCHEMA)
        conn.executescript(SAMPLE_SCHEMA)


def insert_sample(sample: dict) -> dict:
    fields = [
        "sample_id", "sample_type", "approval_type", "title", "topic_id",
        "biz_date", "source_filename", "source_path", "content_text", "note",
        "enabled", "created_at", "updated_at",
    ]
    with website() as conn:
        conn.execute(
            f"INSERT INTO approved_samples ({', '.join(fields)}) "
            f"VALUES ({', '.join('?' * len(fields))})",
            [sample.get(field) for field in fields],
        )
    return get_sample(sample["sample_id"])


def get_sample(sample_id: str):
    with website() as conn:
        row = conn.execute(
            "SELECT * FROM approved_samples WHERE sample_id = ?", (sample_id,)
        ).fetchone()
    return dict(row) if row else None


def list_samples(sample_type: str = "", enabled_only: bool = False) -> list:
    where, args = [], []
    if sample_type:
        where.append("sample_type = ?")
        args.append(sample_type)
    if enabled_only:
        where.append("enabled = 1")
    sql = "SELECT * FROM approved_samples"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY updated_at DESC, sample_id DESC"
    with website() as conn:
        return _rows(conn, sql, args)


def update_sample(sample_id: str, **fields):
    allowed = {"enabled", "note", "title", "updated_at"}
    values = {key: value for key, value in fields.items() if key in allowed}
    if not values:
        return get_sample(sample_id)
    sets = ", ".join(f"{key} = ?" for key in values)
    with website() as conn:
        conn.execute(
            f"UPDATE approved_samples SET {sets} WHERE sample_id = ?",
            [*values.values(), sample_id],
        )
    return get_sample(sample_id)


def delete_sample(sample_id: str):
    sample = get_sample(sample_id)
    if not sample:
        return None
    with website() as conn:
        conn.execute("DELETE FROM approved_samples WHERE sample_id = ?", (sample_id,))
    return sample


def recover_interrupted_jobs():
    """进程退出会丢失内存队列；启动时明确终结遗留任务，避免永久占位。"""
    stamp = config.now_iso()
    with website() as conn:
        conn.execute(
            """UPDATE job_runs SET status='failed', finished_at=?,
               error_text=CASE WHEN status='running'
                 THEN '服务重启，原运行进程状态不可恢复'
                 ELSE '服务重启，原排队任务未自动重放' END
               WHERE status IN ('queued','running')""",
            (stamp,),
        )


def insert_job(job: dict):
    fields = ["job_id", "job_type", "biz_date", "status", "prompt_text", "user_instruction",
              "topic_ids_json", "command", "exit_code", "log_path", "artifacts_json",
              "error_text", "retried", "created_at", "started_at", "finished_at"]
    values = [job.get(f) for f in fields]
    with website() as conn:
        conn.execute(
            f"INSERT INTO job_runs ({', '.join(fields)}) VALUES ({', '.join('?' * len(fields))})",
            values)


def update_job(job_id: str, **fields):
    if not fields:
        return
    sets = ", ".join(f"{k} = ?" for k in fields)
    with website() as conn:
        conn.execute(f"UPDATE job_runs SET {sets} WHERE job_id = ?",
                     list(fields.values()) + [job_id])


def get_job(job_id: str):
    with website() as conn:
        row = conn.execute("SELECT * FROM job_runs WHERE job_id = ?", (job_id,)).fetchone()
    return dict(row) if row else None


def list_jobs(status: str = None, limit: int = 50) -> list:
    sql = "SELECT * FROM job_runs"
    args = []
    if status:
        sql += " WHERE status = ?"
        args.append(status)
    sql += " ORDER BY created_at DESC LIMIT ?"
    args.append(int(limit))
    with website() as conn:
        return _rows(conn, sql, args)


def completed_outline_jobs(biz_date: str) -> list:
    with website() as conn:
        return _rows(conn, """
            SELECT job_id, biz_date, artifacts_json, finished_at
            FROM job_runs
            WHERE job_type = 'writing_outline' AND biz_date = ? AND status = 'succeeded'
            ORDER BY finished_at DESC, created_at DESC
        """, (biz_date,))


def search_jobs(query: str, limit: int | None = None) -> list:
    pattern = _like_pattern(query)
    limit_sql = " LIMIT ?" if limit is not None else ""
    args = [pattern]
    if limit is not None:
        args.append(limit)
    with website() as conn:
        return _rows(conn, f"""
            SELECT job_id, job_type, biz_date, status, user_instruction,
                   error_text, created_at, started_at, finished_at
            FROM job_runs
            WHERE user_instruction LIKE ? ESCAPE '\\'
            ORDER BY created_at DESC{limit_sql}
        """, args)


def queued_count() -> int:
    with website() as conn:
        return conn.execute("SELECT COUNT(*) FROM job_runs WHERE status = 'queued'").fetchone()[0]


def running_job():
    with website() as conn:
        row = conn.execute(
            "SELECT * FROM job_runs WHERE status = 'running' ORDER BY started_at DESC LIMIT 1"
        ).fetchone()
    return dict(row) if row else None


def full_daily_run_started_before(biz_date: str, cutoff: str = "06:00:00"):
    """Return the latest full-day run actually started before the daily cutoff."""
    day_start = f"{biz_date}T00:00:00"
    cutoff_at = f"{biz_date}T{cutoff}"
    with website() as conn:
        row = conn.execute(
            """SELECT * FROM job_runs
               WHERE biz_date = ?
                 AND job_type IN ('manual', 'scheduled', 'redo_full')
                 AND started_at IS NOT NULL
                 AND started_at >= ? AND started_at < ?
               ORDER BY started_at DESC LIMIT 1""",
            (biz_date, day_start, cutoff_at),
        ).fetchone()
    return dict(row) if row else None


def last_scheduled():
    with website() as conn:
        row = conn.execute(
            "SELECT * FROM job_runs WHERE job_type = 'scheduled' ORDER BY created_at DESC LIMIT 1"
        ).fetchone()
    return dict(row) if row else None


def read_log_tail(log_path: str, max_lines: int = 200) -> str:
    if not log_path or not os.path.exists(log_path):
        return ""
    with open(log_path, "r", encoding="utf-8", errors="replace") as f:
        lines = f.readlines()
    return "".join(lines[-max_lines:])
