#!/usr/bin/env python3
"""Run the post-generation editorial quality loop against DeepSeek.

The script deliberately separates the first DeepSeek rewrite from the Codex
review.  It never changes topic status, retained source records, source IDs, or
audited numbers. Sources not used by the revised mainline may be omitted from
the final report while remaining intact in the ledger.
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import re
import time
from pathlib import Path
from typing import Any

import requests
from docx import Document

EDITABLE_FIELDS = {
    "suggested_title", "core_question", "thesis", "main_number", "contradictions", "news_trigger",
    "sections", "outline", "increment", "interview_direction",
}
FORBIDDEN_CONTRADICTIONS = {
    "现有资料能证明事件和直接后果，但仍需拆分形成机制与持续性",
    "官方文件中的程序状态不能提前写成最终结论",
}
NUMBER = re.compile(r"\d+(?:\.\d+)?%?\s*(?:万|亿|亿元|万元|万人|万家|万件|万股|亿元)?")


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def read_docx(path: Path) -> str:
    return "\n".join(p.text.strip() for p in Document(str(path)).paragraphs if p.text.strip())


def read_draft(args: argparse.Namespace) -> str:
    if args.draft_markdown:
        return Path(args.draft_markdown).read_text(encoding="utf-8")
    if args.draft_docx:
        return read_docx(Path(args.draft_docx))
    raise ValueError("one of --draft-markdown or --draft-docx is required")


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def text_len(value: str) -> int:
    return len(re.sub(r"\s+", "", value))


def numbers(text: str) -> set[str]:
    return {m.group(0).replace(" ", "") for m in NUMBER.finditer(text)}


def topic_fact_texts(topic: dict[str, Any]) -> list[str]:
    values: list[str] = []
    for item in topic.get("news_trigger") or []:
        if isinstance(item, dict):
            values.append(str(item.get("text") or ""))
    for section in topic.get("sections") or []:
        for point in section.get("points") or []:
            for fact in point.get("facts") or []:
                if isinstance(fact, dict):
                    values.append(str(fact.get("data") or ""))
    return values


def validate_revision(original: dict[str, Any], revised: dict[str, Any]) -> None:
    if str(revised.get("topic_id")) != str(original.get("topic_id")):
        raise ValueError("topic_id changed")
    source_ids = {str(s.get("source_id")) for s in original.get("sources", [])}
    original_numbers = numbers(" ".join(topic_fact_texts(original)))
    original_numbers.update(numbers(json.dumps(original, ensure_ascii=False)))
    revised_numbers = numbers(json.dumps(revised, ensure_ascii=False))
    unknown = sorted(revised_numbers - original_numbers)
    if unknown:
        raise ValueError(f"new numeric claims are not present in audited input: {unknown}")
    title = str(revised.get("suggested_title") or "").strip()
    if not title or text_len(title) > 60:
        raise ValueError("suggested_title is empty or too long")
    contradictions = revised.get("contradictions")
    if not isinstance(contradictions, list) or not contradictions:
        raise ValueError("contradictions must contain at least one topic-specific tension")
    normalized_contradictions = []
    for contradiction in contradictions:
        value = str(contradiction or "").strip()
        if not value:
            raise ValueError("contradictions cannot contain empty values")
        if value in FORBIDDEN_CONTRADICTIONS:
            raise ValueError(f"generic contradiction template is forbidden: {value}")
        normalized_contradictions.append(re.sub(r"\s+", "", value))
    if len(normalized_contradictions) != len(set(normalized_contradictions)):
        raise ValueError("contradictions must be distinct within a topic")
    triggers = revised.get("news_trigger") or []
    if not isinstance(triggers, list) or not triggers:
        raise ValueError("news_trigger must contain at least one paragraph")
    for trigger in triggers:
        if not isinstance(trigger, dict) or not str(trigger.get("text") or "").strip():
            raise ValueError("each news_trigger must be an object with text")
        if text_len(str(trigger["text"])) > 150:
            raise ValueError("news_trigger paragraph exceeds 150 characters")
        if not set(map(str, trigger.get("source_ids") or [])).issubset(source_ids):
            raise ValueError("news_trigger references an unknown source_id")
    sections = revised.get("sections") or []
    if not isinstance(sections, list) or not sections:
        raise ValueError("sections must contain at least one section")
    fact_count = 0
    used_source_ids = set()
    for trigger in triggers:
        used_source_ids.update(map(str, trigger.get("source_ids") or []))
    for section in sections:
        if not str(section.get("title") or "").strip():
            raise ValueError("section title is empty")
        for point in section.get("points") or []:
            point_source_ids = set(map(str, point.get("source_ids") or []))
            if not point_source_ids.issubset(source_ids):
                unknown = sorted(point_source_ids - source_ids)
                raise ValueError(
                    f"section point references unknown source_id(s): {unknown}; "
                    f"allowed source_ids={sorted(source_ids)}"
                )
            used_source_ids.update(point_source_ids)
            for fact in point.get("facts") or []:
                if not isinstance(fact, dict):
                    raise ValueError("fact must be an object")
                label = str(fact.get("conclusion") or "").strip()
                data = str(fact.get("data") or "").strip()
                if not label:
                    raise ValueError("fact conclusion is empty")
                if not data or text_len(f"{label}：{data}") > 150:
                    raise ValueError("fact paragraph is empty or exceeds 150 characters")
                if not set(map(str, fact.get("source_ids") or [])).issubset(source_ids):
                    unknown = sorted(set(map(str, fact.get("source_ids") or [])) - source_ids)
                    raise ValueError(f"fact references unknown source_id(s): {unknown}")
                fact_count += 1
    if fact_count < 2:
        raise ValueError("revision must retain multiple short fact paragraphs")
    if not used_source_ids:
        raise ValueError("revision must use at least one audited source")
    for item in revised.get("outline") or []:
        if text_len(str(item)) > 150:
            raise ValueError("outline paragraph exceeds 150 characters")


def build_topic(original: dict[str, Any], revised: dict[str, Any]) -> dict[str, Any]:
    if "contradictions" not in revised:
        raise ValueError("DeepSeek revision must explicitly rewrite contradictions")
    result = copy.deepcopy(original)
    for key in EDITABLE_FIELDS:
        if key in revised:
            result[key] = revised[key]
    allowed_source_ids = {str(source.get("source_id")) for source in original.get("sources", [])}
    for trigger in result.get("news_trigger") or []:
        if isinstance(trigger, dict):
            trigger["source_ids"] = [
                str(value) for value in trigger.get("source_ids") or []
                if str(value) in allowed_source_ids
            ]
    for section in result.get("sections") or []:
        for point in section.get("points") or []:
            point["source_ids"] = [
                str(value) for value in point.get("source_ids") or []
                if str(value) in allowed_source_ids
            ]
            for fact in point.get("facts") or []:
                if isinstance(fact, dict) and "source_ids" in fact:
                    fact["source_ids"] = [
                        str(value) for value in fact.get("source_ids") or []
                        if str(value) in allowed_source_ids
                    ]
    used_source_ids = {
        str(source_id)
        for trigger in result.get("news_trigger") or [] if isinstance(trigger, dict)
        for source_id in trigger.get("source_ids") or []
    }
    used_source_ids.update(
        str(source_id)
        for section in result.get("sections") or []
        for point in section.get("points") or []
        for source_id in point.get("source_ids") or []
    )
    for section in result.get("sections") or []:
        for point in section.get("points") or []:
            fact_source_ids = {
                str(source_id)
                for fact in point.get("facts") or [] if isinstance(fact, dict)
                for source_id in fact.get("source_ids") or []
            }
            point["source_ids"] = list(dict.fromkeys([
                *(str(value) for value in point.get("source_ids") or []),
                *sorted(fact_source_ids),
            ]))
            used_source_ids.update(fact_source_ids)
    if not used_source_ids and original.get("sources"):
        preferred = next(
            (source for source in original["sources"] if source.get("is_current_trigger")),
            original["sources"][0],
        )
        fallback_id = str(preferred.get("source_id"))
        triggers = result.get("news_trigger") or []
        if triggers and isinstance(triggers[0], dict):
            triggers[0]["source_ids"] = [fallback_id]
            used_source_ids.add(fallback_id)
    result["sources"] = [
        copy.deepcopy(source) for source in original.get("sources", [])
        if str(source.get("source_id")) in used_source_ids
    ]
    validate_revision(original, result)
    result.setdefault("editorial_quality", {})
    return result


def validate_no_shared_contradictions(topics: list[dict[str, Any]]) -> None:
    owners: dict[str, list[str]] = {}
    for topic in topics:
        if topic.get("status") not in {"submitted", "approved", "published"}:
            continue
        topic_id = str(topic.get("topic_id") or "")
        for contradiction in topic.get("contradictions") or []:
            normalized = re.sub(r"\s+", "", str(contradiction or ""))
            if normalized:
                owners.setdefault(normalized, []).append(topic_id)
    repeated = {text: ids for text, ids in owners.items() if len(set(ids)) > 1}
    if repeated:
        details = "; ".join(f"{text}:{','.join(ids)}" for text, ids in repeated.items())
        raise ValueError(f"contradictions are duplicated across topics: {details}")


def request_valid_revision(
    args: argparse.Namespace,
    messages: list[dict[str, str]],
    original: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, str]]]:
    conversation = list(messages)
    response = call_deepseek(args, conversation)
    revised = build_topic(original, response.get("revised_topic") or {})
    return response, revised, conversation


def call_deepseek(args: argparse.Namespace, messages: list[dict[str, str]]) -> dict[str, Any]:
    key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not key:
        raise RuntimeError("DEEPSEEK_API_KEY is not set")
    body = {
        "model": args.model,
        "messages": messages,
        "temperature": 0,
        "thinking": {"type": "disabled"},
        "response_format": {"type": "json_object"},
        "max_tokens": args.max_tokens,
    }
    last = ""
    for attempt in range(args.retries + 1):
        try:
            response = requests.post(
                args.base_url.rstrip("/") + "/chat/completions",
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                json=body,
                timeout=(15, args.timeout),
            )
            response.raise_for_status()
            content = str(response.json()["choices"][0]["message"]["content"])
            content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content.strip())
            parsed = json.loads(content)
            if not isinstance(parsed, dict):
                raise ValueError("DeepSeek response is not an object")
            return parsed
        except (requests.RequestException, ValueError, KeyError, IndexError, TypeError) as exc:
            last = str(exc)
            if attempt >= args.retries:
                break
            time.sleep(min(20, 1.5 ** attempt))
    raise RuntimeError(f"DeepSeek quality pass failed: {last}")


def initial_system() -> str:
    return """你是网易财经资深选题编辑，负责生成后质量改写，不负责重新选题。
只修改写作表达，不改变topic_id、状态、选题结论、数字、来源、source_id或事实边界。
只选择真正服务主线的对应信源；允许不用某条输入信源，但保留的source_id只能来自输入且必须绑定到其实际支持的段落，不得改名、新增或改写来源内容。
参照范例的风格：多段短段落，每段不超过150字；每段开头用简洁、准确且贴合本段的短语概括，不按字数或字符类型设硬门槛；从最新触发、核心问题、关键证据到当前意义形成一条完整、不断裂的主线，权威信源围绕主线，写出深层经营问题。核心数据必须极精简罗列：每条使用“短结论：最少充分数据 + 直接意义”，只承载一个经营判断，优先紧凑合并同口径多年趋势、同比/绝对额、占比或同行参照，删除背景铺垫、重复解释和无关数字，但不得删除必要的时间、主体、指标及可比口径。Word有效正文的信息量和数据密度原则上只能比对应范文多、不能明显更少；不允许用标题、板块名、提纲、信源或占位式待核句凑量，不设置固定条数、字符数或字数阈值，也不得机械拆句。
必须使用输入中已核验的财报、公告和行业补证，根据企业经营特点与行业商业逻辑解释可证实的数据背离或现象反差，明确写出常规报道之外的计算、比较、解释或判断，并在证据范围内追到商业模式、单店/单客经济性、供应链、成本传导、渠道利益分配、经销商与品牌关系、库存压力、品牌定价权或现金流质量等底层问题。不得超出冻结输入新增数字、事实或信源，也不得为制造矛盾而硬比异质数据。
根据每题材料自然安排段落和板块。异常结果、形成原因、持续性或行业参照只是可选的组织视角，不要求凑齐，不限定顺序和数量；短快讯可以只保留事件、影响和必要背景，材料丰富的选题再充分展开。
必须把输入中的contradictions逐题改写为本题特有的事实张力；不得复制通用占位句、作者工作提示语或其他题的矛盾。
必须保留所有可核验数字的原口径，不得从范例借数字。输出严格JSON：
{"topic_id":"...","comparison":{"gaps":["..."],"style_match":"..."},"revised_topic":{
"suggested_title":"...","core_question":"...","thesis":"...","main_number":"...",
"contradictions":["只属于本题、由具体事实和数据构成的矛盾或张力"],
"news_trigger":[{"conclusion":"段首总括","text":"不超过150字的段落","source_ids":["..."]}],
"sections":[{"title":"结论式小标题","points":[{"label":"结论式小标题","facts":[{"conclusion":"段首总括","data":"不超过150字"}],"source_ids":["..."]}]}],
"outline":["..."],"increment":"...","interview_direction":"..."}}"""


def final_system() -> str:
    return """你是网易财经终稿编辑。保留此前DeepSeek改写和前文判断，逐条核对Codex复审意见；存在的问题必须改正，不存在的问题在issue_verdicts中标记exists:false，不得为了迎合意见制造事实。
只修改写作字段，不改变topic_id、状态、数字、来源和source_id。必须逐题重写contradictions，使每条都由本题具体事实和数据构成；不得保留通用占位句、工作提示语，也不得与其他题复制相同矛盾。每段不超过150字，段首用简洁、准确且贴合本段的短语总括，不按字数或字符类型设硬门槛；保证从最新触发、核心问题、关键证据到当前意义形成一条完整主线，并按材料自然递进，不机械套用固定板块或“结果、原因、检验”三段式。核心数据必须以“短结论：最少充分数据 + 直接意义”极精简罗列，每条只承载一个经营判断；删除背景铺垫、重复解释和无关数字，但不得丢失必要口径。Word有效正文的信息量和数据密度原则上只能比对应范文多、不能明显更少；不设置固定条数、字符数或字数阈值，也不得机械拆句凑数。正文清晰、短而密。输出严格JSON：
终改必须保留初稿中经证据支持的增量分析和底层经营机制，修正Codex指出的复述新闻、缺少同口径比较、矛盾不成立或底层解释空泛等问题；不得超出冻结输入新增事实、数字或信源。
只保留服务主线的信源；允许删去未使用信源，但不得新增、改名或改写source_id及来源内容。
{"topic_id":"...","issue_verdicts":[{"issue":"...","exists":true,"action":"已修正/无需修正/无法修正"}],"revised_topic":{同第一轮revised_topic结构}}"""


def topic_context(topic: dict[str, Any], word_text: str, exemplar: str) -> str:
    sources = [
        {k: source.get(k) for k in ("source_id", "name", "title", "published_at", "url", "supports", "quote", "source_use", "relevance_note")}
        for source in topic.get("sources", [])
    ]
    return json.dumps({
        "topic": topic,
        "corresponding_sources": sources,
        "current_word_text": word_text,
        "editorial_exemplar": exemplar,
    }, ensure_ascii=False)


def run_initial(args: argparse.Namespace) -> None:
    payload = load_json(Path(args.input))
    selected_ids = set(args.topic_id or [])
    topics = [
        t for t in payload.get("topics", [])
        if t.get("status") in {"submitted", "approved", "published"}
        and (not selected_ids or str(t.get("topic_id")) in selected_ids)
    ]
    if selected_ids - {str(t.get("topic_id")) for t in topics}:
        raise ValueError("one or more --topic-id values are not publishable topics in the input")
    exemplar = Path(args.exemplar).read_text(encoding="utf-8")
    draft_text = read_draft(args)
    analyses: list[dict[str, Any]] = []
    revised_topics: list[dict[str, Any]] = []
    for topic in topics:
        response, revised, _conversation = request_valid_revision(args, [
            {"role": "system", "content": initial_system()},
            {"role": "user", "content": topic_context(topic, draft_text, exemplar)},
        ], topic)
        analyses.append({"topic_id": topic["topic_id"], "response": response, "created_at": now_iso()})
        revised_topics.append(revised)
    output_payload = copy.deepcopy(payload)
    by_id = {t["topic_id"]: t for t in revised_topics}
    output_payload["topics"] = [by_id.get(t["topic_id"], t) for t in payload.get("topics", [])]
    validate_no_shared_contradictions(output_payload["topics"])
    output_payload["editorial_quality"] = {"stage": "deepseek_initial", "created_at": now_iso()}
    write_json(Path(args.output), output_payload)
    write_json(Path(args.audit), {"stage": "deepseek_initial", "topics": analyses, "created_at": now_iso()})


def run_final(args: argparse.Namespace) -> None:
    payload = load_json(Path(args.input))
    source_payload = load_json(Path(args.source_input)) if args.source_input else payload
    first = load_json(Path(args.first_audit))
    codex = load_json(Path(args.codex_review))
    exemplar = Path(args.exemplar).read_text(encoding="utf-8")
    review_by_id = {str(item.get("topic_id")): item for item in codex.get("reviews", [])}
    first_by_id = {str(item.get("topic_id")): item for item in first.get("topics", [])}
    source_by_id = {str(item.get("topic_id")): item for item in source_payload.get("topics", [])}
    final_audit = []
    selected_ids = set(args.topic_id or [])
    draft_text = read_draft(args)
    for index, topic in enumerate(payload.get("topics", [])):
        if topic.get("status") not in {"submitted", "approved", "published"}:
            continue
        if selected_ids and str(topic.get("topic_id")) not in selected_ids:
            continue
        previous = first_by_id.get(str(topic["topic_id"]), {})
        validation_topic = copy.deepcopy(topic)
        source_topic = source_by_id.get(str(topic["topic_id"]))
        if source_topic:
            validation_topic["sources"] = copy.deepcopy(source_topic.get("sources", []))
        initial_response = previous.get("response") or {}
        review = review_by_id.get(str(topic["topic_id"]))
        if not review:
            raise ValueError(f"Codex review missing for {topic['topic_id']}")
        messages = [
            {"role": "system", "content": final_system()},
            {"role": "user", "content": topic_context(validation_topic, draft_text, exemplar)},
            {"role": "assistant", "content": json.dumps(initial_response, ensure_ascii=False)},
            {"role": "user", "content": json.dumps({"codex_review": review, "instruction": "逐条判断这些问题是否存在，存在就改正，不存在标注不存在；保留DeepSeek前文后输出终稿。"}, ensure_ascii=False)},
        ]
        response, revised, _conversation = request_valid_revision(args, messages, validation_topic)
        payload["topics"][index] = revised
        final_audit.append({"topic_id": topic["topic_id"], "response": response, "created_at": now_iso()})
    validate_no_shared_contradictions(payload.get("topics", []))
    payload["editorial_quality"] = {"stage": "deepseek_final", "created_at": now_iso(), "codex_review": str(Path(args.codex_review))}
    write_json(Path(args.output), payload)
    write_json(Path(args.audit), {"stage": "deepseek_final", "topics": final_audit, "created_at": now_iso()})


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--stage", choices=("initial", "final"), required=True)
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--audit", required=True)
    parser.add_argument("--exemplar", required=True)
    drafts = parser.add_mutually_exclusive_group(required=True)
    drafts.add_argument("--draft-docx")
    drafts.add_argument("--draft-markdown")
    parser.add_argument("--first-audit")
    parser.add_argument("--codex-review")
    parser.add_argument("--source-input", help="original audited payload used as the final-stage source catalog")
    parser.add_argument("--topic-id", action="append", default=[], help="limit rewriting to one or more topic IDs")
    parser.add_argument("--base-url", default="https://api.deepseek.com")
    parser.add_argument("--model", default="deepseek-v4-flash")
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument("--retries", type=int, default=3)
    parser.add_argument("--max-tokens", type=int, default=8000)
    args = parser.parse_args()
    if args.model != "deepseek-v4-flash":
        parser.error("本生产链固定只允许 deepseek-v4-flash")
    if args.stage == "initial":
        run_initial(args)
    else:
        if not args.first_audit or not args.codex_review:
            parser.error("final stage requires --first-audit and --codex-review")
        run_final(args)


if __name__ == "__main__":
    main()
