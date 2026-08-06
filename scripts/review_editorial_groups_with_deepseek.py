#!/usr/bin/env python3
"""Group DeepSeek-included materials, then triage the groups concurrently."""

from __future__ import annotations

import argparse
import concurrent.futures
import difflib
import hashlib
import json
import os
import random
import re
import tempfile
import threading
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Callable
from zoneinfo import ZoneInfo

import requests


SHANGHAI = ZoneInfo("Asia/Shanghai")
DEFAULT_CONCURRENCY = 10
SCHEMA_VERSION = 1
EVENT_TYPES = {
    "earnings", "sales", "product_launch", "price_change", "channel_change",
    "store_change", "regulatory", "litigation", "governance", "financing",
    "m_and_a", "restructuring", "consumer_rights", "product_quality",
    "supply_chain", "strategy", "employment", "ipo", "capital_market",
    "industry_competition", "other",
}
STORY_ROUTES = {"A_company", "B_industry_case", "C_newsflash", "D_drop"}
HARD_GATES = {
    "no_concrete_subject", "outside_consumer_scope", "foreign_without_china_link",
    "local_or_niche_subject", "pure_macro_or_policy", "no_substantive_consequence",
    "insufficient_verifiable_facts", "direct_veto", "non_news_content",
}
RULE_FILES = (
    "selection-value-gate.md",
    "article-classification.md",
    "editorial-rules.md",
    "topic-selection-guidance.md",
    "source-reliability.md",
    "editorial-working-prompt.md",
)

GROUPING_PROMPT = """你是网易财经消费行业资料归并编辑。输入资料已经通过DeepSeek宽口径include审核。
你只负责为每条资料标准化候选主体、事件类型、事件键和报告期，不执行价值淘汰，不输出promote/drop。

要求：
1. 每个result_id恰好输出一次，不得增加陌生ID。
2. subject填写最适合作为网易财经消费选题核心主体的公司或品牌标准名称。优先使用semantic_review.companies中的名称；多公司资料选择消费主线最明确的一个。确无具体主体时为空字符串。
3. event_type只能使用给定枚举。event_key使用简短、稳定、可跨来源匹配的中文事件名称，不写媒体标题，不加入评价。例如“2026年上半年业绩”“7月汽车销量”“卫生纸抽检不合格”“被国家邮政局立案调查”。
4. report_period填写事件直接对应的报告期或发生期，例如“2026Q2”“2026H1”“2026-07”“2026-08-05”；无法确定时写“unspecified”。不得把报道发布日期冒充财务报告期。
5. 同一主体、同一事件、同一报告期的不同媒体资料必须尽量使用完全一致的subject、event_type、event_key和report_period。
6. 不补造材料中没有的主体、事件和期间。

event_type枚举：earnings、sales、product_launch、price_change、channel_change、store_change、regulatory、litigation、governance、financing、m_and_a、restructuring、consumer_rights、product_quality、supply_chain、strategy、employment、ipo、capital_market、industry_competition、other。

只返回JSON对象：{"grouping":[...]}。每条固定字段为result_id、subject、event_type、event_key、report_period、reason。不要输出Markdown。"""

TRIAGE_INSTRUCTION = """你现在只执行上述原始规则中的“语义审核完成后的候选价值分流”。输入已按主体、事件和报告期组成候选资料组。必须综合组内全部资料判断，不能把同组资料拆成互不相关的单条新闻。

1. decision只能为promote或drop。A_company、B_industry_case、C_newsflash对应promote；D_drop对应drop。
2. Agent后续只复核promote，不再复核drop。因此只有命中明确硬门槛且置信度为high时才能drop；任何不确定、材料之间可能互补、主体知名度边界不清或C类可能成立的组，一律promote。
3. 严格执行原Agent规则。先判断A/B门槛，不满足必须继续判断C类，不能因为做不了深度稿就drop。C类不是普通公司动态兜底。“直接影响”必须由组内材料明确证明至少一项：消费者价格、产品可得性、安全或经济权益已经变化；营收、利润、现金流、销量、门店或用户等经营规模出现可准确报道的实际变化；监管、司法、召回、处罚或合同产生约束性后果；控制权、重大资产或已落地战略发生变化。知名公司、A/B级来源、明确日期、具体金额或“有新动作”本身均不等于直接影响。
4. 例行新品发布或模型上线、成立公司、高管任职、药品或项目申请受理、单纯回购复牌、单纯股价或IPO表现、未经确认的预测传闻，组内没有上述直接影响时，应以no_substantive_consequence或direct_veto高置信drop，不得以“可能影响经营”“适合快讯”“可进一步核实”为由promote，也不得标记成不确定。材料只是常规财报收入利润同比且没有可证实反差、重大转折或直接后果时同样不能自动进入C类。
5. 不得因为以前报道过、近三日没有新增事实、官网打不开、缺少S级原文或只能做C类而drop；真正重复留给后续网易查重。
6. B类必须是能够与同口径案例组成行业问题的有效案例；当前组尚未完成多案例组合时可promote为B，由Agent后续组合。
7. drop只允许一个最主要hard_gate：no_concrete_subject、outside_consumer_scope、foreign_without_china_link、local_or_niche_subject、pure_macro_or_policy、no_substantive_consequence、insufficient_verifiable_facts、direct_veto、non_news_content。
8. promote的hard_gate必须为空字符串。drop的confidence必须为high；只有组内已经出现具体经营、消费者、财务、治理、监管或供应链事实，但其影响关系确实存在边界时才属于“不确定并promote”。完全缺少直接影响不是不确定，而是高置信no_substantive_consequence。
9. reason必须具体说明该资料组的主体、事件、数字或影响如何满足路由，或明确命中了哪项硬门槛。禁止“价值不足”“证据链不完整”等通用理由。

只返回JSON对象：{"decisions":[...]}。每个输入candidate_group_id必须恰好出现一次。每条固定字段为candidate_group_id、decision、story_route、reason、hard_gate、confidence；confidence只能为high、medium、low。不要输出Markdown或分析过程。"""


def now_iso() -> str:
    return datetime.now(SHANGHAI).isoformat(timespec="seconds")


def atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", delete=False
    ) as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
        temporary = Path(handle.name)
    temporary.replace(path)


def parse_json_object(content: str, array_name: str) -> list[dict[str, Any]]:
    text = content.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
    payload = json.loads(text)
    rows = payload.get(array_name) if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise ValueError(f"response does not contain a {array_name} array")
    return rows


def normalize_key(value: Any) -> str:
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", str(value or "").lower())


def candidate_group_id(row: dict[str, Any]) -> str:
    explicit = str(row.get("candidate_group_id") or "").strip()
    if explicit:
        return explicit
    identity = "|".join(normalize_key(row.get(key)) for key in (
        "subject", "event_type", "event_key", "report_period"
    ))
    return "editorial-group-" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:16]


def compact_material(item: dict[str, Any]) -> dict[str, Any]:
    raw, review = item["raw"], item["review"]
    return {
        "result_id": item["result_id"],
        "title": raw.get("title"),
        "summary": raw.get("summary") or raw.get("clue"),
        "author": raw.get("author"),
        "published_at": raw.get("published_at"),
        "source_channel": raw.get("source_channel"),
        "channel": raw.get("channel"),
        "url": raw.get("url"),
        "semantic_review": {
            key: review.get(key) for key in (
                "industry", "companies", "source_channel", "channel_category", "grade", "reason"
            )
        },
    }


def validate_ids(expected: list[str], rows: list[dict[str, Any]], field: str) -> dict[str, dict[str, Any]]:
    actual = [str(row.get(field) or "") for row in rows]
    if len(actual) != len(set(actual)):
        raise ValueError(f"duplicate {field} in response")
    if set(expected) != set(actual):
        missing = set(expected) - set(actual)
        unknown = set(actual) - set(expected)
        raise ValueError(f"{field} mismatch: missing={len(missing)} unknown={len(unknown)}")
    return {str(row[field]): row for row in rows}


def validate_grouping(batch: list[dict[str, Any]], content: str) -> list[dict[str, Any]]:
    rows = parse_json_object(content, "grouping")
    expected = [item["result_id"] for item in batch]
    by_id = validate_ids(expected, rows, "result_id")
    normalized = []
    for result_id in expected:
        row = by_id[result_id]
        event_type = str(row.get("event_type") or "")
        event_key = str(row.get("event_key") or "").strip()
        period = str(row.get("report_period") or "").strip()
        reason = str(row.get("reason") or "").strip()
        if event_type not in EVENT_TYPES or not event_key or not period or not reason:
            raise ValueError(f"incomplete grouping for {result_id}")
        normalized.append({
            "result_id": result_id,
            "subject": str(row.get("subject") or "").strip(),
            "event_type": event_type,
            "event_key": event_key,
            "report_period": period,
            "grouping_reason": reason,
        })
    return normalized


def validate_decisions(batch: list[dict[str, Any]], content: str) -> list[dict[str, Any]]:
    rows = parse_json_object(content, "decisions")
    expected = [group["candidate_group_id"] for group in batch]
    by_id = validate_ids(expected, rows, "candidate_group_id")
    normalized = []
    for group_id in expected:
        row = by_id[group_id]
        decision = str(row.get("decision") or "")
        route = str(row.get("story_route") or "")
        reason = str(row.get("reason") or "").strip()
        hard_gate = str(row.get("hard_gate") or "").strip()
        confidence = str(row.get("confidence") or "")
        if decision not in {"promote", "drop"} or route not in STORY_ROUTES or not reason:
            raise ValueError(f"invalid decision for {group_id}")
        if (decision == "promote") != (route != "D_drop"):
            raise ValueError(f"decision and route conflict for {group_id}")
        if confidence not in {"high", "medium", "low"}:
            raise ValueError(f"invalid confidence for {group_id}")
        if decision == "drop":
            if hard_gate not in HARD_GATES or confidence != "high":
                raise ValueError(f"drop is not a high-confidence hard gate for {group_id}")
        elif hard_gate:
            raise ValueError(f"promote contains a hard gate for {group_id}")
        normalized.append({
            "candidate_group_id": group_id,
            "decision": decision,
            "story_route": route,
            "reason": reason,
            "hard_gate": hard_gate,
            "confidence": confidence,
        })
    return normalized


class BatchValidationError(RuntimeError):
    """The model response cannot satisfy the batch contract; splitting may help."""


class BatchTransportError(RuntimeError):
    """The request failed at the network/provider layer; never split the payload."""


class NonRetryableApiError(BatchTransportError):
    """The provider rejected the request permanently (for example HTTP 402)."""


class ApiClient:
    def __init__(self, args: argparse.Namespace, api_key: str) -> None:
        self.args = args
        self.api_key = api_key
        self.lock = threading.Lock()
        self.metrics: list[dict[str, Any]] = []
        self.request_counts: Counter[str] = Counter()
        self.retry_counts: Counter[str] = Counter()
        self.failure_history: list[dict[str, Any]] = []

    def request(
        self, phase: str, batch_id: int, system_prompt: str, payload: list[dict[str, Any]],
        validator: Callable[[list[dict[str, Any]], str], list[dict[str, Any]]],
    ) -> list[dict[str, Any]]:
        body = {
            "model": self.args.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
            ],
            "temperature": 0,
            "thinking": {"type": "disabled"},
            "response_format": {"type": "json_object"},
            "max_tokens": self.args.max_tokens,
        }
        started = time.perf_counter()
        errors = []
        last_error: Exception | None = None
        for attempt in range(self.args.retries + 1):
            try:
                with self.lock:
                    self.request_counts[phase] += 1
                    if attempt:
                        self.retry_counts[phase] += 1
                response = requests.post(
                    self.args.base_url.rstrip("/") + "/chat/completions",
                    headers={
                        "Authorization": f"Bearer {self.api_key}",
                        "Content-Type": "application/json",
                    },
                    json=body,
                    timeout=(15, self.args.timeout),
                )
                if response.status_code >= 400:
                    status = response.status_code
                    message = f"HTTP {status}: {response.text[:300]}"
                    if status in {408, 409, 425, 429} or status >= 500:
                        raise BatchTransportError(message)
                    raise NonRetryableApiError(message)
                result = response.json()
                try:
                    rows = validator(payload, str(result["choices"][0]["message"]["content"]))
                except (ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
                    raise BatchValidationError(str(exc)) from exc
                usage = result.get("usage") or {}
                metric = {
                    "phase": phase, "batch_id": batch_id, "items": len(payload),
                    "attempts": attempt + 1,
                    "duration_seconds": round(time.perf_counter() - started, 3),
                    "prompt_tokens": int(usage.get("prompt_tokens") or 0),
                    "completion_tokens": int(usage.get("completion_tokens") or 0),
                }
                with self.lock:
                    self.metrics.append(metric)
                return rows
            except NonRetryableApiError:
                raise
            except BatchValidationError as exc:
                last_error = exc
                errors.append(str(exc)[:500])
                if attempt >= self.args.retries:
                    break
                time.sleep(min(20.0, 1.5 ** attempt + random.random()))
            except Exception as exc:
                last_error = exc
                errors.append(str(exc)[:500])
                if attempt >= self.args.retries:
                    break
                time.sleep(min(20.0, 1.5 ** attempt + random.random()))
        with self.lock:
            self.failure_history.append({
                "phase": phase,
                "batch_id": batch_id,
                "items": len(payload),
                "attempts": self.args.retries + 1,
                "last_error": errors[-1] if errors else "unknown error",
            })
        error_type = BatchValidationError if isinstance(last_error, BatchValidationError) else BatchTransportError
        raise error_type(
            f"{phase} batch {batch_id} failed after {self.args.retries + 1} attempts: "
            f"{errors[-1] if errors else 'unknown error'}"
        )


def run_phase(
    *, phase: str, items: list[dict[str, Any]], batch_size: int, client: ApiClient,
    system_prompt: str, validator: Callable[[list[dict[str, Any]], str], list[dict[str, Any]]],
    checkpoint: Path, id_field: str,
) -> list[dict[str, Any]]:
    completed: dict[str, dict[str, Any]] = {}
    expected_ids = [str(item[id_field]) for item in items]
    signature = hashlib.sha256(json.dumps({
        "model": client.args.model,
        "system_prompt": system_prompt,
        "ids": expected_ids,
    }, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
    if checkpoint.is_file():
        prior = json.loads(checkpoint.read_text(encoding="utf-8"))
        if prior.get("signature") == signature:
            completed = {
                str(row[id_field]): row for row in prior.get("items", [])
                if str(row.get(id_field) or "") in set(expected_ids)
            }
    pending = [item for item in items if str(item[id_field]) not in completed]
    batches = [pending[index:index + batch_size] for index in range(0, len(pending), batch_size)]
    checkpoint_lock = threading.Lock()

    def execute_with_split(batch_id: int, batch: list[dict[str, Any]]) -> list[dict[str, Any]]:
        try:
            return client.request(phase, batch_id, system_prompt, batch, validator)
        except BatchValidationError:
            if len(batch) == 1:
                raise
            midpoint = len(batch) // 2
            return (
                execute_with_split(batch_id * 1000 + 1, batch[:midpoint])
                + execute_with_split(batch_id * 1000 + 2, batch[midpoint:])
            )

    with concurrent.futures.ThreadPoolExecutor(max_workers=client.args.concurrency) as executor:
        futures = {
            executor.submit(execute_with_split, index + 1, batch): batch
            for index, batch in enumerate(batches)
        }
        for future in concurrent.futures.as_completed(futures):
            rows = future.result()
            with checkpoint_lock:
                for row in rows:
                    completed[str(row[id_field])] = row
                atomic_write_json(checkpoint, {
                    "schema_version": SCHEMA_VERSION,
                    "phase": phase,
                    "signature": signature,
                    "updated_at": now_iso(),
                    "items": sorted(completed.values(), key=lambda row: str(row[id_field])),
                })
    missing = [item_id for item_id in expected_ids if item_id not in completed]
    if missing:
        raise RuntimeError(f"{phase} is missing {len(missing)} items")
    return [completed[item_id] for item_id in expected_ids]


def load_inputs(args: argparse.Namespace) -> list[dict[str, Any]]:
    raw_payload = json.loads(Path(args.raw_input).read_text(encoding="utf-8"))
    review_payload = json.loads(Path(args.review_input).read_text(encoding="utf-8"))
    raw_rows = raw_payload.get("raw_materials") if isinstance(raw_payload, dict) else raw_payload
    review_rows = review_payload.get("reviews") if isinstance(review_payload, dict) else review_payload
    if not isinstance(raw_rows, list) or not isinstance(review_rows, list):
        raise ValueError("raw input and review input must contain arrays")
    raw_by_id = {str(row.get("result_id") or ""): row for row in raw_rows}
    included = [row for row in review_rows if row.get("decision") == "include"]
    items = []
    for review in included:
        result_id = str(review.get("result_id") or "")
        if not result_id or result_id not in raw_by_id:
            raise ValueError(f"include review has no raw material: {result_id}")
        items.append({"result_id": result_id, "raw": raw_by_id[result_id], "review": review})
    items.sort(key=lambda item: item["result_id"])
    if len({item["result_id"] for item in items}) != len(items):
        raise ValueError("duplicate include result_id")
    return items


def build_groups(items: list[dict[str, Any]], grouping: list[dict[str, Any]]) -> list[dict[str, Any]]:
    item_by_id = {item["result_id"]: item for item in items}
    grouped: dict[str, dict[str, Any]] = {}
    for row in grouping:
        group_id = candidate_group_id(row)
        group = grouped.setdefault(group_id, {
            "candidate_group_id": group_id,
            "subject": row["subject"],
            "event_type": row["event_type"],
            "event_key": row["event_key"],
            "report_period": row["report_period"],
            "materials": [],
        })
        group["materials"].append(compact_material(item_by_id[row["result_id"]]))
    groups = sorted(grouped.values(), key=lambda group: group["candidate_group_id"])
    oversized = [group for group in groups if len(group["materials"]) > 50]
    if oversized:
        raise ValueError(f"candidate group exceeds 50 materials: {oversized[0]['candidate_group_id']}")
    return groups


def build_grouping_from_semantic_reviews(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Use fields emitted by the first semantic pass; no second per-material API call."""
    rows = []
    for item in items:
        review = item["review"]
        subject = str(review.get("subject") or "").strip()
        event_type = str(review.get("event_type") or "").strip()
        event_key = str(review.get("event_key") or "").strip()
        report_period = str(review.get("report_period") or "").strip() or "unspecified"
        if event_type not in EVENT_TYPES or not event_key:
            raise ValueError(f"semantic review lacks grouping fields: {item['result_id']}")
        rows.append({
            "result_id": item["result_id"],
            "subject": subject,
            "event_type": event_type,
            "event_key": event_key,
            "report_period": report_period,
            "reason": "由第一次DeepSeek语义审核同步输出，Python确定性归组",
        })
    buckets: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        key = (normalize_key(row["subject"]), row["event_type"], normalize_key(row["report_period"]))
        buckets[key].append(row)

    for bucket in buckets.values():
        representatives: list[dict[str, Any]] = []
        for row in sorted(bucket, key=lambda value: (normalize_key(value["event_key"]), value["result_id"])):
            event_key = normalize_key(row["event_key"])
            subject_key = normalize_key(row["subject"])
            if subject_key and event_key.startswith(subject_key):
                event_key = event_key[len(subject_key):]
            event_key = re.sub(r"服务责任", "责任", event_key)
            event_key = re.sub(r"(归属|讨论|情况|问题|事件)$", "", event_key)
            representative = next((candidate for candidate in representatives if difflib.SequenceMatcher(
                None, event_key, candidate["similarity_key"], autojunk=False
                ).ratio() >= 0.75), None)
            if representative is None:
                representative = {
                    "similarity_key": event_key,
                    "candidate_group_id": candidate_group_id(row),
                }
                representatives.append(representative)
            row["candidate_group_id"] = representative["candidate_group_id"]
    return rows


def editorial_prompt(root: Path, topic_samples: str) -> str:
    documents = []
    for name in RULE_FILES:
        path = root / "references" / name
        documents.append(f'<rule-file name="{name}">\n{path.read_text(encoding="utf-8")}\n</rule-file>')
    if topic_samples:
        sample_path = Path(topic_samples)
        if sample_path.is_file():
            documents.append(
                '<approved-topic-samples learning-boundary="只学习判断方式，不复制事实">\n'
                + sample_path.read_text(encoding="utf-8")
                + "\n</approved-topic-samples>"
            )
    return (
        "你是网易财经消费行业资深选题编辑。以下是此前Agent价值判断实际使用的原始规则文件，"
        "内容与优先级保持不变，不得另设标准。\n\n"
        + "\n\n".join(documents)
        + "\n\n<current-task>\n" + TRIAGE_INSTRUCTION + "\n</current-task>"
    )


def make_dispositions(
    grouping: list[dict[str, Any]], decisions: list[dict[str, Any]], model: str
) -> list[dict[str, Any]]:
    decision_by_id = {row["candidate_group_id"]: row for row in decisions}
    dispositions = []
    stamped_at = now_iso()
    for row in grouping:
        group_id = candidate_group_id(row)
        decision = decision_by_id[group_id]
        dispositions.append({
            "result_id": row["result_id"],
            "decision": decision["decision"],
            "story_route": decision["story_route"],
            "topic_id": None,
            "candidate_group_id": group_id,
            "subject": row["subject"],
            "event_type": row["event_type"],
            "event_key": row["event_key"],
            "report_period": row["report_period"],
            "hard_gate": decision["hard_gate"],
            "confidence": decision["confidence"],
            "reason": decision["reason"],
            "evaluated_by": model,
            "evaluated_at": stamped_at,
        })
    return dispositions


def phase_audit(
    phase: str, started_at: str, elapsed: float, client: ApiClient,
    input_count: int, output_count: int,
) -> dict[str, Any]:
    metrics = [metric for metric in client.metrics if metric["phase"] == phase]
    return {
        "schema_version": SCHEMA_VERSION,
        "phase": phase,
        "started_at": started_at,
        "completed_at": now_iso(),
        "duration_seconds": round(elapsed, 3),
        "model": client.args.model,
        "input_count": input_count,
        "output_count": output_count,
        "request_count": client.request_counts[phase],
        "retry_count": client.retry_counts[phase],
        "prompt_tokens": sum(metric["prompt_tokens"] for metric in metrics),
        "completion_tokens": sum(metric["completion_tokens"] for metric in metrics),
        "failure_history": [
            item for item in client.failure_history if item["phase"] == phase
        ],
        "batches": sorted(metrics, key=lambda metric: metric["batch_id"]),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw-input", required=True)
    parser.add_argument("--review-input", required=True)
    parser.add_argument("--groups-output", required=True)
    parser.add_argument("--grouping-audit", required=True)
    parser.add_argument("--dispositions-output", required=True)
    parser.add_argument("--disposition-audit", required=True)
    parser.add_argument("--topic-samples", default="")
    parser.add_argument("--base-url", default="https://api.deepseek.com")
    parser.add_argument("--model", default="deepseek-v4-flash")
    parser.add_argument("--grouping-batch-size", type=int, default=15)
    parser.add_argument("--decision-batch-size", type=int, default=6)
    parser.add_argument("--concurrency", type=int, default=DEFAULT_CONCURRENCY)
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument("--retries", type=int, default=3)
    parser.add_argument("--max-tokens", type=int, default=6000)
    parser.add_argument("--no-resume", action="store_true")
    args = parser.parse_args()
    if args.model != "deepseek-v4-flash":
        parser.error("本生产链固定只允许 deepseek-v4-flash")
    if min(args.grouping_batch_size, args.decision_batch_size, args.concurrency) < 1:
        raise SystemExit("batch sizes and concurrency must be positive")
    api_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not api_key:
        raise SystemExit("DEEPSEEK_API_KEY is not set")

    items = load_inputs(args)
    client = ApiClient(args, api_key)
    groups_path = Path(args.groups_output)
    grouping_checkpoint = Path(f"{groups_path}.checkpoint.json")
    disposition_path = Path(args.dispositions_output)
    decision_checkpoint = Path(f"{disposition_path}.checkpoint.json")
    if args.no_resume:
        grouping_checkpoint.unlink(missing_ok=True)
        decision_checkpoint.unlink(missing_ok=True)

    grouping_started = now_iso()
    wall = time.perf_counter()
    grouping = build_grouping_from_semantic_reviews(items)
    grouping_elapsed = time.perf_counter() - wall
    groups = build_groups(items, grouping)
    atomic_write_json(groups_path, {
        "schema_version": SCHEMA_VERSION,
        "run_date": Path(args.raw_input).parent.name,
        "included_materials": len(items),
        "candidate_groups": groups,
        "material_grouping": grouping,
    })
    grouping_audit = phase_audit(
        "grouping_deterministic", grouping_started, grouping_elapsed, client, len(items), len(grouping)
    )
    grouping_audit.update({
        "model": "none",
        "request_count": 0,
        "retry_count": 0,
        "method": "fields_from_first_semantic_review_then_python_grouping",
    })
    atomic_write_json(Path(args.grouping_audit), grouping_audit)

    decision_started = now_iso()
    wall = time.perf_counter()
    prompt = editorial_prompt(Path(__file__).resolve().parent.parent, args.topic_samples)
    decisions = run_phase(
        phase="editorial_triage", items=groups, batch_size=args.decision_batch_size,
        client=client, system_prompt=prompt, validator=validate_decisions,
        checkpoint=decision_checkpoint, id_field="candidate_group_id",
    )
    decision_elapsed = time.perf_counter() - wall
    dispositions = make_dispositions(grouping, decisions, args.model)
    atomic_write_json(disposition_path, {
        "schema_version": SCHEMA_VERSION,
        "run_date": Path(args.raw_input).parent.name,
        "candidate_groups": groups,
        "group_decisions": decisions,
        "editorial_material_dispositions": dispositions,
        "summary": {
            "included_materials": len(items),
            "candidate_groups": len(groups),
            "promote_groups": sum(row["decision"] == "promote" for row in decisions),
            "drop_groups": sum(row["decision"] == "drop" for row in decisions),
            "promote_materials": sum(row["decision"] == "promote" for row in dispositions),
            "drop_materials": sum(row["decision"] == "drop" for row in dispositions),
            "routes": dict(Counter(row["story_route"] for row in decisions)),
            "hard_gates": dict(Counter(row["hard_gate"] for row in decisions if row["hard_gate"])),
        },
    })
    disposition_audit = phase_audit(
        "editorial_triage", decision_started, decision_elapsed, client, len(groups), len(decisions)
    )
    disposition_audit.update({
        "included_materials": len(items),
        "candidate_groups": len(groups),
        "all_drop_decisions_are_high_confidence_hard_gates": all(
            row["decision"] != "drop"
            or (row["confidence"] == "high" and row["hard_gate"] in HARD_GATES)
            for row in decisions
        ),
        "agent_review_scope": "promote_groups_only",
        "rule_files": list(RULE_FILES),
    })
    atomic_write_json(Path(args.disposition_audit), disposition_audit)
    print(json.dumps({
        "included_materials": len(items),
        "candidate_groups": len(groups),
        "grouping_seconds": round(grouping_elapsed, 3),
        "triage_seconds": round(decision_elapsed, 3),
        "promote_groups": sum(row["decision"] == "promote" for row in decisions),
        "drop_groups": sum(row["decision"] == "drop" for row in decisions),
        "promote_materials": sum(row["decision"] == "promote" for row in dispositions),
        "drop_materials": sum(row["decision"] == "drop" for row in dispositions),
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
