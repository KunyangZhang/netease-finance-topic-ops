"""FastAPI 主应用：页面路由 + API。

API 一览：
  GET  /api/topics?date=&group=            当日题目（group: submitted/candidate/passed/all）
  GET  /api/topics/{topic_id}              题目详情（编辑策划+信源+状态流转）
  GET  /api/summary?date=                  当天指标条
  GET  /api/artifacts?date=&type=&check=   产物下载（word/xlsx/sqlite，check=1 仅探测）
  GET  /api/db/tables                      台账表白名单（含列名）
  GET  /api/db/{table}                     台账只读分页查询
  POST /api/preview                        意图确认卡片：渲染提示词预览
  POST /api/jobs                           提交任务
  GET  /api/jobs                           任务列表
  GET  /api/jobs/{job_id}                  任务详情 + 日志尾部
  POST /api/jobs/{job_id}/cancel           取消任务
  GET  /api/runner/status                  运行锁/队列/下次定时
  GET/PUT /api/config                      配置读写（改 cron 即重排）
"""
import json
import os
import re
import secrets
import shutil
import uuid
import zipfile
from urllib.parse import unquote
from xml.etree import ElementTree as ET
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import FastAPI, HTTPException, Request
from starlette.background import BackgroundTask
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from . import config, db, prompts, scheduler as sched
from .codex_runner import JobManager

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

@asynccontextmanager
async def lifespan(_app: FastAPI):
    db.init_website_db()
    db.recover_interrupted_jobs()
    sched.start(manager)
    try:
        yield
    finally:
        sched.stop()


app = FastAPI(title="选题编辑台", docs_url=None, redoc_url=None, lifespan=lifespan)
app.mount("/static", StaticFiles(directory=os.path.join(BASE_DIR, "static")), name="static")
templates = Jinja2Templates(directory=os.path.join(BASE_DIR, "templates"))

manager = JobManager()

WEEK_CN = "一二三四五六日"


@app.middleware("http")
async def basic_auth(request: Request, call_next):
    username = os.environ.get("TOPIC_OPS_USER", "")
    password = os.environ.get("TOPIC_OPS_PASSWORD", "")
    if username and password:
        auth = request.headers.get("authorization", "")
        valid = False
        if auth.lower().startswith("basic "):
            import base64
            try:
                decoded = base64.b64decode(auth.split(" ", 1)[1]).decode("utf-8")
                supplied_user, supplied_password = decoded.split(":", 1)
                valid = secrets.compare_digest(supplied_user, username) and secrets.compare_digest(supplied_password, password)
            except (ValueError, UnicodeDecodeError):
                valid = False
        if not valid:
            return Response(status_code=401, headers={"WWW-Authenticate": 'Basic realm="Topic Ops"'})
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "same-origin"
    return response


def _date_cn(date_str: str) -> str:
    try:
        d = datetime.strptime(date_str, "%Y-%m-%d")
    except ValueError:
        raise HTTPException(400, f"日期格式错误: {date_str}")
    return f"{d.month}月{d.day}日 · 星期{WEEK_CN[d.weekday()]}"


def _valid_date(date_str: str) -> str:
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_str or ""):
        raise HTTPException(400, f"日期格式错误: {date_str}")
    try:
        datetime.strptime(date_str, "%Y-%m-%d")
    except ValueError:
        raise HTTPException(400, f"日期格式错误: {date_str}")
    return date_str


def _page(request: Request, template: str, active: str, **ctx):
    base = {"request": request, "active": active, "today": config.today()}
    base.update(ctx)
    return templates.TemplateResponse(request, template, base)


MAX_WORD_UPLOAD = 20 * 1024 * 1024


def _upload_dir(date: str) -> Path:
    path = Path(config.website_dir()) / "uploads" / date
    path.mkdir(parents=True, exist_ok=True)
    return path


def _uploaded_word(date: str, upload_id: str) -> Path | None:
    if not re.fullmatch(r"[0-9a-f]{32}", upload_id or ""):
        return None
    path = (_upload_dir(date) / f"{upload_id}.docx").resolve()
    root = _upload_dir(date).resolve()
    return path if path.is_file() and path.is_relative_to(root) else None


def _validate_docx(path: Path) -> None:
    try:
        with zipfile.ZipFile(path) as archive:
            names = set(archive.namelist())
    except (zipfile.BadZipFile, OSError) as exc:
        raise HTTPException(400, "文件不是有效的 Word .docx 文档") from exc
    if "[Content_Types].xml" not in names or "word/document.xml" not in names:
        raise HTTPException(400, "文件缺少 Word 正文结构，请上传有效的 .docx 文档")


def _docx_text(path: Path) -> str:
    _validate_docx(path)
    with zipfile.ZipFile(path) as archive:
        root = ET.fromstring(archive.read("word/document.xml"))
    namespace = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    paragraphs = []
    for paragraph in root.iter(namespace + "p"):
        text = "".join(node.text or "" for node in paragraph.iter(namespace + "t"))
        if text.strip():
            paragraphs.append(text.strip())
    result = "\n".join(paragraphs).strip()
    if not result:
        raise HTTPException(400, "Word 文档没有可读取的正文")
    return result


def _sample_root() -> Path:
    root = Path(config.website_dir()) / "sample-library"
    (root / "files").mkdir(parents=True, exist_ok=True)
    return root


def _sample_learning_file(sample_type: str) -> Path:
    name = "topic-samples.md" if sample_type == "topic" else "outline-samples.md"
    return _sample_root() / name


def _rebuild_sample_learning_files() -> None:
    labels = {"direct": "直接通过", "modified": "修改后通过", "adhoc": "临时选题通过"}
    for sample_type, heading in (("topic", "选题通过样本"), ("outline", "提纲通过样本")):
        blocks = [f"# {heading}", "", "只学习判断方式、结构、取舍和表达，不把样本事实用于新题。"]
        for sample in db.list_samples(sample_type, enabled_only=True):
            blocks.extend([
                "", f"## {sample['title']}",
                f"- 通过方式：{labels.get(sample['approval_type'], sample['approval_type'])}",
                f"- 日期：{sample.get('biz_date') or '未填写'}",
                f"- 关联题目：{sample.get('topic_id') or '无'}",
            ])
            if sample.get("note"):
                blocks.append(f"- 编辑说明：{sample['note']}")
            blocks.extend(["", sample["content_text"].strip()])
        path = _sample_learning_file(sample_type)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text("\n".join(blocks).strip() + "\n", encoding="utf-8")
        os.replace(tmp, path)


def _docx_pages(path: Path) -> list[list[dict]]:
    """Read explicit Word pages. The production generators separate items with page breaks."""
    _validate_docx(path)
    with zipfile.ZipFile(path) as archive:
        root = ET.fromstring(archive.read("word/document.xml"))
    namespace = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    pages, current = [], []
    for paragraph in root.iter(namespace + "p"):
        text = "".join(node.text or "" for node in paragraph.iter(namespace + "t")).strip()
        if text:
            sizes = []
            for size in paragraph.iter(namespace + "sz"):
                try:
                    sizes.append(int(size.get(namespace + "val") or 0) / 2)
                except ValueError:
                    continue
            spacing = next(paragraph.iter(namespace + "spacing"), None)
            try:
                space_before = int(spacing.get(namespace + "before") or 0) / 20 if spacing is not None else 0
            except ValueError:
                space_before = 0
            current.append({"text": text, "max_font_pt": max(sizes, default=0),
                            "space_before_pt": space_before})
        if any((node.get(namespace + "type") or "page") == "page"
               for node in paragraph.iter(namespace + "br")):
            if current:
                pages.append(current)
            current = []
    if current:
        pages.append(current)
    return pages


def _word_items(path: Path, source_prefix: str, sample_type: str) -> list[dict]:
    items = []
    for page_index, paragraphs in enumerate(_docx_pages(path)):
        if sample_type == "topic":
            start = next((i for i, item in enumerate(paragraphs)
                          if item["max_font_pt"] >= 14), -1)
            if start < 0:
                continue
            end = next((i for i in range(start + 1, len(paragraphs))
                        if paragraphs[i]["space_before_pt"] >= 12), len(paragraphs))
            content = [item["text"] for item in paragraphs[start:end]]
        else:
            # A writing-outline Word is already a dedicated workflow artifact; preserve each page verbatim.
            content = [item["text"] for item in paragraphs]
            if not content:
                continue
        title = content[0]
        items.append({
            "source_key": f"{source_prefix}:{page_index}",
            "title": title,
            "content_text": "\n".join(content),
            "content_preview": "\n".join(content[1:])[:360],
            "source_filename": path.name,
            "source_path": str(path.resolve()),
            "page_number": page_index + 1,
        })
    return items


def _sample_sources(sample_type: str, biz_date: str) -> list[dict]:
    if sample_type == "topic":
        path_text = _pick_artifact(biz_date, "word")
        if not path_text:
            return []
        return _word_items(Path(path_text), f"topic:{biz_date}", "topic")
    items = []
    for job in db.completed_outline_jobs(biz_date):
        try:
            artifacts = json.loads(job.get("artifacts_json") or "{}")
        except json.JSONDecodeError:
            continue
        path_text = artifacts.get("word")
        if not path_text:
            continue
        path = Path(path_text).resolve()
        expected = (Path(config.outputs_dir(biz_date)) / "outlines" / job["job_id"]).resolve()
        if path.is_file() and path.is_relative_to(expected):
            rows = _word_items(path, f"outline:{job['job_id']}", "outline")
            for row in rows:
                row["job_id"] = job["job_id"]
            items.extend(rows)
    return items


# ---------- 页面 ----------

@app.get("/", response_class=HTMLResponse)
def page_index(request: Request, date: str = ""):
    d = _valid_date(date or config.today())
    return _page(request, "index.html", "index", date=d,
                 date_cn=_date_cn(d), issue=db.issue_number())


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return FileResponse(os.path.join(BASE_DIR, "static", "favicon.svg"), media_type="image/svg+xml")


@app.get("/jobs", response_class=HTMLResponse)
def page_jobs(request: Request):
    return _page(request, "jobs.html", "jobs")


@app.get("/jobs/{job_id}", response_class=HTMLResponse)
def page_job_detail(request: Request, job_id: str):
    if not db.get_job(job_id):
        raise HTTPException(404, "任务不存在")
    return _page(request, "job_detail.html", "jobs", job_id=job_id)


@app.get("/ledger", response_class=HTMLResponse)
def page_ledger(request: Request, q: str = ""):
    return _page(request, "ledger.html", "ledger", query=q[:100])


@app.get("/settings", response_class=HTMLResponse)
def page_settings(request: Request):
    return _page(request, "settings.html", "settings")


@app.get("/samples", response_class=HTMLResponse)
def page_samples(request: Request, topic_id: str = "", sample_type: str = "topic"):
    if sample_type not in {"topic", "outline"}:
        sample_type = "topic"
    return _page(request, "samples.html", "samples", topic_id=topic_id[:200],
                 sample_type=sample_type)


@app.get("/rankings", response_class=HTMLResponse)
def page_rankings(request: Request):
    return _page(request, "rankings.html", "rankings")


def _ranking_window(anchor: str, period: str) -> tuple[datetime, datetime]:
    current = datetime.strptime(_valid_date(anchor), "%Y-%m-%d")
    if period == "day":
        return current, current
    if period == "week":
        start = current - timedelta(days=current.weekday())
        return start, start + timedelta(days=6)
    if period == "month":
        start = current.replace(day=1)
        next_month = (start.replace(day=28) + timedelta(days=4)).replace(day=1)
        return start, next_month - timedelta(days=1)
    raise HTTPException(400, "period 仅支持 day/week/month")


@app.get("/api/company-rankings")
def api_company_rankings(period: str = "week", date: str = ""):
    anchor = _valid_date(date or config.today())
    start, end = _ranking_window(anchor, period)
    materials: dict[str, dict] = {}
    covered_days, legacy_days = [], []
    cursor = start
    while cursor <= end:
        day = cursor.strftime("%Y-%m-%d")
        root = Path(config.outputs_dir(day))
        review_path = root / "deepseek-material-reviews.json"
        raw_path = root / "raw-materials.json"
        if review_path.is_file() and raw_path.is_file():
            reviews_payload = json.loads(review_path.read_text(encoding="utf-8"))
            if reviews_payload.get("schema_version") not in (2, 3):
                legacy_days.append(day)
                cursor += timedelta(days=1)
                continue
            raw_payload = json.loads(raw_path.read_text(encoding="utf-8"))
            raw_by_id = {
                str(item.get("result_id") or ""): item
                for item in raw_payload.get("raw_materials", [])
            }
            covered_days.append(day)
            for review in reviews_payload.get("reviews", []):
                if review.get("decision") != "include":
                    continue
                result_id = str(review.get("result_id") or "")
                raw = raw_by_id.get(result_id)
                if not raw:
                    continue
                item = materials.setdefault(result_id, {
                    "result_id": result_id,
                    "title": raw.get("title") or "未命名资料",
                    "url": raw.get("url") or "",
                    "published_at": raw.get("published_at") or "",
                    "source_channel": review.get("source_channel") or raw.get("source_channel") or "",
                    "industry": review.get("industry") or "",
                    "companies": set(),
                })
                item["companies"].update(
                    str(company).strip() for company in review.get("companies", [])
                    if str(company).strip()
                )
        cursor += timedelta(days=1)

    companies: dict[str, dict] = {}
    for item in materials.values():
        for company in item["companies"]:
            row = companies.setdefault(company, {
                "company": company, "source_count": 0, "industries": set(),
                "channels": set(), "news": [],
            })
            row["source_count"] += 1
            if item["industry"]:
                row["industries"].add(item["industry"])
            if item["source_channel"]:
                row["channels"].add(item["source_channel"])
            row["news"].append({
                key: item[key] for key in (
                    "result_id", "title", "url", "published_at", "source_channel", "industry"
                )
            })
    rankings = []
    for row in companies.values():
        row["industries"] = sorted(row["industries"])
        row["channels"] = sorted(row["channels"])
        row["news"] = sorted(
            row["news"], key=lambda item: item["published_at"], reverse=True
        )
        rankings.append(row)
    rankings.sort(key=lambda row: (-row["source_count"], row["company"]))
    return {
        "period": period, "anchor": anchor,
        "start": start.strftime("%Y-%m-%d"), "end": end.strftime("%Y-%m-%d"),
        "covered_days": covered_days, "legacy_days": legacy_days,
        "unique_included_materials": len(materials),
        "identified_materials": sum(bool(item["companies"]) for item in materials.values()),
        "rankings": rankings[:100],
    }


# ---------- 选题看板 ----------

@app.get("/api/topics")
def api_topics(date: str, group: str = "all"):
    _valid_date(date)
    rows = db.topics_for_date(date)
    if group in db.STATUS_GROUPS:
        rows = [r for r in rows if r["status"] in db.STATUS_GROUPS[group]]
    return {"date": date, "group": group, "topics": rows}


@app.get("/api/topics/{topic_id}")
def api_topic_detail(topic_id: str):
    detail = db.topic_detail(topic_id)
    if not detail:
        raise HTTPException(404, "题目不存在")
    return detail


@app.get("/api/summary")
def api_summary(date: str):
    _valid_date(date)
    return db.summary(date)


@app.get("/api/search")
def api_search(q: str, limit: int | None = None):
    query = (q or "").strip()
    if len(query) < 2:
        raise HTTPException(400, "关键词至少2个字符")
    if len(query) > 100:
        raise HTTPException(400, "关键词不能超过100个字符")
    if limit is not None:
        limit = max(1, min(int(limit), 5000))
    result = db.search_ledger(query, limit)
    result.update({
        "query": query,
        "jobs": db.search_jobs(query, limit),
    })
    return result


# ---------- 产物下载 ----------

def _pick_artifact(date: str, kind: str):
    """Find only canonical daily delivery artifacts; adhoc files are isolated."""
    out_dir = Path(config.outputs_dir(date)) / "delivery"
    if not out_dir.is_dir():
        return None
    ext = ".docx" if kind == "word" else ".xlsx"
    hits = sorted(path for path in out_dir.rglob(f"*{ext}") if path.is_file())
    if not hits:
        return None
    canonical = (
        f"{date}-finance-topics.docx" if kind == "word"
        else f"{date}-topic-ledger.xlsx"
    )
    for path in hits:
        if path.name == canonical:
            return str(path)
    stable = [path for path in hits if not any(
        token in path.stem.lower() for token in ("enriched", "mainline", "screened", "general")
    )]
    return str((stable or hits)[0])


@app.get("/api/artifacts")
def api_artifacts(date: str, type: str, check: int = 0):
    _valid_date(date)
    if type not in ("word", "xlsx", "sqlite"):
        raise HTTPException(400, "type 仅支持 word/xlsx/sqlite")
    if type == "sqlite":
        path = config.ledger_db_path(date) if db.ledger_exists(date) else None
        name = "topic-ledger.sqlite"
    else:
        path = _pick_artifact(date, type)
        name = os.path.basename(path) if path else ""
    if check:
        return {"exists": bool(path), "name": name}
    if not path:
        raise HTTPException(404, "产物不存在（当天任务可能尚未运行或未生成）")
    if type == "sqlite":
        path = db.copy_ledger_to_temp(date)  # 复制临时副本，避免锁库
        return FileResponse(path, filename=name, background=BackgroundTask(os.unlink, path))
    return FileResponse(path, filename=name)


QUALITY_FILES = {
    "initial_word": ("initial-finance-topics.docx", ".docx"),
    "codex_review": ("codex-review.json", ".json"),
    "deepseek_first": ("deepseek-first-pass.json", ".json"),
    "deepseek_final": ("deepseek-final-pass.json", ".json"),
}


def _quality_dir(date: str) -> Path:
    return Path(config.outputs_dir(date)) / "delivery" / "editorial-quality"


@app.get("/api/quality")
def api_quality(date: str):
    _valid_date(date)
    root = _quality_dir(date)
    files = {key: (root / name).is_file() for key, (name, _suffix) in QUALITY_FILES.items()}
    final_json = (root / "final-processed-topics.json").is_file()
    return {
        "date": date,
        "started": files["initial_word"],
        "complete": final_json and files["codex_review"] and files["deepseek_final"],
        "files": files,
    }


@app.get("/api/quality/{kind}")
def api_quality_artifact(kind: str, date: str):
    _valid_date(date)
    spec = QUALITY_FILES.get(kind)
    if not spec:
        raise HTTPException(404, "质量闭环产物类型不存在")
    name, suffix = spec
    path = (_quality_dir(date) / name).resolve()
    if not path.is_file() or path.suffix.lower() != suffix:
        raise HTTPException(404, "质量闭环产物不存在")
    if not path.is_relative_to(_quality_dir(date).resolve()):
        raise HTTPException(400, "质量闭环产物路径无效")
    return FileResponse(str(path), filename=path.name)


@app.get("/api/jobs/{job_id}/artifacts/{kind}")
def api_job_artifact(job_id: str, kind: str):
    if kind not in ("word", "excel"):
        raise HTTPException(400, "kind 仅支持 word/excel")
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(404, "任务不存在")
    try:
        artifacts = json.loads(job.get("artifacts_json") or "{}")
    except json.JSONDecodeError:
        artifacts = {}
    path_text = artifacts.get(kind)
    if not path_text:
        raise HTTPException(404, "该任务没有对应产物")

    path = Path(path_text).resolve()
    date_root = Path(config.outputs_dir(job["biz_date"])).resolve()
    expected_root = (
        date_root / "adhoc" / job_id
        if job["job_type"] == "adhoc"
        else date_root
    ).resolve()
    if job["job_type"] == "writing_outline":
        expected_root = (date_root / "outlines" / job_id).resolve()
    if not path.is_file() or not path.is_relative_to(expected_root):
        raise HTTPException(400, "任务产物路径无效")
    suffix = ".docx" if kind == "word" else ".xlsx"
    if path.suffix.lower() != suffix:
        raise HTTPException(400, "任务产物类型无效")
    return FileResponse(str(path), filename=path.name)


# ---------- 台账只读预览 ----------

SOURCE_LABELS = {
    "界面新闻": "界面新闻",
    "澎湃新闻": "澎湃新闻",
    "虎嗅": "虎嗅",
    "36氪": "36氪",
    "腾讯新闻 CLI": "腾讯新闻",
    "腾讯新闻": "腾讯新闻",
    "同花顺财经": "同花顺财经",
    "新京报财经": "新京报财经",
    "第一财经": "第一财经",
    "每日经济新闻": "每日经济新闻",
    "凤凰财经": "凤凰财经",
    "央视财经": "央视财经",
    "新浪财经": "新浪财经",
}


@app.get("/api/ledger-insights")
def api_ledger_insights(date: str = ""):
    biz_date = _valid_date(date or config.today())
    source_path = Path(config.outputs_dir(biz_date)) / "source-tests.json"
    if not source_path.is_file():
        return {"date": biz_date, "missing": True, "sources": []}
    try:
        payload = json.loads(source_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(500, "采集统计文件无法读取") from exc

    source_rows = payload.get("results") or []
    rows_by_source = {
        SOURCE_LABELS.get(str(row.get("source"))): row
        for row in source_rows
        if SOURCE_LABELS.get(str(row.get("source")))
    }
    total = sum(int(row.get("raw_window_count") or 0) for row in rows_by_source.values())
    sources = []
    for source in (
        "界面新闻", "澎湃新闻", "虎嗅", "36氪", "腾讯新闻", "同花顺财经",
        "新京报财经", "第一财经", "每日经济新闻", "凤凰财经", "央视财经", "新浪财经",
    ):
        row = rows_by_source.get(source, {})
        count = int(row.get("raw_window_count") or 0)
        sources.append({
            "source": source,
            "count": count,
            "share": round(count * 100 / total, 2) if total else 0,
            "returned_count": int(row.get("returned_count") or 0),
            "coverage_status": row.get("coverage_status") or "incomplete",
            "coverage_note": row.get("coverage_note") or "尚无覆盖说明",
            "error": row.get("error") or "",
        })
    returned = int(payload.get("total_returned") or 0)
    return {
        "date": biz_date,
        "missing": False,
        "updated_at": datetime.fromtimestamp(
            source_path.stat().st_mtime, config.tz()
        ).isoformat(timespec="seconds"),
        "total_returned": returned,
        "raw_total": total,
        "retention_rate": round(total * 100 / returned, 2) if returned else 0,
        "complete_count": sum(item["coverage_status"] == "complete" for item in sources),
        "sources": sources,
    }

@app.get("/api/db/tables")
def api_db_tables():
    return {
        "missing": not db.ledger_exists(),
        "tables": [{"name": n, "label": l, "columns": db.table_columns(n)}
                   for n, l in db.LEDGER_TABLES.items()],
    }


@app.get("/api/db/{name}")
def api_db_rows(name: str, page: int = 1, per: int = 50,
                col: str = "", val: str = "", sort: str = "", dir: str = "asc"):
    if name not in db.LEDGER_TABLES:
        raise HTTPException(404, "未知表（仅允许白名单台账表）")
    return db.table_rows(name, page, per, col, val, sort, dir)


# ---------- 任务 ----------

@app.post("/api/uploads/word")
async def api_upload_word(request: Request, date: str):
    date = _valid_date(date)
    filename = unquote(request.headers.get("x-filename", ""))
    if not filename.lower().endswith(".docx"):
        raise HTTPException(400, "仅支持 .docx 格式的 Word 文件")
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            if int(content_length) > MAX_WORD_UPLOAD:
                raise HTTPException(413, "Word 文件不能超过20MB")
        except ValueError as exc:
            raise HTTPException(400, "文件长度信息无效") from exc
    data = await request.body()
    if not data:
        raise HTTPException(400, "上传文件为空")
    if len(data) > MAX_WORD_UPLOAD:
        raise HTTPException(413, "Word 文件不能超过20MB")
    upload_id = uuid.uuid4().hex
    path = _upload_dir(date) / f"{upload_id}.docx"
    path.write_bytes(data)
    try:
        _validate_docx(path)
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return {"upload_id": upload_id, "name": os.path.basename(filename), "size": len(data)}


class SampleIn(BaseModel):
    sample_type: str
    approval_type: str
    title: str = ""
    topic_id: str = ""
    source_key: str = ""
    biz_date: str = ""
    upload_id: str = ""
    note: str = ""


class SamplePatch(BaseModel):
    enabled: bool | None = None
    title: str | None = None
    note: str | None = None


@app.get("/api/samples")
def api_samples(sample_type: str = ""):
    if sample_type and sample_type not in {"topic", "outline"}:
        raise HTTPException(400, "sample_type 仅支持 topic/outline")
    rows = db.list_samples(sample_type)
    for row in rows:
        row["content_preview"] = row.pop("content_text", "")[:500]
    return {
        "samples": rows,
        "counts": {
            kind: len(db.list_samples(kind, enabled_only=True))
            for kind in ("topic", "outline")
        },
    }


@app.get("/api/sample-sources")
def api_sample_sources(sample_type: str, date: str):
    if sample_type not in {"topic", "outline"}:
        raise HTTPException(400, "sample_type 仅支持 topic/outline")
    biz_date = _valid_date(date)
    sources = _sample_sources(sample_type, biz_date)
    return {
        "sample_type": sample_type,
        "date": biz_date,
        "sources": [{key: value for key, value in item.items() if key != "source_path"}
                    for item in sources],
    }


@app.get("/api/samples/{sample_id}")
def api_sample_detail(sample_id: str):
    sample = db.get_sample(sample_id)
    if not sample:
        raise HTTPException(404, "样本不存在")
    return sample


@app.get("/api/samples/{sample_id}/word")
def api_sample_word(sample_id: str):
    sample = db.get_sample(sample_id)
    if not sample or not sample.get("source_path"):
        raise HTTPException(404, "样本没有上传原件")
    path = Path(sample["source_path"]).resolve()
    root = (_sample_root() / "files").resolve()
    if not path.is_file() or not path.is_relative_to(root):
        raise HTTPException(400, "样本文件路径无效")
    return FileResponse(str(path), filename=sample.get("source_filename") or path.name)


@app.post("/api/samples")
def api_create_sample(body: SampleIn):
    if body.sample_type not in {"topic", "outline"}:
        raise HTTPException(400, "样本类型无效")
    if body.approval_type not in {"direct", "modified", "adhoc"}:
        raise HTTPException(400, "通过方式无效")
    if not body.source_key:
        kind = "正式选题 Word" if body.sample_type == "topic" else "书写提纲流程 Word"
        raise HTTPException(400, f"必须先从{kind}选择内容")
    biz_date = _valid_date(body.biz_date or config.today())
    uploaded = _uploaded_word(biz_date, body.upload_id) if body.upload_id else None
    if body.upload_id and not uploaded:
        raise HTTPException(400, "上传的 Word 不存在或已失效，请重新上传")
    if body.approval_type == "modified" and not uploaded:
        raise HTTPException(400, "修改后通过必须上传修改后的 Word")
    source_path = source_filename = ""
    source = next((item for item in _sample_sources(body.sample_type, biz_date)
                   if secrets.compare_digest(item["source_key"], body.source_key)), None)
    if not source:
        kind = "正式选题 Word" if body.sample_type == "topic" else "书写提纲流程 Word"
        raise HTTPException(400, f"找不到对应的{kind}内容，请刷新样本库")
    if uploaded:
        content_text = _docx_text(uploaded)
        sample_id = uuid.uuid4().hex
        source_path_obj = _sample_root() / "files" / f"{sample_id}.docx"
        shutil.copy2(uploaded, source_path_obj)
        source_path = str(source_path_obj)
        source_filename = body.title.strip() + ".docx" if body.title.strip() else "approved-sample.docx"
        title = body.title.strip() or source["title"]
    else:
        sample_id = uuid.uuid4().hex
        title = source["title"]
        content_text = source["content_text"]
        source_path_obj = _sample_root() / "files" / f"{sample_id}.docx"
        shutil.copy2(source["source_path"], source_path_obj)
        source_path = str(source_path_obj)
        source_filename = source["source_filename"]
    stamp = config.now_iso()
    sample = db.insert_sample({
        "sample_id": sample_id, "sample_type": body.sample_type,
        "approval_type": body.approval_type, "title": title,
        "topic_id": body.source_key.strip() or body.topic_id.strip(), "biz_date": biz_date,
        "source_filename": source_filename, "source_path": source_path,
        "content_text": content_text, "note": body.note.strip(),
        "enabled": 1, "created_at": stamp, "updated_at": stamp,
    })
    _rebuild_sample_learning_files()
    return sample


@app.patch("/api/samples/{sample_id}")
def api_update_sample(sample_id: str, body: SamplePatch):
    if not db.get_sample(sample_id):
        raise HTTPException(404, "样本不存在")
    fields = {"updated_at": config.now_iso()}
    if body.enabled is not None:
        fields["enabled"] = int(body.enabled)
    if body.title is not None:
        if not body.title.strip():
            raise HTTPException(400, "样本标题不能为空")
        fields["title"] = body.title.strip()
    if body.note is not None:
        fields["note"] = body.note.strip()
    sample = db.update_sample(sample_id, **fields)
    _rebuild_sample_learning_files()
    return sample


@app.delete("/api/samples/{sample_id}")
def api_delete_sample(sample_id: str):
    sample = db.delete_sample(sample_id)
    if not sample:
        raise HTTPException(404, "样本不存在")
    if sample.get("source_path"):
        path = Path(sample["source_path"]).resolve()
        root = (_sample_root() / "files").resolve()
        if path.is_relative_to(root):
            path.unlink(missing_ok=True)
    _rebuild_sample_learning_files()
    return {"ok": True}

class JobIn(BaseModel):
    job_type: str
    instruction: str = ""
    topic_ids: list[str] | None = None
    biz_date: str = ""
    ingest: bool = True
    upload_id: str = ""


def _render_or_400(body: JobIn, job_id: str = "", source_word: str = ""):
    biz_date = _valid_date(body.biz_date or config.today())
    uploaded = _uploaded_word(biz_date, body.upload_id) if body.upload_id else None
    if body.upload_id and not uploaded:
        raise HTTPException(400, "上传的 Word 不存在或已失效，请重新上传")
    if body.job_type == "writing_outline" and not uploaded and not _pick_artifact(biz_date, "word"):
        raise HTTPException(409, "请先完成并生成当天选题 Word，再书写提纲")
    try:
        topic_samples = str(_sample_learning_file("topic")) if db.list_samples("topic", enabled_only=True) else ""
        outline_samples = str(_sample_learning_file("outline")) if db.list_samples("outline", enabled_only=True) else ""
        name, text = prompts.render(
            body.job_type, biz_date,
            instruction=body.instruction,
            topic_ids=body.topic_ids,
            ingest=True if body.job_type == "adhoc" else body.ingest,
            job_id=job_id,
            source_word=source_word or (str(uploaded) if uploaded else ""),
            topic_samples=topic_samples,
            outline_samples=outline_samples,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return name, text, biz_date


@app.post("/api/preview")
def api_preview(body: JobIn):
    name, text, biz_date = _render_or_400(body)
    return {"template": name, "prompt": text, "biz_date": biz_date,
            "job_type": body.job_type, "topic_ids": body.topic_ids or []}


@app.post("/api/jobs")
def api_create_job(body: JobIn):
    job_id = config.now().strftime("%Y%m%d") + "-" + uuid.uuid4().hex[:8]
    biz_date = _valid_date(body.biz_date or config.today())
    source_word = ""
    uploaded = _uploaded_word(biz_date, body.upload_id) if body.upload_id else None
    if uploaded:
        input_dir = Path(config.outputs_dir(biz_date)) / "outlines" / job_id / "input"
        input_dir.mkdir(parents=True, exist_ok=True)
        source = input_dir / "editor-modified-topics.docx"
        shutil.copy2(uploaded, source)
        source_word = str(source)
    _, text, biz_date = _render_or_400(body, job_id=job_id, source_word=source_word)
    job = manager.submit(body.job_type, biz_date, text,
                         user_instruction=body.instruction,
                         topic_ids=body.topic_ids, job_id=job_id)
    return job


@app.get("/api/jobs")
def api_list_jobs(status: str = "", limit: int = 50):
    return {"jobs": db.list_jobs(status or None, limit)}


@app.get("/api/jobs/{job_id}")
def api_job_detail(job_id: str):
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(404, "任务不存在")
    job["log_tail"] = db.read_log_tail(job.get("log_path") or "")
    return job


@app.get("/api/jobs/{job_id}/log")
def api_job_log(job_id: str):
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(404, "任务不存在")
    log_path = job.get("log_path") or ""
    if not log_path or not os.path.isfile(log_path):
        raise HTTPException(404, "任务日志尚未生成")
    expected_dir = os.path.realpath(config.logs_dir()) + os.sep
    resolved = os.path.realpath(log_path)
    if not resolved.startswith(expected_dir):
        raise HTTPException(400, "任务日志路径无效")
    return FileResponse(resolved, media_type="text/plain; charset=utf-8",
                        filename=f"{job_id}.log")


@app.post("/api/jobs/{job_id}/cancel")
def api_cancel_job(job_id: str):
    if not manager.cancel(job_id):
        raise HTTPException(400, "任务不存在或已结束，无法取消")
    return {"ok": True}


@app.get("/api/runner/status")
def api_runner_status():
    st = manager.status()
    last = db.last_scheduled()
    return {
        "running": st["running"],
        "queued": st["queued"],
        "next_run": sched.next_run(),
        "cron": config.get()["schedule"]["cron"],
        "last_scheduled": last,
    }


# ---------- 配置 ----------

@app.get("/api/config")
def api_get_config():
    return config.get()


@app.put("/api/config")
def api_put_config(body: dict):
    site = body.get("site") or {}
    schedule = body.get("schedule") or {}
    cron = str(schedule.get("cron") or config.get()["schedule"]["cron"]).strip()
    timezone = str(site.get("timezone") or config.get()["site"]["timezone"]).strip()
    try:
        ZoneInfo(timezone)
    except ZoneInfoNotFoundError:
        raise HTTPException(400, f"未知时区: {timezone}")
    port = int(site.get("port") or config.get()["site"]["port"])
    if not 1 <= port <= 65535:
        raise HTTPException(400, "端口必须在1至65535之间")
    try:
        sched.validate_cron(cron, ZoneInfo(timezone))
    except Exception as exc:
        raise HTTPException(400, f"cron格式错误: {exc}")
    merged = config.save(body)
    cron = merged.get("schedule", {}).get("cron")
    if cron:
        try:
            sched.reschedule(cron)
        except Exception as exc:
            return {"ok": True, "config": merged,
                    "warning": f"配置已保存，但 cron 重排失败: {exc}"}
    return {"ok": True, "config": merged}
