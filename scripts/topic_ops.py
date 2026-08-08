#!/usr/bin/env python3
"""Persist, score, fingerprint, deduplicate, and export finance topic candidates."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

SCORE_LIMITS = {
    "timeliness": 20,
    "company": 15,
    "event": 15,
    "contradiction": 20,
    "traffic": 10,
    "extension": 10,
    "evidence": 10,
}
FINAL_STATUSES = {"submitted", "approved"}
WORD_ARTICLE_CLASSES = {"information_feature", "deep_feature"}
WORD_MAX_TOPICS = 10
CORE_SOURCE_GRADES = {"S", "A", "B"}
EDITORIAL_STORY_ROUTES = {"A_company", "B_industry_case", "C_newsflash", "D_drop"}
EDITORIAL_HARD_GATES = {
    "no_concrete_subject", "outside_consumer_scope", "foreign_without_china_link",
    "local_or_niche_subject", "pure_macro_or_policy", "no_substantive_consequence",
    "insufficient_verifiable_facts", "direct_veto", "non_news_content",
}
FORBIDDEN_CONTRADICTIONS = {
    "现有资料能证明事件和直接后果，但仍需拆分形成机制与持续性",
    "官方文件中的程序状态不能提前写成最终结论",
}
SHANGHAI = ZoneInfo("Asia/Shanghai")
VALID_STATUSES = {
    "candidate", "needs_verification", "shortlisted", "submitted", "approved",
    "published", "rejected", "duplicate", "expired",
}
NAMED_EDITORIAL_SOURCES = (
    "界面新闻", "澎湃新闻", "虎嗅", "36氪", "同花顺财经", "新京报财经",
    "第一财经", "每日经济新闻", "凤凰财经", "央视财经", "新浪财经",
)
AUTHORITATIVE_SOURCES = ("界面新闻", "澎湃新闻")
BUSINESS_SOURCES = ("虎嗅", "36氪")
REQUIRED_COLLECTION_SOURCES = (
    "界面新闻", "澎湃新闻", "虎嗅", "36氪", "腾讯新闻 CLI", "同花顺财经",
    "新京报财经", "第一财经", "每日经济新闻", "凤凰财经", "央视财经", "新浪财经",
)

SCHEMA = """
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS topics (
  topic_id TEXT PRIMARY KEY,
  discovered_date TEXT NOT NULL,
  event_date TEXT,
  first_reported_at TEXT,
  industry TEXT,
  company TEXT NOT NULL,
  company_aliases_json TEXT NOT NULL DEFAULT '[]',
  company_type TEXT,
  event_type TEXT,
  latest_event TEXT NOT NULL,
  key_numbers TEXT,
  contradictions_json TEXT NOT NULL DEFAULT '[]',
  suggested_title TEXT NOT NULL,
  increment_text TEXT,
  traffic_signal TEXT,
  interview_direction TEXT,
  wording_risk TEXT,
  status TEXT NOT NULL,
  grade TEXT,
  rejection_reason TEXT,
  editor_feedback TEXT,
  channel_name TEXT,
  article_url TEXT,
  published_date TEXT,
  fingerprint TEXT NOT NULL,
  semantic_summary TEXT,
  keywords_json TEXT NOT NULL DEFAULT '[]',
  similarity REAL NOT NULL DEFAULT 0,
  similar_topic_id TEXT,
  netease_finance_check TEXT NOT NULL DEFAULT 'not_checked',
  netease_hao_check TEXT NOT NULL DEFAULT 'not_checked',
  wechat_backend_check TEXT NOT NULL DEFAULT 'not_checked',
  new_facts TEXT,
  dedupe_conclusion TEXT,
  override_reason TEXT,
  score_timeliness INTEGER NOT NULL DEFAULT 0,
  score_company INTEGER NOT NULL DEFAULT 0,
  score_event INTEGER NOT NULL DEFAULT 0,
  score_contradiction INTEGER NOT NULL DEFAULT 0,
  score_traffic INTEGER NOT NULL DEFAULT 0,
  score_extension INTEGER NOT NULL DEFAULT 0,
  score_evidence INTEGER NOT NULL DEFAULT 0,
  score_total INTEGER NOT NULL DEFAULT 0,
  sections_json TEXT NOT NULL DEFAULT '[]',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_topics_fingerprint ON topics(fingerprint);
CREATE INDEX IF NOT EXISTS idx_topics_company ON topics(company);
CREATE INDEX IF NOT EXISTS idx_topics_status ON topics(status);
CREATE TABLE IF NOT EXISTS topic_editorial (
  topic_id TEXT PRIMARY KEY REFERENCES topics(topic_id) ON DELETE CASCADE,
  article_type TEXT,
  article_class TEXT,
  article_class_label TEXT,
  writing_cycle TEXT,
  section_plan TEXT,
  story_route TEXT,
  selection_gate_json TEXT NOT NULL DEFAULT '{}',
  quick_news_gate_json TEXT NOT NULL DEFAULT '{}',
  five_question_answers_json TEXT NOT NULL DEFAULT '[]',
  selection_reason TEXT,
  research_coverage_json TEXT NOT NULL DEFAULT '[]',
  research_questions_json TEXT NOT NULL DEFAULT '[]',
  core_question TEXT,
  thesis TEXT,
  main_number TEXT,
  news_trigger_json TEXT NOT NULL DEFAULT '[]',
  outline_json TEXT NOT NULL DEFAULT '[]',
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sources (
  source_id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  source_type TEXT,
  grade TEXT NOT NULL,
  title TEXT NOT NULL,
  url TEXT NOT NULL,
  published_at TEXT,
  accessed_at TEXT,
  supports TEXT,
  quote_text TEXT,
  document_no TEXT,
  cross_verified INTEGER NOT NULL DEFAULT 0,
  directly_citable INTEGER NOT NULL DEFAULT 0,
  material_layers_json TEXT NOT NULL DEFAULT '[]',
  source_role TEXT,
  source_use TEXT,
  relevance_note TEXT,
  period_label TEXT,
  is_current_trigger INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  UNIQUE(url, title)
);
CREATE TABLE IF NOT EXISTS topic_sources (
  topic_id TEXT NOT NULL REFERENCES topics(topic_id) ON DELETE CASCADE,
  source_id TEXT NOT NULL REFERENCES sources(source_id) ON DELETE CASCADE,
  PRIMARY KEY(topic_id, source_id)
);
CREATE TABLE IF NOT EXISTS decisions (
  decision_id INTEGER PRIMARY KEY AUTOINCREMENT,
  topic_id TEXT NOT NULL REFERENCES topics(topic_id) ON DELETE CASCADE,
  old_status TEXT,
  new_status TEXT NOT NULL,
  reason TEXT,
  actor TEXT NOT NULL DEFAULT 'Codex',
  decided_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS search_logs (
  search_id INTEGER PRIMARY KEY AUTOINCREMENT,
  search_date TEXT,
  channel TEXT NOT NULL,
  query TEXT NOT NULL,
  status TEXT NOT NULL,
  result_count INTEGER,
  searched_at TEXT NOT NULL,
  time_window TEXT,
  error_text TEXT
);
CREATE TABLE IF NOT EXISTS search_materials (
  result_id TEXT NOT NULL,
  search_date TEXT NOT NULL,
  query TEXT NOT NULL,
  channel TEXT NOT NULL,
  title TEXT NOT NULL,
  url TEXT NOT NULL,
  normalized_url TEXT NOT NULL,
  grade TEXT NOT NULL,
  published_at TEXT NOT NULL,
  accessed_at TEXT NOT NULL,
  clue TEXT,
  in_window INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  PRIMARY KEY(search_date, result_id),
  UNIQUE(search_date, normalized_url)
);
CREATE INDEX IF NOT EXISTS idx_search_materials_date ON search_materials(search_date);
CREATE INDEX IF NOT EXISTS idx_search_materials_channel ON search_materials(channel);
CREATE TABLE IF NOT EXISTS raw_search_materials (
  result_id TEXT NOT NULL,
  search_date TEXT NOT NULL,
  query TEXT NOT NULL,
  channel TEXT NOT NULL,
  source_channel TEXT,
  title TEXT NOT NULL,
  summary_text TEXT,
  url TEXT NOT NULL,
  normalized_url TEXT NOT NULL,
  published_at TEXT NOT NULL,
  accessed_at TEXT NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY(search_date, result_id),
  UNIQUE(search_date, normalized_url)
);
CREATE TABLE IF NOT EXISTS material_reviews (
  search_date TEXT NOT NULL,
  result_id TEXT NOT NULL,
  decision TEXT NOT NULL CHECK(decision IN ('include','exclude')),
  industry TEXT,
  companies_json TEXT NOT NULL DEFAULT '[]',
  source_channel TEXT,
  channel_category TEXT,
  grade TEXT,
  reason TEXT NOT NULL,
  screened_by TEXT NOT NULL,
  screened_at TEXT NOT NULL,
  PRIMARY KEY(search_date, result_id),
  FOREIGN KEY(search_date, result_id) REFERENCES raw_search_materials(search_date, result_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_raw_search_materials_date ON raw_search_materials(search_date);
CREATE INDEX IF NOT EXISTS idx_material_reviews_decision ON material_reviews(search_date, decision);
CREATE TABLE IF NOT EXISTS editorial_material_dispositions (
  search_date TEXT NOT NULL,
  result_id TEXT NOT NULL,
  decision TEXT NOT NULL CHECK(decision IN ('promote','drop')),
  story_route TEXT,
  topic_id TEXT,
  candidate_group_id TEXT,
  subject TEXT,
  event_type TEXT,
  event_key TEXT,
  report_period TEXT,
  hard_gate TEXT,
  confidence TEXT,
  reason TEXT NOT NULL,
  evaluated_by TEXT NOT NULL,
  evaluated_at TEXT NOT NULL,
  PRIMARY KEY(search_date, result_id),
  FOREIGN KEY(search_date, result_id) REFERENCES material_reviews(search_date, result_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_editorial_dispositions_decision
  ON editorial_material_dispositions(search_date, decision);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def normalize_text(value: Any) -> str:
    text = str(value or "").lower().strip()
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", text)


def normalize_keywords(values: Any) -> list[str]:
    if isinstance(values, str):
        values = re.split(r"[,，;；|\s]+", values)
    return sorted({normalize_text(v) for v in (values or []) if normalize_text(v)})


def parse_date(value: Any) -> date | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        return date.fromisoformat(raw)
    try:
        iso_value = raw.replace("Z", "+00:00")
        iso_value = re.sub(r"(T|\s)(\d):(\d{2}:\d{2})", r"\g<1>0\2:\3", iso_value)
        parsed = datetime.fromisoformat(iso_value)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=SHANGHAI)
        return parsed.astimezone(SHANGHAI).date()
    except ValueError:
        return None


def in_three_day_window(value: Any, search_date: date) -> bool:
    published = parse_date(value)
    return published is not None and search_date - timedelta(days=2) <= published <= search_date


def normalize_url(value: Any) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    parsed = urlsplit(raw)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return ""
    ignored = {"fbclid", "gclid", "spm", "utm_campaign", "utm_content", "utm_medium", "utm_source", "utm_term"}
    query = urlencode(sorted((key, val) for key, val in parse_qsl(parsed.query, keep_blank_values=True) if key.lower() not in ignored))
    path = parsed.path.rstrip("/") or "/"
    return urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), path, query, ""))


def material_source_name(item: dict[str, Any]) -> str:
    source_url = str(item.get("source_url") or "").strip()
    if str(item.get("grade") or "").upper() == "S" and source_url:
        source_host = urlsplit(source_url).netloc.lower()
        direct_domains = {
            "cninfo.com.cn": "巨潮资讯网",
            "sse.com.cn": "上海证券交易所",
            "szse.cn": "深圳证券交易所",
            "samr.gov.cn": "国家市场监督管理总局",
            "mofcom.gov.cn": "商务部",
            "hkexnews.hk": "香港交易所",
        }
        for domain, name in direct_domains.items():
            if source_host == domain or source_host.endswith(f".{domain}"):
                return name
    explicit = str(item.get("source_channel") or "").strip()
    aliases = {
        "界面": "界面新闻", "界面新闻": "界面新闻",
        "澎湃": "澎湃新闻", "澎湃新闻": "澎湃新闻",
        "虎嗅": "虎嗅", "虎嗅网": "虎嗅",
        "36kr": "36氪", "36氪": "36氪",
        "金错刀": "金错刀", "金错刀品类冠军": "金错刀",
        "巨潮资讯": "巨潮资讯网", "巨潮资讯网": "巨潮资讯网",
        "腾讯新闻": "腾讯新闻 CLI", "腾讯新闻 CLI": "腾讯新闻 CLI",
        "财联社": "财联社", "央视新闻": "央视新闻", "央视财经": "央视财经",
        "新浪财经": "新浪财经", "证券时报": "证券时报", "证券日报": "证券日报",
        "第一财经": "第一财经", "每日经济新闻": "每日经济新闻",
    }
    if explicit in aliases:
        return aliases[explicit]
    if explicit.startswith("金错刀"):
        return "金错刀"
    host = urlsplit(str(item.get("url") or "")).netloc.lower()
    domain_names = {
        "jiemian.com": "界面新闻",
        "thepaper.cn": "澎湃新闻",
        "huxiu.com": "虎嗅",
        "36kr.com": "36氪",
        "cninfo.com.cn": "巨潮资讯网",
    }
    for domain, name in domain_names.items():
        if host == domain or host.endswith(f".{domain}"):
            return name
    return explicit or host or str(item.get("channel") or "unknown").strip()


def search_gate(payload: dict[str, Any], search_day: date) -> dict[str, Any]:
    raw_unique: dict[str, dict[str, Any]] = {}
    raw_by_id: dict[str, dict[str, Any]] = {}
    excluded_evidence_materials = 0
    for item in payload.get("raw_materials", payload.get("materials", [])):
        if material_source_name(item) == "巨潮资讯网":
            excluded_evidence_materials += 1
            continue
        normalized = normalize_url(item.get("url"))
        if not normalized or not in_three_day_window(item.get("published_at"), search_day):
            continue
        if normalized in raw_unique:
            continue
        raw_unique[normalized] = item
        result_id = str(item.get("result_id") or hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:20])
        raw_by_id[result_id] = item

    reviews_by_id: dict[str, dict[str, Any]] = {}
    duplicate_review_ids: set[str] = set()
    orphan_review_ids: set[str] = set()
    for review in payload.get("material_reviews", []):
        result_id = str(review.get("result_id") or "").strip()
        if not result_id or result_id not in raw_by_id:
            if result_id:
                orphan_review_ids.add(result_id)
            continue
        if result_id in reviews_by_id:
            duplicate_review_ids.add(result_id)
            continue
        reviews_by_id[result_id] = review

    unique: dict[str, dict[str, Any]] = {}
    invalid_review_ids: list[str] = []
    for result_id, item in raw_by_id.items():
        review = reviews_by_id.get(result_id)
        if not review:
            continue
        decision = str(review.get("decision") or "").strip().lower()
        reason = str(review.get("reason") or "").strip()
        screened_by = str(review.get("screened_by") or "").strip()
        screened_at = str(review.get("screened_at") or "").strip()
        if decision not in {"include", "exclude"} or not reason or not screened_by or not screened_at:
            invalid_review_ids.append(result_id)
            continue
        if decision != "include":
            continue
        grade = str(review.get("grade") or "").upper()
        category = str(review.get("channel_category") or item.get("channel_category") or "").strip()
        if grade not in {"S", "A", "B", "C", "D"} or not category:
            invalid_review_ids.append(result_id)
            continue
        enriched = dict(item)
        enriched.update({
            "grade": grade,
            "channel_category": category,
            "source_channel": review.get("source_channel") or item.get("source_channel"),
            "screening_reason": reason,
            "screened_by": screened_by,
            "screened_at": screened_at,
        })
        unique[normalize_url(item.get("url"))] = enriched
    tencent_material_count = sum(
        str(item.get("channel", "")).strip().lower() in {
            "tencent_news", "tencent_news_cli", "tencent_news_channel", "tencent_news_qa"
        }
        for item in unique.values()
    )
    s_count = sum(str(item.get("grade", "")).strip().upper() == "S" for item in unique.values())
    source_counts: dict[str, int] = {}
    for item in unique.values():
        name = material_source_name(item)
        source_counts[name] = source_counts.get(name, 0) + 1
    named_counts = {name: source_counts.get(name, 0) for name in NAMED_EDITORIAL_SOURCES}
    authoritative_count = sum(named_counts[name] for name in AUTHORITATIVE_SOURCES)
    business_count = sum(named_counts[name] for name in BUSINESS_SOURCES)
    named_editorial_count = sum(named_counts.values())
    attempted_sources = {
        material_source_name({
            "source_channel": log.get("source_channel") or log.get("source"),
            "channel": log.get("channel"),
        })
        for log in payload.get("searches", [])
    }
    missing_attempts = [name for name in REQUIRED_COLLECTION_SOURCES if name not in attempted_sources]
    failures = []
    unreviewed_count = len(raw_by_id) - len(reviews_by_id)
    if len(raw_unique) < 100:
        failures.append(f"三天内原始去重资料不足100条：{len(raw_unique)}条")
    if unreviewed_count:
        failures.append(f"审核器尚未逐条审阅全部原始资料：缺{unreviewed_count}条")
    if duplicate_review_ids:
        failures.append(f"存在重复审阅记录：{len(duplicate_review_ids)}条")
    if orphan_review_ids:
        failures.append(f"存在无法对应原始资料的审阅记录：{len(orphan_review_ids)}条")
    if invalid_review_ids:
        failures.append(f"存在字段不完整的审阅记录：{len(set(invalid_review_ids))}条")
    if len(unique) < 100:
        failures.append(f"语义审核后的合格资料不足100条：{len(unique)}条")
    if missing_attempts:
        failures.append(f"固定十二源未全部执行：{', '.join(missing_attempts)}")
    if authoritative_count < 15:
        failures.append(f"界面新闻与澎湃新闻合计不足15条：{authoritative_count}条")
    for source in AUTHORITATIVE_SOURCES:
        if named_counts[source] < 3:
            failures.append(f"{source}不足3条：{named_counts[source]}条")
    if business_count < 20:
        failures.append(f"虎嗅与36氪合计不足20条：{business_count}条")
    if named_editorial_count < 35:
        failures.append(f"十一个指定媒体合计不足35条：{named_editorial_count}条")
    return {
        "ready": not failures,
        "raw_window_materials": len(raw_unique),
        "reviewed_materials": len(reviews_by_id),
        "excluded_materials": sum(
            str(review.get("decision") or "").lower() == "exclude"
            for review in reviews_by_id.values()
        ),
        "qualified_materials": len(unique),
        "tencent_news_materials": tencent_material_count,
        "excluded_cninfo_evidence_materials": excluded_evidence_materials,
        "s_grade_materials": s_count,
        "source_distribution": source_counts,
        "named_editorial_distribution": named_counts,
        "authoritative_media_materials": authoritative_count,
        "business_media_materials": business_count,
        "named_editorial_materials": named_editorial_count,
        "window_start": (search_day - timedelta(days=2)).isoformat(),
        "window_end": search_day.isoformat(),
        "failures": failures,
        "items": unique,
    }


def make_fingerprint(topic: dict[str, Any]) -> str:
    payload = "|".join([
        normalize_text(topic.get("company")),
        normalize_text(topic.get("event_type")),
        normalize_text(topic.get("event_date")),
        ",".join(normalize_keywords(topic.get("keywords"))),
    ])
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def jaccard(a: list[str], b: list[str]) -> float:
    left, right = set(a), set(b)
    if not left and not right:
        return 1.0
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def score_topic(topic: dict[str, Any]) -> tuple[dict[str, int], int]:
    provided = topic.get("scores") or {}
    scores: dict[str, int] = {}
    for key, limit in SCORE_LIMITS.items():
        raw = provided.get(key, 0)
        try:
            value = int(raw)
        except (TypeError, ValueError):
            value = 0
        scores[key] = max(0, min(limit, value))
    return scores, sum(scores.values())


def validate_topic_contradictions(topics: list[dict[str, Any]]) -> None:
    owners: dict[str, list[str]] = {}
    for topic in topics:
        topic_id = str(topic.get("topic_id") or "未命名选题")
        contradictions = topic.get("contradictions") or []
        if topic.get("status") in FINAL_STATUSES and not contradictions:
            raise ValueError(f"final topic is missing topic-specific contradictions: {topic_id}")
        seen: set[str] = set()
        for contradiction in contradictions:
            value = str(contradiction or "").strip()
            if not value:
                raise ValueError(f"empty contradiction in {topic_id}")
            if value in FORBIDDEN_CONTRADICTIONS:
                raise ValueError(f"generic contradiction template in {topic_id}: {value}")
            normalized = re.sub(r"\s+", "", value)
            if normalized in seen:
                raise ValueError(f"duplicate contradiction within {topic_id}: {value}")
            seen.add(normalized)
            owners.setdefault(normalized, []).append(topic_id)
    repeated = {text: ids for text, ids in owners.items() if len(set(ids)) > 1}
    if repeated:
        details = "; ".join(f"{text}:{','.join(ids)}" for text, ids in repeated.items())
        raise ValueError(f"contradictions duplicated across topics: {details}")


def validate_grouped_disposition(disposition: dict[str, Any]) -> None:
    result_id = str(disposition.get("result_id") or "unknown-result")
    decision = str(disposition.get("decision") or "").strip().lower()
    route = str(disposition.get("story_route") or "").strip()
    group_id = str(disposition.get("candidate_group_id") or "").strip()
    event_type = str(disposition.get("event_type") or "").strip()
    event_key = str(disposition.get("event_key") or "").strip()
    report_period = str(disposition.get("report_period") or "").strip()
    confidence = str(disposition.get("confidence") or "").strip()
    hard_gate = str(disposition.get("hard_gate") or "").strip()
    topic_id = str(disposition.get("topic_id") or "").strip()
    if not group_id or not event_type or not event_key or not report_period:
        raise ValueError(f"grouped editorial disposition is incomplete: {result_id}")
    if route not in EDITORIAL_STORY_ROUTES or confidence not in {"high", "medium", "low"}:
        raise ValueError(f"grouped editorial disposition has invalid route/confidence: {result_id}")
    if decision == "promote":
        if route == "D_drop" or hard_gate:
            raise ValueError(f"promote disposition conflicts with route/hard gate: {result_id}")
        if not topic_id:
            raise ValueError(f"promote disposition was not reviewed and linked by Agent: {result_id}")
        if not str(disposition.get("evaluated_by") or "").startswith("Agent"):
            raise ValueError(f"promote disposition is not Agent-confirmed: {result_id}")
    elif decision == "drop":
        raise ValueError(f"DeepSeek preliminary drop must not enter delivery: {result_id}")
    else:
        raise ValueError(f"grouped editorial disposition has invalid decision: {result_id}")


INVALID_REJECTION_PREFIXES = (
    "历史SQLite及网易公开检索未发现同事实匹配",
    "公众号后台未授权",
    "具体官方落地页核验失败",
    "S级原文硬门槛",
    "S级资料不足",
)


def outcome_decision_reason(topic: dict[str, Any], status: str) -> str:
    reason = str(topic.get("rejection_reason") or topic.get("dedupe_conclusion") or "").strip()
    if status not in {"rejected", "duplicate"}:
        return reason
    topic_id = topic.get("topic_id") or "unknown-topic"
    if not reason:
        raise ValueError(f"{topic_id} missing topic-specific rejection reason")
    if any(prefix in reason for prefix in INVALID_REJECTION_PREFIXES):
        raise ValueError(
            f"{topic_id} uses a verification result or obsolete source gate as rejection reason"
        )
    return reason


def source_gate(
    sources: list[dict[str, Any]], search_day: date, *, directed: bool = False
) -> tuple[bool, str]:
    if not sources:
        return False, "没有绑定信源"
    has_core_source = any(
        str(source.get("grade", "")).upper() in CORE_SOURCE_GRADES
        and source.get("directly_citable", True) is not False
        and bool(normalize_url(source.get("url")))
        and (
            directed
            or (
                in_three_day_window(source.get("published_at"), search_day)
                and source.get("is_current_trigger", True)
            )
        )
        for source in sources
    )
    if not has_core_source:
        reason = "缺少可直接引用的可信核心来源" if directed else "缺少三天窗口内且可直接引用的可信核心来源"
        return False, reason
    return True, ""


def candidate_evidence_gate(
    topics: list[dict[str, Any]], search_day: date, *, directed: bool = False
) -> dict[str, Any]:
    citable_sources: dict[str, dict[str, Any]] = {}
    s_sources: dict[str, dict[str, Any]] = {}
    topic_failures: dict[str, str] = {}
    for topic in topics:
        if directed and topic.get("status") not in FINAL_STATUSES:
            continue
        topic_id = str(topic.get("topic_id") or "未命名选题")
        ok, reason = source_gate(topic.get("sources", []), search_day, directed=directed)
        if not ok:
            topic_failures[topic_id] = reason
        for source in topic.get("sources", []):
            grade = str(source.get("grade") or "").upper()
            if grade not in CORE_SOURCE_GRADES or source.get("directly_citable", True) is False:
                continue
            if not directed and not in_three_day_window(source.get("published_at"), search_day):
                continue
            normalized = normalize_url(source.get("url"))
            if normalized:
                citable_sources[normalized] = source
                if grade == "S":
                    s_sources[normalized] = source
    return {
        "ready": True,
        "citable_evidence": len(citable_sources),
        "s_grade_evidence": len(s_sources),
        "topic_failures": topic_failures,
        "failures": [],
    }


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    source_columns = {row["name"] for row in conn.execute("PRAGMA table_info(sources)")}
    migrations = {
        "material_layers_json": "TEXT NOT NULL DEFAULT '[]'",
        "source_role": "TEXT",
        "source_use": "TEXT",
        "relevance_note": "TEXT",
        "period_label": "TEXT",
        "is_current_trigger": "INTEGER NOT NULL DEFAULT 0",
    }
    for column, declaration in migrations.items():
        if column not in source_columns:
            conn.execute(f"ALTER TABLE sources ADD COLUMN {column} {declaration}")
    review_columns = {row["name"] for row in conn.execute("PRAGMA table_info(material_reviews)")}
    if "companies_json" not in review_columns:
        conn.execute("ALTER TABLE material_reviews ADD COLUMN companies_json TEXT NOT NULL DEFAULT '[]'")
    disposition_columns = {
        row["name"] for row in conn.execute("PRAGMA table_info(editorial_material_dispositions)")
    }
    disposition_migrations = {
        "candidate_group_id": "TEXT",
        "subject": "TEXT",
        "event_type": "TEXT",
        "event_key": "TEXT",
        "report_period": "TEXT",
        "hard_gate": "TEXT",
        "confidence": "TEXT",
    }
    for column, declaration in disposition_migrations.items():
        if column not in disposition_columns:
            conn.execute(
                f"ALTER TABLE editorial_material_dispositions ADD COLUMN {column} {declaration}"
            )
    editorial_columns = {row["name"] for row in conn.execute("PRAGMA table_info(topic_editorial)")}
    editorial_migrations = {
        "article_type": "TEXT",
        "article_class": "TEXT",
        "article_class_label": "TEXT",
        "writing_cycle": "TEXT",
        "section_plan": "TEXT",
        "story_route": "TEXT",
        "selection_gate_json": "TEXT NOT NULL DEFAULT '{}'",
        "quick_news_gate_json": "TEXT NOT NULL DEFAULT '{}'",
        "five_question_answers_json": "TEXT NOT NULL DEFAULT '[]'",
        "selection_reason": "TEXT",
        "research_coverage_json": "TEXT NOT NULL DEFAULT '[]'",
        "research_questions_json": "TEXT NOT NULL DEFAULT '[]'",
    }
    for column, declaration in editorial_migrations.items():
        if column not in editorial_columns:
            conn.execute(f"ALTER TABLE topic_editorial ADD COLUMN {column} {declaration}")
    return conn


def find_duplicate(conn: sqlite3.Connection, topic: dict[str, Any], fingerprint: str, threshold: float) -> tuple[str | None, float]:
    exact = conn.execute(
        "SELECT topic_id FROM topics WHERE fingerprint=? AND topic_id<>? ORDER BY updated_at DESC LIMIT 1",
        (fingerprint, topic["topic_id"]),
    ).fetchone()
    if exact:
        return exact["topic_id"], 1.0
    keys = normalize_keywords(topic.get("keywords"))
    best_id, best_score = None, 0.0
    rows = conn.execute(
        "SELECT topic_id, keywords_json FROM topics WHERE company=? AND topic_id<>?",
        (topic.get("company"), topic["topic_id"]),
    ).fetchall()
    for row in rows:
        sim = jaccard(keys, json.loads(row["keywords_json"] or "[]"))
        if sim > best_score:
            best_id, best_score = row["topic_id"], sim
    return (best_id, best_score) if best_score >= threshold else (None, best_score)


def validate_word_eligible_cap(topics: list) -> None:
    """选入硬限制：资讯-中深度/深度资讯与深度稿件合计最多 WORD_MAX_TOPICS 篇。

    资讯-小稿件只进前端、不生成 Word，不计入该上限。
    """
    word_topic_count = sum(
        1 for topic in topics
        if str(topic.get("status") or "").strip() in FINAL_STATUSES
        and str(topic.get("article_class") or "").strip() in WORD_ARTICLE_CLASSES
    )
    if word_topic_count > WORD_MAX_TOPICS:
        raise ValueError(
            "submitted information_feature/deep_feature topics exceed the "
            f"{WORD_MAX_TOPICS}-topic cap: {word_topic_count}"
        )


def ingest(args: argparse.Namespace) -> None:
    payload = json.loads(Path(args.input).read_text(encoding="utf-8"))
    topics = payload.get("topics", [])
    validate_topic_contradictions(topics)
    validate_word_eligible_cap(topics)
    run = payload.get("run", {})
    search_day = parse_date(run.get("search_date"))
    if search_day is None:
        raise ValueError("run.search_date must be an ISO date")
    gate = search_gate(payload, search_day)
    evidence_gate = candidate_evidence_gate(topics, search_day, directed=args.directed)
    if args.directed and not payload.get("raw_materials"):
        gate = {
            "ready": True,
            "mode": "directed",
            "raw_window_materials": 0,
            "qualified_materials": 0,
            "failures": [],
            "items": {},
        }
    conn = connect(Path(args.db))
    stamp = now_iso()
    normalized: list[dict[str, Any]] = []
    with conn:
        if not args.directed:
            conn.execute("DELETE FROM search_logs WHERE search_date=?", (search_day.isoformat(),))
        for log in ([] if args.directed else payload.get("searches", [])):
            queries = log.get("queries")
            query = log.get("query") or (" | ".join(map(str, queries)) if isinstance(queries, list) else "")
            time_window = log.get("time_window")
            if not time_window and log.get("window_start"):
                time_window = f"{log.get('window_start')}..{run.get('search_date')}"
            conn.execute(
                "INSERT INTO search_logs(search_date,channel,query,status,result_count,searched_at,time_window,error_text) VALUES(?,?,?,?,?,?,?,?)",
                (
                    run.get("search_date"), log.get("channel") or log.get("source") or "unknown",
                    query, log.get("status", "unknown"),
                    log.get("result_count") if log.get("result_count") is not None else log.get("raw_window_count"),
                    log.get("searched_at", stamp), time_window, log.get("error"),
                ),
            )
        if not args.directed:
            conn.execute("DELETE FROM search_materials WHERE search_date=?", (search_day.isoformat(),))
            conn.execute("DELETE FROM editorial_material_dispositions WHERE search_date=?", (search_day.isoformat(),))
            conn.execute("DELETE FROM material_reviews WHERE search_date=?", (search_day.isoformat(),))
            conn.execute("DELETE FROM raw_search_materials WHERE search_date=?", (search_day.isoformat(),))
        raw_items = payload.get("raw_materials", payload.get("materials", []))
        raw_ids: dict[str, str] = {}
        for item in ([] if args.directed else raw_items):
            if material_source_name(item) == "巨潮资讯网":
                continue
            normalized_material_url = normalize_url(item.get("url"))
            if not normalized_material_url or not in_three_day_window(item.get("published_at"), search_day):
                continue
            result_id = str(item.get("result_id") or hashlib.sha256(normalized_material_url.encode("utf-8")).hexdigest()[:20])
            if normalized_material_url in raw_ids:
                continue
            raw_ids[normalized_material_url] = result_id
            conn.execute(
                """INSERT INTO raw_search_materials(result_id,search_date,query,channel,source_channel,title,summary_text,url,normalized_url,published_at,accessed_at,created_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                (result_id, search_day.isoformat(), item.get("query", ""), item.get("channel", "unknown"),
                 item.get("source_channel"), item.get("title", "未命名资料"), item.get("summary") or item.get("clue"),
                 item.get("url", ""), normalized_material_url, item.get("published_at"), item.get("accessed_at", stamp), stamp),
            )
        for review in ([] if args.directed else payload.get("material_reviews", [])):
            result_id = str(review.get("result_id") or "").strip()
            if result_id not in raw_ids.values():
                continue
            conn.execute(
                """INSERT INTO material_reviews(search_date,result_id,decision,industry,companies_json,source_channel,channel_category,grade,reason,screened_by,screened_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                (search_day.isoformat(), result_id, str(review.get("decision") or "").lower(), review.get("industry"),
                 json.dumps(review.get("companies", []), ensure_ascii=False),
                 review.get("source_channel"), review.get("channel_category"),
                 str(review.get("grade") or "").upper() or None, review.get("reason", ""),
                 review.get("screened_by", ""), review.get("screened_at", "")),
            )
        if not args.directed:
            include_ids = {
                str(review.get("result_id") or "").strip()
                for review in payload.get("material_reviews", [])
                if str(review.get("decision") or "").lower() == "include"
                and str(review.get("result_id") or "").strip() in raw_ids.values()
            }
            dispositions = payload.get("editorial_material_dispositions", [])
            disposition_ids: set[str] = set()
            for disposition in dispositions:
                result_id = str(disposition.get("result_id") or "").strip()
                decision = str(disposition.get("decision") or "").strip().lower()
                reason = str(disposition.get("reason") or "").strip()
                evaluated_by = str(disposition.get("evaluated_by") or "").strip()
                evaluated_at = str(disposition.get("evaluated_at") or "").strip()
                if result_id not in include_ids:
                    raise ValueError(f"editorial disposition references non-include result: {result_id}")
                if result_id in disposition_ids:
                    raise ValueError(f"duplicate editorial disposition: {result_id}")
                if decision not in {"promote", "drop"} or not reason or not evaluated_by or not evaluated_at:
                    raise ValueError(f"invalid editorial disposition: {result_id}")
                if getattr(args, "require_grouped_editorial_dispositions", False):
                    validate_grouped_disposition(disposition)
                disposition_ids.add(result_id)
                conn.execute(
                    """INSERT INTO editorial_material_dispositions(
                         search_date,result_id,decision,story_route,topic_id,candidate_group_id,
                         subject,event_type,event_key,report_period,hard_gate,confidence,
                         reason,evaluated_by,evaluated_at
                       ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        search_day.isoformat(), result_id, decision,
                        disposition.get("story_route"), disposition.get("topic_id"),
                        disposition.get("candidate_group_id"), disposition.get("subject"),
                        disposition.get("event_type"), disposition.get("event_key"),
                        disposition.get("report_period"), disposition.get("hard_gate"),
                        disposition.get("confidence"),
                        reason, evaluated_by, evaluated_at,
                    ),
                )
            if args.require_editorial_dispositions:
                missing = include_ids - disposition_ids
                if missing:
                    raise ValueError(
                        f"missing editorial dispositions for {len(missing)} include results"
                    )
        for normalized_material_url, item in ({} if args.directed else gate["items"]).items():
            result_id = str(item.get("result_id") or hashlib.sha256(normalized_material_url.encode("utf-8")).hexdigest()[:20])
            conn.execute(
                """INSERT INTO search_materials(result_id,search_date,query,channel,title,url,normalized_url,grade,published_at,accessed_at,clue,in_window,created_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (result_id, search_day.isoformat(), item.get("query", ""), item.get("channel", "unknown"), item.get("title", "未命名资料"), item.get("url", ""), normalized_material_url, str(item.get("grade", "C")).upper(), item.get("published_at"), item.get("accessed_at", stamp), item.get("clue"), 1, stamp),
            )
        for raw in topics:
            topic = dict(raw)
            if not topic.get("topic_id") or not topic.get("company") or not topic.get("latest_event") or not topic.get("suggested_title"):
                raise ValueError("topic_id, company, latest_event and suggested_title are required")
            scores, total = score_topic(topic)
            fingerprint = make_fingerprint(topic)
            dup_id, similarity = find_duplicate(conn, topic, fingerprint, args.similarity_threshold)
            old = conn.execute(
                "SELECT status, created_at, rejection_reason, dedupe_conclusion FROM topics WHERE topic_id=?",
                (topic["topic_id"],),
            ).fetchone()
            status = topic.get("status", "candidate")
            if status not in VALID_STATUSES:
                raise ValueError(f"invalid status for {topic['topic_id']}: {status}")
            decision_reason = outcome_decision_reason(topic, status)
            sources = topic.get("sources", [])
            topic_is_directed = args.directed or bool(topic.get("directed_assignment"))
            source_ok, source_reason = source_gate(
                sources, search_day, directed=topic_is_directed
            )
            if status in FINAL_STATUSES and (not gate["ready"] or not evidence_gate["ready"] or not source_ok):
                status = "needs_verification"
                reasons = [*gate["failures"], *evidence_gate["failures"]]
                if not source_ok:
                    reasons.append(source_reason)
                topic["rejection_reason"] = "；".join(reasons)
            vals = (
                topic["topic_id"], topic.get("discovered_date", run.get("search_date", "")), topic.get("event_date"), topic.get("first_reported_at"),
                topic.get("industry"), topic["company"], json.dumps(topic.get("company_aliases", []), ensure_ascii=False), topic.get("company_type"),
                topic.get("event_type"), topic["latest_event"], topic.get("key_numbers"), json.dumps(topic.get("contradictions", []), ensure_ascii=False),
                topic["suggested_title"], topic.get("increment"), topic.get("traffic_signal"), topic.get("interview_direction"), topic.get("wording_risk"),
                status, topic.get("grade"), topic.get("rejection_reason"), topic.get("editor_feedback"), topic.get("channel"), topic.get("article_url"), topic.get("published_date"),
                fingerprint, topic.get("semantic_summary") or "；".join([topic.get("latest_event", ""), *topic.get("contradictions", [])]),
                json.dumps(normalize_keywords(topic.get("keywords")), ensure_ascii=False), similarity, dup_id,
                topic.get("netease_finance_check", "not_checked"), topic.get("netease_hao_check", "not_checked"), topic.get("wechat_backend_check", "not_checked"),
                topic.get("new_facts"), topic.get("dedupe_conclusion"), topic.get("override_reason"),
                scores["timeliness"], scores["company"], scores["event"], scores["contradiction"], scores["traffic"], scores["extension"], scores["evidence"], total,
                json.dumps(topic.get("sections", []), ensure_ascii=False), old["created_at"] if old else stamp, stamp,
            )
            conn.execute("""
                INSERT INTO topics VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(topic_id) DO UPDATE SET
                  discovered_date=excluded.discovered_date,event_date=excluded.event_date,first_reported_at=excluded.first_reported_at,
                  industry=excluded.industry,company=excluded.company,company_aliases_json=excluded.company_aliases_json,company_type=excluded.company_type,
                  event_type=excluded.event_type,latest_event=excluded.latest_event,key_numbers=excluded.key_numbers,contradictions_json=excluded.contradictions_json,
                  suggested_title=excluded.suggested_title,increment_text=excluded.increment_text,traffic_signal=excluded.traffic_signal,
                  interview_direction=excluded.interview_direction,wording_risk=excluded.wording_risk,status=excluded.status,grade=excluded.grade,
                  rejection_reason=excluded.rejection_reason,editor_feedback=excluded.editor_feedback,channel_name=excluded.channel_name,
                  article_url=excluded.article_url,published_date=excluded.published_date,fingerprint=excluded.fingerprint,
                  semantic_summary=excluded.semantic_summary,keywords_json=excluded.keywords_json,similarity=excluded.similarity,
                  similar_topic_id=excluded.similar_topic_id,netease_finance_check=excluded.netease_finance_check,
                  netease_hao_check=excluded.netease_hao_check,wechat_backend_check=excluded.wechat_backend_check,new_facts=excluded.new_facts,
                  dedupe_conclusion=excluded.dedupe_conclusion,override_reason=excluded.override_reason,score_timeliness=excluded.score_timeliness,
                  score_company=excluded.score_company,score_event=excluded.score_event,score_contradiction=excluded.score_contradiction,
                  score_traffic=excluded.score_traffic,score_extension=excluded.score_extension,score_evidence=excluded.score_evidence,
                  score_total=excluded.score_total,sections_json=excluded.sections_json,updated_at=excluded.updated_at
            """, vals)
            conn.execute(
                """INSERT INTO topic_editorial(topic_id,article_type,article_class,article_class_label,writing_cycle,section_plan,story_route,selection_gate_json,quick_news_gate_json,five_question_answers_json,selection_reason,research_coverage_json,research_questions_json,core_question,thesis,main_number,news_trigger_json,outline_json,updated_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(topic_id) DO UPDATE SET article_type=excluded.article_type,article_class=excluded.article_class,
                     article_class_label=excluded.article_class_label,writing_cycle=excluded.writing_cycle,section_plan=excluded.section_plan,
                     story_route=excluded.story_route,selection_gate_json=excluded.selection_gate_json,quick_news_gate_json=excluded.quick_news_gate_json,
                     five_question_answers_json=excluded.five_question_answers_json,
                     selection_reason=excluded.selection_reason,research_coverage_json=excluded.research_coverage_json,research_questions_json=excluded.research_questions_json,
                     core_question=excluded.core_question,thesis=excluded.thesis,
                     main_number=excluded.main_number,news_trigger_json=excluded.news_trigger_json,
                     outline_json=excluded.outline_json,updated_at=excluded.updated_at""",
                (
                    topic["topic_id"], topic.get("article_type"), topic.get("article_class"),
                    topic.get("article_class_label"), topic.get("writing_cycle"), topic.get("section_plan"),
                    topic.get("story_route"),
                    json.dumps(topic.get("selection_gate", {}), ensure_ascii=False),
                    json.dumps(topic.get("quick_news_gate", {}), ensure_ascii=False),
                    json.dumps(topic.get("five_question_answers", []), ensure_ascii=False), topic.get("selection_reason"),
                    json.dumps(topic.get("research_coverage", []), ensure_ascii=False),
                    json.dumps(topic.get("research_questions", []), ensure_ascii=False),
                    topic.get("core_question"), topic.get("thesis"), topic.get("main_number"),
                    json.dumps(topic.get("news_trigger", []), ensure_ascii=False),
                    json.dumps(topic.get("outline", []), ensure_ascii=False), stamp,
                ),
            )
            old_reason = ""
            if old:
                old_reason = str(old["rejection_reason"] or old["dedupe_conclusion"] or "").strip()
            if not old or old["status"] != status or old_reason != decision_reason:
                conn.execute("INSERT INTO decisions(topic_id,old_status,new_status,reason,actor,decided_at) VALUES(?,?,?,?,?,?)",
                             (topic["topic_id"], old["status"] if old else None, status, decision_reason or None, args.actor, stamp))
            conn.execute("DELETE FROM topic_sources WHERE topic_id=?", (topic["topic_id"],))
            for idx, src in enumerate(sources, 1):
                source_id = src.get("source_id") or hashlib.sha256((src.get("url", "") + src.get("title", "")).encode("utf-8")).hexdigest()[:16]
                conn.execute("""
                    INSERT INTO sources(
                      source_id,name,source_type,grade,title,url,published_at,accessed_at,
                      supports,quote_text,document_no,cross_verified,directly_citable,
                      material_layers_json,source_role,source_use,relevance_note,period_label,is_current_trigger,created_at
                    ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(source_id) DO UPDATE SET name=excluded.name,source_type=excluded.source_type,grade=excluded.grade,title=excluded.title,
                    url=excluded.url,published_at=excluded.published_at,accessed_at=excluded.accessed_at,supports=excluded.supports,
                    quote_text=excluded.quote_text,document_no=excluded.document_no,cross_verified=excluded.cross_verified,directly_citable=excluded.directly_citable,
                    material_layers_json=excluded.material_layers_json,source_role=excluded.source_role,
                    source_use=excluded.source_use,relevance_note=excluded.relevance_note,
                    period_label=excluded.period_label,is_current_trigger=excluded.is_current_trigger
                """, (source_id, src.get("name", "未知来源"), src.get("type"), str(src.get("grade", "C")).upper(), src.get("title", "未命名原文"), src.get("url", ""),
                      src.get("published_at"), src.get("accessed_at", stamp), src.get("supports"), src.get("quote"), src.get("document_no"), bool(src.get("cross_verified")), src.get("directly_citable", True) is not False,
                      json.dumps(src.get("material_layers", []), ensure_ascii=False), src.get("source_role"), src.get("source_use"), src.get("relevance_note"),
                      src.get("period_label"), bool(src.get("is_current_trigger")), stamp))
                conn.execute("INSERT OR IGNORE INTO topic_sources(topic_id,source_id) VALUES(?,?)", (topic["topic_id"], source_id))
                src["source_id"] = source_id
            topic.update({"status": status, "fingerprint": fingerprint, "similarity": round(similarity, 4), "similar_topic_id": dup_id, "scores": scores, "score_total": total})
            normalized.append(topic)
    public_gate = {key: value for key, value in gate.items() if key != "items"}
    out = {
        "run": payload.get("run", {}), "search_gate": public_gate,
        "evidence_gate": evidence_gate,
        "searches": payload.get("searches", []),
        "raw_materials": payload.get("raw_materials", payload.get("materials", [])),
        "material_reviews": payload.get("material_reviews", []),
        "editorial_material_dispositions": payload.get("editorial_material_dispositions", []),
        "materials": list(gate["items"].values()), "topics": normalized,
        "candidate_audit": payload.get("candidate_audit", {}),
    }
    if args.output:
        Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        Path(args.output).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"topics": len(normalized), "final": sum(t["status"] in FINAL_STATUSES for t in normalized), "search_gate": public_gate, "db": str(Path(args.db).resolve())}, ensure_ascii=False))


def export_ledger(args: argparse.Namespace) -> None:
    conn = connect(Path(args.db))
    topic_rows = [dict(r) for r in conn.execute(
        """SELECT t.*,e.article_type,e.article_class,e.article_class_label,e.writing_cycle,e.section_plan,
                  e.story_route,e.selection_gate_json,e.quick_news_gate_json,e.five_question_answers_json,e.selection_reason,
                  e.research_coverage_json,e.research_questions_json,e.core_question,e.thesis,e.main_number,e.news_trigger_json,e.outline_json
           FROM topics t LEFT JOIN topic_editorial e ON e.topic_id=t.topic_id
           ORDER BY t.discovered_date DESC,t.score_total DESC,t.topic_id"""
    )]
    source_rows = [dict(r) for r in conn.execute("""
        SELECT ts.topic_id,s.* FROM topic_sources ts JOIN sources s ON s.source_id=ts.source_id
        ORDER BY ts.topic_id,s.grade,s.source_id
    """)]
    decisions = [dict(r) for r in conn.execute("SELECT * FROM decisions ORDER BY decision_id")]
    searches = [dict(r) for r in conn.execute("SELECT * FROM search_logs ORDER BY search_id")]
    materials = [dict(r) for r in conn.execute("SELECT * FROM search_materials ORDER BY search_date DESC, result_id")]
    dispositions = [dict(r) for r in conn.execute(
        "SELECT * FROM editorial_material_dispositions ORDER BY search_date DESC, result_id"
    )]
    payload = {"topics": topic_rows, "sources": source_rows, "decisions": decisions, "searches": searches, "materials": materials, "editorial_material_dispositions": dispositions, "exported_at": now_iso()}
    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    Path(args.output).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"topics": len(topic_rows), "sources": len(source_rows), "output": str(Path(args.output).resolve())}, ensure_ascii=False))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    init_p = sub.add_parser("init")
    init_p.add_argument("--db", required=True)
    ingest_p = sub.add_parser("ingest")
    ingest_p.add_argument("--db", required=True)
    ingest_p.add_argument("--input", required=True)
    ingest_p.add_argument("--output")
    ingest_p.add_argument("--similarity-threshold", type=float, default=0.72)
    ingest_p.add_argument("--actor", default="Codex")
    ingest_p.add_argument(
        "--directed", action="store_true",
        help="Ingest an editor-assigned topic without replacing daily search audit or applying batch quotas",
    )
    ingest_p.add_argument(
        "--require-editorial-dispositions", action="store_true",
        help="Legacy mode: require one editorial disposition for every DeepSeek include result",
    )
    ingest_p.add_argument(
        "--require-grouped-editorial-dispositions", action="store_true",
        help="Require DeepSeek group metadata, hard-gated drops, and Agent-linked promotes",
    )
    export_p = sub.add_parser("export")
    export_p.add_argument("--db", required=True)
    export_p.add_argument("--output", required=True)
    args = parser.parse_args()
    if args.command == "init":
        connect(Path(args.db)).close()
        print(str(Path(args.db).resolve()))
    elif args.command == "ingest":
        ingest(args)
    else:
        export_ledger(args)


if __name__ == "__main__":
    main()
