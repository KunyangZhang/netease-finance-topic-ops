#!/usr/bin/env python3
"""Review raw materials concurrently with an OpenAI-compatible DeepSeek API."""

from __future__ import annotations

import argparse
import concurrent.futures
import collections
import getpass
import json
import os
import random
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import requests

SHANGHAI = ZoneInfo("Asia/Shanghai")
ALLOWED_DECISIONS = {"include", "exclude"}
ALLOWED_GRADES = {"S", "A", "B", "C", "D", None, ""}
REVIEW_SCHEMA_VERSION = 3
EVENT_TYPES = {
    "earnings", "sales", "product_launch", "price_change", "channel_change",
    "store_change", "regulatory", "litigation", "governance", "financing",
    "m_and_a", "restructuring", "consumer_rights", "product_quality",
    "supply_chain", "strategy", "employment", "ipo", "capital_market",
    "industry_competition", "other",
}
DEFAULT_CONCURRENCY = 1000
SYSTEM_PROMPT = """你是财经新闻语义审核员。逐条直接阅读给定资料的标题、摘要、作者、来源和落地页信息，进行宽口径语义判断。禁止使用关键词命中、词典、正则或标题规则决定纳入与排除，也不要追求固定纳入比例。此阶段只判断资料是否值得进入编辑池，不做最终报送裁决：只要消费领域企业或品牌材料存在可核验的经营动作、数字变化、消费者影响、同行对比或事实反差，就优先include；不得因为事件看起来不够重大、分析深度暂时不足、企业知名度待编辑判断、已有历史报道或暂时只能做小稿而过早exclude。企业知名度、小众主体淘汰和最终报送数量由后续agent编辑判断。

纳入：食品、餐饮、酒水、饮料、美妆、日化、服装、消费医药、零售、消费汽车、消费电子和大众科技平台中，与企业经营、产品、渠道、价格、供应链、监管、诉讼、投融资、财务、品牌或消费者问题有关的资料。医药科研和健康内容只有在能形成消费企业、消费产品、监管或商业化选题时纳入。汽车、消费电子和大众科技平台不得因行业名称直接排除；纯工业制造、企业服务或只有专业技术圈层影响的公司资料排除。
排除：纯宏观、证券行情、房地产、旅游、个人健康科普、娱乐。排除项仍必须输出并说明具体语义原因。
医药补充：OTC药品、家用消费类医疗器械属于纳入范围，仅纯粹医学科研、个人健康科普排除。
科技补充：AI、消费电子、企业服务、制造科技等内容，只要能形成企业经营、产品、监管、商业化、供应链或行业格局选题即可纳入；仅有技术原理且没有企业或商业事件的内容排除。
主体限制：没有明确具体企业或品牌处于叙事中心的纯政策、宏观数据和行业泛论一律排除；政策只有在直接作用于具体企业经营事件时才可纳入。外国企业资料只有在中国区业务构成事件主线，且明确涉及中国市场经营、产品、渠道、供应链、监管、消费者或财务影响时才可纳入；只有全球总部动态、海外业务或全球财务数据而没有中国区关联的一律排除。
公司日常经营层面，类似高管变动等重大影响的也应纳入。

信源等级：S为原始法定或直接责任主体，包括公告、财报、监管文件、政府公报、裁判文书和公司正式声明；A为界面、澎湃、新京报、第一财经、每日经济新闻、央视财经等权威媒体的原创采写或可追溯专业数据；B为虎嗅、36氪、凤凰财经、新浪财经等商业媒体原创或可信研究；C为聚合、转载、评论、营销稿和摘要；D为投诉、社交帖子、热搜、论坛及匿名爆料。必须按具体页面和实际原始出处评级，不能仅按平台名评级。
虎嗅的is_original和source_label是页面来源元数据，可辅助判断是否原创，但不得单独决定include或exclude，也不得据此自动定级。

公司识别与事件归一化：每条记录必须输出companies数组，并额外输出用于后续确定性归组的subject、event_type、event_key、report_period。subject填写最适合作为消费选题核心主体的公司或品牌标准名称；event_type只能使用给定枚举；event_key使用简短、稳定、可跨来源匹配的中文事件名称，不写媒体标题或评价；report_period填写事件对应的报告期或发生期，无法确定时写unspecified。相同主体、事件和报告期必须尽量使用完全一致的字段。公司标准名不能靠关键词猜测；没有明确主体时subject为空。
事件类型枚举：earnings、sales、product_launch、price_change、channel_change、store_change、regulatory、litigation、governance、financing、m_and_a、restructuring、consumer_rights、product_quality、supply_chain、strategy、employment、ipo、capital_market、industry_competition、other。

只返回一个JSON对象，格式为 {\"reviews\":[...] }。每个输入result_id必须有且只有一条记录，不得增加陌生ID。每条记录包含：result_id、decision、industry、companies、subject、event_type、event_key、report_period、source_channel、channel_category、grade、reason。decision只能为include或exclude。include必须填写industry、companies、subject、event_type、event_key、report_period、实际source_channel、channel_category和S至D等级；exclude的companies、subject、event_key可为空，industry和grade可为null，但reason必须具体。不要输出Markdown。"""


def now_iso() -> str:
    return datetime.now(SHANGHAI).isoformat(timespec="seconds")


def chunks(items: list[dict[str, Any]], size: int) -> list[list[dict[str, Any]]]:
    return [items[index:index + size] for index in range(0, len(items), size)]


def atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", delete=False
    ) as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
        temporary = Path(handle.name)
    temporary.replace(path)


def safe_error(response: requests.Response) -> str:
    try:
        payload = response.json()
        message = str((payload.get("error") or {}).get("message") or "")
    except (ValueError, AttributeError):
        message = response.text
    return " ".join(message.replace("\n", " ").split())[:400]


def parse_reviews(content: str) -> list[dict[str, Any]]:
    text = content.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
    payload = json.loads(text)
    reviews = payload.get("reviews") if isinstance(payload, dict) else None
    if not isinstance(reviews, list):
        raise ValueError("response does not contain a reviews array")
    return reviews


def validate_batch(
    batch: list[dict[str, Any]], reviews: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    input_ids = [str(item.get("result_id") or "") for item in batch]
    output_ids = [str(item.get("result_id") or "") for item in reviews]
    if len(output_ids) != len(set(output_ids)):
        raise ValueError("duplicate result_id in response")
    if set(input_ids) != set(output_ids):
        missing = sorted(set(input_ids) - set(output_ids))
        unknown = sorted(set(output_ids) - set(input_ids))
        raise ValueError(f"ID mismatch: missing={len(missing)} unknown={len(unknown)}")
    by_id = {str(row["result_id"]): row for row in reviews}
    normalized: list[dict[str, Any]] = []
    for result_id in input_ids:
        row = by_id[result_id]
        decision = row.get("decision")
        grade = row.get("grade")
        if decision not in ALLOWED_DECISIONS:
            raise ValueError(f"invalid decision for {result_id}")
        if grade not in ALLOWED_GRADES:
            raise ValueError(f"invalid grade for {result_id}")
        if not str(row.get("reason") or "").strip():
            raise ValueError(f"missing reason for {result_id}")
        companies = row.get("companies")
        if not isinstance(companies, list):
            raise ValueError(f"missing companies array for {result_id}")
        companies = list(dict.fromkeys(
            str(company).strip() for company in companies if str(company).strip()
        ))
        companies_truncated = decision == "include" and len(companies) > 5
        if companies_truncated:
            companies = companies[:5]
        if decision == "exclude" and companies:
            raise ValueError(f"exclude record has companies for {result_id}")
        if decision == "include" and (
            not str(row.get("industry") or "").strip()
            or not str(row.get("source_channel") or "").strip()
            or not str(row.get("channel_category") or "").strip()
            or grade not in {"S", "A", "B", "C", "D"}
        ):
            raise ValueError(f"incomplete include record for {result_id}")
        subject = str(row.get("subject") or "").strip()
        event_type = str(row.get("event_type") or "").strip()
        event_key = str(row.get("event_key") or "").strip()
        report_period = str(row.get("report_period") or "").strip() or "unspecified"
        if decision == "include" and (
            event_type not in EVENT_TYPES or not event_key
        ):
            raise ValueError(f"incomplete grouping fields for {result_id}")
        normalized.append({
            "result_id": result_id,
            "decision": decision,
            "industry": row.get("industry") or None,
            "companies": companies,
            "companies_truncated": companies_truncated,
            "subject": subject,
            "event_type": event_type if event_type in EVENT_TYPES else None,
            "event_key": event_key or None,
            "report_period": report_period,
            "source_channel": row.get("source_channel") or None,
            "channel_category": row.get("channel_category") or None,
            "grade": grade or None,
            "reason": str(row.get("reason") or "").strip(),
        })
    return normalized


class Reviewer:
    def __init__(self, args: argparse.Namespace, api_key: str) -> None:
        self.args = args
        self.api_key = api_key
        self.lock = threading.Lock()
        self.request_count = 0
        self.retry_count = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.batch_metrics: list[dict[str, Any]] = []

    def request_batch(
        self, batch_id: int, batch: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        compact_items = [{
            "result_id": item.get("result_id"),
            "title": item.get("title"),
            "summary": item.get("summary"),
            "author": item.get("author"),
            "source_channel": item.get("source_channel"),
            "channel": item.get("channel"),
            "is_original": item.get("is_original"),
            "source_label": item.get("source_label"),
            "source_url": item.get("source_url"),
            "url": item.get("url"),
        } for item in batch]
        body = {
            "model": self.args.model,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": json.dumps(compact_items, ensure_ascii=False)},
            ],
            "temperature": 0,
            "thinking": {"type": "disabled"},
            "response_format": {"type": "json_object"},
            "max_tokens": self.args.max_tokens,
        }
        started = time.perf_counter()
        errors: list[str] = []
        for attempt in range(self.args.retries + 1):
            request_started = time.perf_counter()
            try:
                response = requests.post(
                    self.args.base_url.rstrip("/") + "/chat/completions",
                    headers={
                        "Authorization": f"Bearer {self.api_key}",
                        "Content-Type": "application/json",
                    },
                    json=body,
                    timeout=(15, self.args.timeout),
                )
                with self.lock:
                    self.request_count += 1
                if response.status_code >= 400:
                    error = f"HTTP {response.status_code}: {safe_error(response)}"
                    if response.status_code not in {408, 409, 429, 500, 502, 503, 504}:
                        raise RuntimeError(error)
                    raise requests.HTTPError(error)
                payload = response.json()
                content = str(payload["choices"][0]["message"]["content"])
                reviews = validate_batch(batch, parse_reviews(content))
                usage = payload.get("usage") or {}
                elapsed = round(time.perf_counter() - started, 3)
                metric = {
                    "batch_id": batch_id, "items": len(batch),
                    "attempts": attempt + 1, "duration_seconds": elapsed,
                    "last_request_seconds": round(time.perf_counter() - request_started, 3),
                    "prompt_tokens": int(usage.get("prompt_tokens") or 0),
                    "completion_tokens": int(usage.get("completion_tokens") or 0),
                }
                with self.lock:
                    self.retry_count += attempt
                    self.prompt_tokens += metric["prompt_tokens"]
                    self.completion_tokens += metric["completion_tokens"]
                    self.batch_metrics.append(metric)
                return reviews
            except (requests.RequestException, ValueError, KeyError, IndexError, TypeError) as exc:
                errors.append(str(exc)[:400])
                if attempt >= self.args.retries:
                    break
                time.sleep(min(20.0, (1.5 ** attempt) + random.random()))
            except RuntimeError:
                raise
        raise RuntimeError(
            f"batch {batch_id} failed after {self.args.retries + 1} attempts: {errors[-1] if errors else 'unknown error'}"
        )


def load_completed_reviews(
    paths: list[Path], items_by_id: dict[str, dict[str, Any]]
) -> tuple[dict[str, dict[str, Any]], list[str]]:
    completed: dict[str, dict[str, Any]] = {}
    loaded_from: list[str] = []
    for path in paths:
        if not path.is_file():
            continue
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or payload.get("schema_version") != REVIEW_SCHEMA_VERSION:
            continue
        rows = payload.get("reviews") if isinstance(payload, dict) else None
        if not isinstance(rows, list):
            continue
        usable = [row for row in rows if str(row.get("result_id") or "") in items_by_id]
        if not usable:
            continue
        ids = [str(row["result_id"]) for row in usable]
        if len(ids) != len(set(ids)):
            raise ValueError(f"duplicate result_id in resume file: {path}")
        normalized = validate_batch([items_by_id[result_id] for result_id in ids], usable)
        for row in normalized:
            original = next(item for item in usable if str(item["result_id"]) == row["result_id"])
            row["screened_by"] = original.get("screened_by") or "resume"
            row["screened_at"] = original.get("screened_at") or now_iso()
            completed[row["result_id"]] = row
        loaded_from.append(str(path))
    return completed, loaded_from


def run_batches(
    pending: list[dict[str, Any]], batch_size: int, reviewer: Reviewer,
    completed: dict[str, dict[str, Any]], checkpoint_path: Path,
    checkpoint_meta: dict[str, Any], batch_id_start: int,
) -> tuple[list[str], int]:
    failures: list[str] = []
    batches = chunks(pending, batch_size)
    with concurrent.futures.ThreadPoolExecutor(max_workers=reviewer.args.concurrency) as executor:
        futures = {
            executor.submit(reviewer.request_batch, batch_id_start + index, batch): batch
            for index, batch in enumerate(batches)
        }
        for future in concurrent.futures.as_completed(futures):
            batch = futures[future]
            try:
                rows = future.result()
                stamped_at = now_iso()
                for row in rows:
                    row["screened_by"] = reviewer.args.model
                    row["screened_at"] = stamped_at
                    completed[row["result_id"]] = row
                atomic_write_json(checkpoint_path, {
                    **checkpoint_meta,
                    "updated_at": stamped_at,
                    "reviews": sorted(completed.values(), key=lambda row: row["result_id"]),
                })
            except Exception as exc:
                ids = ",".join(str(item.get("result_id") or "") for item in batch)
                failures.append(f"{exc}; result_ids={ids}")
    return failures, batch_id_start + len(batches)


def execute_review(
    args: argparse.Namespace, api_key: str, items: list[dict[str, Any]]
) -> tuple[dict[str, Any], dict[str, Any]]:
    checkpoint_path = Path(args.checkpoint) if args.checkpoint else Path(f"{args.output}.checkpoint.json")
    items_by_id = {str(item["result_id"]): item for item in items}
    resume_paths = [] if args.no_resume else [
        checkpoint_path,
        Path(args.output),
        *(Path(path) for path in getattr(args, "resume_from", []) or []),
    ]
    completed, loaded_from = load_completed_reviews(resume_paths, items_by_id)
    started_at = now_iso()
    wall_started = time.perf_counter()
    reviewer = Reviewer(args, api_key)
    all_failures: list[dict[str, Any]] = []
    checkpoint_meta = {
        "schema_version": REVIEW_SCHEMA_VERSION,
        "model": args.model,
        "base_url": args.base_url,
        "input_count": len(items),
        "started_at": started_at,
    }
    next_batch_id = 1

    pending = [item for item in items if str(item["result_id"]) not in completed]
    failures, next_batch_id = run_batches(
        pending, args.batch_size, reviewer, completed, checkpoint_path,
        checkpoint_meta, next_batch_id,
    )
    if failures:
        all_failures.append({"round": 0, "batch_size": args.batch_size, "errors": failures})

    for repair_round in range(1, args.repair_rounds + 1):
        pending = [item for item in items if str(item["result_id"]) not in completed]
        if not pending:
            break
        repair_size = max(1, args.repair_batch_size // (2 ** (repair_round - 1)))
        failures, next_batch_id = run_batches(
            pending, repair_size, reviewer, completed, checkpoint_path,
            checkpoint_meta, next_batch_id,
        )
        if failures:
            all_failures.append({"round": repair_round, "batch_size": repair_size, "errors": failures})

    elapsed = round(time.perf_counter() - wall_started, 3)
    input_ids = [str(item["result_id"]) for item in items]
    missing = [result_id for result_id in input_ids if result_id not in completed]
    unknown = sorted(set(completed) - set(input_ids))
    ordered = [completed[result_id] for result_id in input_ids if result_id in completed]
    unresolved_failures = all_failures[-1]["errors"] if missing and all_failures else []
    reviewed_in_run = sum(metric["items"] for metric in reviewer.batch_metrics)
    audit = {
        "started_at": started_at, "completed_at": now_iso(),
        "duration_seconds": elapsed, "model": args.model,
        "base_url": args.base_url, "batch_size": args.batch_size,
        "repair_batch_size": args.repair_batch_size,
        "repair_rounds": args.repair_rounds,
        "concurrency": args.concurrency, "input_count": len(items),
        "resumed_count": len(ordered) - reviewed_in_run,
        "resumed_from": loaded_from,
        "output_count": len(ordered), "include_count": sum(row["decision"] == "include" for row in ordered),
        "exclude_count": sum(row["decision"] == "exclude" for row in ordered),
        "company_array_truncations": sum(bool(row.get("companies_truncated")) for row in ordered),
        "request_count": reviewer.request_count, "retry_count": reviewer.retry_count,
        "failed_batches": unresolved_failures, "failure_history": all_failures,
        "missing_ids": missing, "unknown_ids": unknown,
        "prompt_tokens": reviewer.prompt_tokens, "completion_tokens": reviewer.completion_tokens,
        "items_per_second": round(reviewed_in_run / elapsed, 3) if elapsed else None,
        "decision_method": "direct_model_semantic_review", "keyword_rules_used": False,
        "checkpoint": str(checkpoint_path),
        "batches": sorted(reviewer.batch_metrics, key=lambda row: row["batch_id"]),
    }
    counts = collections.Counter(
        company for row in ordered if row["decision"] == "include"
        for company in row.get("companies", [])
    )
    company_statistics = {
        "included_materials": sum(row["decision"] == "include" for row in ordered),
        "included_with_company": sum(
            row["decision"] == "include" and bool(row.get("companies")) for row in ordered
        ),
        "companies": [
            {"company": company, "source_count": count}
            for company, count in counts.most_common()
        ],
    }
    return {"schema_version": REVIEW_SCHEMA_VERSION, "reviews": ordered,
            "company_statistics": company_statistics}, audit


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--audit", required=True)
    parser.add_argument("--base-url", default="https://api.deepseek.com")
    parser.add_argument("--model", default="deepseek-v4-flash")
    parser.add_argument("--batch-size", type=int, default=15)
    parser.add_argument("--concurrency", type=int, default=DEFAULT_CONCURRENCY)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument("--retries", type=int, default=3)
    parser.add_argument("--max-tokens", type=int, default=6000)
    parser.add_argument("--prompt-api-key", action="store_true")
    parser.add_argument("--checkpoint", help="successful-batch checkpoint; defaults to OUTPUT.checkpoint.json")
    parser.add_argument(
        "--resume-from", action="append", default=[],
        help="additional prior review JSON to reuse by matching result_id; may be repeated",
    )
    parser.add_argument("--no-resume", action="store_true", help="ignore an existing checkpoint and output")
    parser.add_argument("--repair-batch-size", type=int, default=5)
    parser.add_argument("--repair-rounds", type=int, default=3)
    args = parser.parse_args()
    if args.model != "deepseek-v4-flash":
        parser.error("本生产链固定只允许 deepseek-v4-flash")

    if args.batch_size < 1 or args.concurrency < 1 or args.repair_batch_size < 1 or args.repair_rounds < 0:
        raise SystemExit("batch sizes and concurrency must be positive; repair rounds cannot be negative")

    payload = json.loads(Path(args.input).read_text(encoding="utf-8"))
    items = payload.get("raw_materials") if isinstance(payload, dict) else payload
    if not isinstance(items, list):
        raise SystemExit("input must be an array or contain raw_materials")
    items = sorted(items, key=lambda item: str(item.get("result_id") or ""))
    if args.limit:
        items = items[:args.limit]
    input_ids = [str(item.get("result_id") or "") for item in items]
    if not all(input_ids) or len(input_ids) != len(set(input_ids)):
        raise SystemExit("input result_id values must be present and unique")

    api_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    checkpoint_path = Path(args.checkpoint) if args.checkpoint else Path(f"{args.output}.checkpoint.json")
    existing, _ = load_completed_reviews(
        [] if args.no_resume else [
            checkpoint_path,
            Path(args.output),
            *(Path(path) for path in args.resume_from),
        ],
        {str(item["result_id"]): item for item in items},
    )
    if len(existing) < len(items):
        if not api_key and args.prompt_api_key:
            api_key = getpass.getpass("DeepSeek API key: ").strip()
        if not api_key:
            raise SystemExit("DEEPSEEK_API_KEY is not set and the resume data is incomplete")

    output_payload, audit = execute_review(args, api_key, items)
    output_path, audit_path = Path(args.output), Path(args.audit)
    atomic_write_json(output_path, output_payload)
    atomic_write_json(audit_path, audit)
    print(json.dumps({key: audit[key] for key in (
        "duration_seconds", "model", "input_count", "output_count",
        "include_count", "exclude_count", "request_count", "retry_count",
        "items_per_second", "prompt_tokens", "completion_tokens"
    )}, ensure_ascii=False))
    if audit["failed_batches"] or audit["missing_ids"] or audit["unknown_ids"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
