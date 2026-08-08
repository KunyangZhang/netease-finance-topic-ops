#!/usr/bin/env python3
"""Always generate the daily topic report with a consolidated source list."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Cm, Pt

FINAL_STATUSES = {"submitted", "approved"}
TRUSTED_CORE_SOURCE_GRADES = {"S", "A", "B"}
REQUIRED_LAYERS = {
    "newsflash": {"event_documents"},
    "company_deep_dive": {"event_documents"},
    "industry_feature": {"event_documents", "industry_data"},
}
ARTICLE_CLASSES = {
    "information_feature": {
        "label": "资讯-中深度/深度资讯",
        "cycle": "1-2天",
        "section_plan": "围绕主线按需组织",
    },
    "information_brief": {
        "label": "资讯-小稿件",
        "cycle": "1-2小时",
        "section_plan": "围绕主线按需组织",
    },
    "deep_feature": {
        "label": "深度稿件",
        "cycle": "约1周",
        "section_plan": "围绕主线按需组织",
    },
}
# Word 只收录资讯-中深度/深度资讯与深度稿件；资讯-小稿件只进前端，不生成 Word、不进入写稿闭环。
WORD_ARTICLE_CLASSES = {"information_feature", "deep_feature"}
WORD_MAX_TOPICS = 10


def set_font(run, name="宋体", size=11, bold=False) -> None:
    run.font.name = name
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.superscript = False
    run.font.subscript = False
    run._element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), name)


def chinese_date(value: str, fallback: str) -> str:
    raw = (value or "").split("T")[0]
    match = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", raw)
    if not match:
        return fallback if not raw else raw
    year, month, day = match.groups()
    return f"{year}年{int(month)}月{int(day)}日"


def topic_date(value: str, fallback: str) -> str:
    raw = (value or "").split("T")[0]
    match = re.fullmatch(r"\d{4}-(\d{2})-(\d{2})", raw)
    if not match:
        return fallback
    month, day = match.groups()
    return f"{int(month)}.{int(day)}选题"


def display_document_no(value: str) -> str:
    raw = value or ""
    match = re.fullmatch(r"(\d{4})-(\d+)", raw)
    if match:
        return f"{match.group(1)}年第{match.group(2)}号"
    return raw


def fact_text(fact: object, field: str) -> tuple[str, str]:
    if isinstance(fact, dict):
        conclusion = str(fact.get("conclusion", "")).strip()
        data = str(fact.get("data", "")).strip()
    elif isinstance(fact, str) and "：" in fact:
        conclusion, data = (part.strip() for part in fact.split("：", 1))
    else:
        raise ValueError(f"{field} must be an object with conclusion and data")
    if not conclusion or not data:
        raise ValueError(f"{field} conclusion and data must both be nonempty")
    if not re.fullmatch(r"[\u3400-\u9fff]{2,10}", conclusion):
        raise ValueError(f"{field} conclusion must contain 2 to 10 Chinese characters")
    return conclusion, data


def source_text(source: dict) -> str:
    pub = chinese_date(source.get("published_at", ""), "日期未注明")
    accessed = chinese_date(source.get("accessed_at", ""), "抓取日期未注明")
    document_no = display_document_no(source.get("document_no", ""))
    doc_no = f"，{document_no}" if document_no else ""
    return f"{source.get('name', '未知来源')}：《{source.get('title', '未命名原文')}》{doc_no}，{pub}，{source.get('url', '')}（抓取日期：{accessed}）"


def format_body(paragraph, *, line_spacing: float = 1.15) -> None:
    paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT
    paragraph.paragraph_format.space_before = Pt(0)
    paragraph.paragraph_format.space_after = Pt(0)
    paragraph.paragraph_format.line_spacing = line_spacing
    paragraph.paragraph_format.first_line_indent = Pt(0)


def validate_topic(topic: dict, *, directed: bool = False, quality_final: bool = False) -> None:
    topic_id = str(topic.get("topic_id", "未命名选题"))
    story_route = str(topic.get("story_route") or "").strip()
    gate = topic.get("selection_gate") or {}
    quick_gate = topic.get("quick_news_gate") or {}
    answers = [str(value).strip() for value in topic.get("five_question_answers", [])]
    if story_route not in {"A_company", "B_industry_case", "C_newsflash"}:
        raise ValueError(f"{topic_id} is not routed to a publishable story class")
    title = str(topic.get("suggested_title", ""))
    if not title:
        raise ValueError(f"{topic_id} missing suggested_title")
    sources = {source.get("source_id"): source for source in topic.get("sources", [])}
    article_type = str(topic.get("article_type") or "").strip()
    if article_type not in REQUIRED_LAYERS:
        raise ValueError(f"{topic_id} missing or invalid article_type")
    if story_route == "B_industry_case" and article_type != "industry_feature":
        raise ValueError(f"{topic_id} industry route must be a combined industry feature")
    article_class = str(topic.get("article_class") or "").strip()
    class_spec = ARTICLE_CLASSES.get(article_class)
    if class_spec is None:
        raise ValueError(f"{topic_id} missing or invalid article_class")
    for field, expected in (
        ("article_class_label", class_spec["label"]),
        ("writing_cycle", class_spec["cycle"]),
        ("section_plan", class_spec["section_plan"]),
    ):
        if str(topic.get(field) or "").strip() != expected:
            raise ValueError(f"{topic_id} has invalid {field} for {article_class}")
    if story_route == "C_newsflash":
        if article_type != "newsflash" or article_class != "information_brief":
            raise ValueError(f"{topic_id} C route must be an information brief")
        required_quick_checks = {
            "recent_trigger", "current_primary_source", "facts_verified",
            "stands_without_speculation", "fits_one_to_two_hours", "passed",
        }
        if not all(quick_gate.get(key) is True for key in required_quick_checks):
            raise ValueError(f"{topic_id} did not pass the quick-news gate")
    else:
        if article_class not in {"information_feature", "deep_feature"}:
            raise ValueError(f"{topic_id} deep route has an invalid article class")
        if not gate.get("passed") or not gate.get("substantive_consequence"):
            raise ValueError(f"{topic_id} did not pass the story value gate")
        if float(gate.get("evidence_support_pct") or 0) < 70:
            raise ValueError(f"{topic_id} has less than 70 percent evidence support")
        if len(answers) < 3 or sum(bool(value) for value in answers) < 3:
            raise ValueError(f"{topic_id} did not answer all three value questions")
    declared_layers = {str(value) for value in topic.get("research_coverage", [])}
    source_layers = {
        str(layer)
        for source in sources.values()
        for layer in source.get("material_layers", [])
    }
    required_layers = REQUIRED_LAYERS[article_type]
    missing_declared = required_layers - declared_layers
    missing_sources = required_layers - source_layers
    if missing_declared or missing_sources:
        missing = sorted(missing_declared | missing_sources)
        raise ValueError(f"{topic_id} missing research layers: {', '.join(missing)}")
    current_core = [
        source for source in sources.values()
        if (directed or source.get("is_current_trigger"))
        and str(source.get("grade", "")).upper() in TRUSTED_CORE_SOURCE_GRADES
        and source.get("directly_citable", True)
    ]
    if not current_core:
        requirement = (
            "citable S/A/B-grade core source"
            if directed else "current citable S/A/B-grade core source"
        )
        raise ValueError(f"{topic_id} missing {requirement}")
    questions = [str(value).strip() for value in topic.get("research_questions", []) if str(value).strip()]
    if article_class == "information_brief":
        if not 1 <= len(questions) <= 2:
            raise ValueError(f"{topic_id} brief requires one or two reporting questions")
    elif not 2 <= len(questions) <= 4:
        raise ValueError(f"{topic_id} requires two to four mainline research questions")
    sections = topic.get("sections", [])
    if not sections:
        raise ValueError(f"{topic_id} must contain a mainline-driven section structure")
    used_source_ids = set()
    for trigger in topic.get("news_trigger", []):
        if isinstance(trigger, dict):
            used_source_ids.update(str(value) for value in trigger.get("source_ids", []))
    for section_item in sections:
        for point in section_item.get("points", []):
            for fact_idx, fact in enumerate(point.get("facts", [])):
                fact_text(fact, f"{topic_id}.facts[{fact_idx}]")
            for source_id in point.get("source_ids", []):
                if source_id not in sources:
                    raise ValueError(f"unknown source_id {source_id} in {topic_id}")
                used_source_ids.add(str(source_id))
    unused = set(sources) - used_source_ids
    if unused:
        raise ValueError(f"{topic_id} contains sources not used by the mainline: {', '.join(sorted(unused))}")
    source_uses = set()
    for source_id in used_source_ids:
        source = sources.get(source_id)
        if source is None:
            raise ValueError(f"unknown source_id {source_id} in {topic_id}")
        source_use = str(source.get("source_use") or "").strip()
        relevance_note = str(source.get("relevance_note") or "").strip()
        if source_use not in {"result", "explanation", "test"} or not relevance_note:
            raise ValueError(f"{topic_id}.{source_id} missing mainline source use or relevance note")
        source_uses.add(source_use)
    if "result" not in source_uses:
        raise ValueError(f"{topic_id} has no source proving the event result")
    if (not quality_final and article_class != "information_brief"
            and not source_uses.intersection({"explanation", "test"})):
        raise ValueError(f"{topic_id} has no source explaining or testing the mainline")


def completion_failures(payload: dict, topic_count: int, skipped: list[str]) -> list[str]:
    gate = payload.get("search_gate") or {}
    failures = [str(item) for item in gate.get("failures", []) if str(item).strip()]
    failures.extend(f"选题格式不合格：{reason}" for reason in skipped)
    return failures


def build(args: argparse.Namespace) -> None:
    directed = bool(getattr(args, "directed", False))
    payload = json.loads(Path(args.input).read_text(encoding="utf-8"))
    quality_final = (payload.get("editorial_quality") or {}).get("stage") == "deepseek_final"
    candidates = [topic for topic in payload.get("topics", []) if topic.get("status") in FINAL_STATUSES]
    candidates.sort(key=lambda topic: (-int(topic.get("score_total", sum((topic.get("scores") or {}).values()))), topic.get("topic_id", "")))
    total_submitted = len(candidates)
    # 资讯-小稿件不生成 Word；Word 只收录中深度/深度稿件，最多 10 篇。
    word_candidates = [
        topic for topic in candidates
        if str(topic.get("article_class") or "").strip() in WORD_ARTICLE_CLASSES
    ][:WORD_MAX_TOPICS]
    topics = []
    skipped = []
    for topic in word_candidates:
        try:
            validate_topic(
                topic,
                directed=directed or bool(topic.get("directed_assignment")),
                quality_final=quality_final,
            )
            topics.append(topic)
        except (KeyError, TypeError, ValueError) as exc:
            skipped.append(str(exc))
    failures = completion_failures(payload, len(topics), skipped)

    doc = Document()
    section = doc.sections[0]
    section.top_margin = section.bottom_margin = Cm(2.5)
    section.left_margin = section.right_margin = Cm(3.2)
    normal = doc.styles["Normal"]
    normal.font.name = "宋体"
    normal.font.size = Pt(10.5)
    normal._element.rPr.rFonts.set(qn("w:eastAsia"), "宋体")

    date_text = topic_date(payload.get("run", {}).get("search_date", ""), "日期未注明")
    heading = doc.add_paragraph()
    format_body(heading)
    set_font(heading.add_run(date_text), size=10.5)

    if directed and not topics:
        raise ValueError("directed report requires at least one information_feature/deep_feature topic; information_brief only goes to the frontend and does not generate Word")
    if not directed:
        status = doc.add_paragraph()
        set_font(status.add_run("完成状态："), bold=True)
        set_font(status.add_run("达标" if not failures else "未达标"))
        summary = doc.add_paragraph()
        set_font(summary.add_run("实际结果："), bold=True)
        set_font(summary.add_run(f"形成{len(topics)}条报送选题"))
        brief_count = sum(
            1 for topic in candidates
            if str(topic.get("article_class") or "").strip() == "information_brief"
        )
        capped_count = len([
            topic for topic in candidates
            if str(topic.get("article_class") or "").strip() in WORD_ARTICLE_CLASSES
        ]) - len(word_candidates)
        if brief_count:
            brief_note = doc.add_paragraph()
            set_font(brief_note.add_run(f"另有{brief_count}条资讯小稿仅展示于前端，不生成Word。"))
        if capped_count:
            capped_note = doc.add_paragraph()
            set_font(capped_note.add_run(f"另有{capped_count}条中深度/深度稿件因Word上限{WORD_MAX_TOPICS}篇未写入Word，仍展示于前端。"))
        if failures:
            reason = doc.add_paragraph()
            set_font(reason.add_run("未达标原因："), bold=True)
            set_font(reason.add_run("；".join(failures)))

    used_sources: dict[str, dict] = {}
    if not topics and not directed:
        empty = doc.add_paragraph()
        format_body(empty)
        if total_submitted:
            set_font(empty.add_run("本批报送题中没有进入Word的资讯-中深度/深度资讯或深度稿件；资讯小稿仅展示于前端，不生成Word。"))
        else:
            set_font(empty.add_run("本批材料没有达到网易财经报送标准的选题。"))

    for topic_no, topic in enumerate(topics, 1):
        if topic_no > 1:
            doc.add_page_break()
        paragraph = doc.add_paragraph()
        format_body(paragraph)
        paragraph.paragraph_format.space_after = Pt(6)
        set_font(paragraph.add_run(topic["suggested_title"]), size=14, bold=True)
        meta = doc.add_paragraph()
        format_body(meta)
        set_font(meta.add_run("稿件类型："), size=10.5, bold=True)
        set_font(meta.add_run(str(topic["article_class_label"])), size=10.5)
        set_font(meta.add_run("｜建议周期："), size=10.5, bold=True)
        set_font(meta.add_run(str(topic["writing_cycle"])), size=10.5)
        set_font(meta.add_run("｜结构："), size=10.5, bold=True)
        set_font(meta.add_run(str(topic["section_plan"])), size=10.5)
        sources = {source.get("source_id"): source for source in topic.get("sources", [])}
        triggers = topic.get("news_trigger") or [
            value for value in (topic.get("latest_event"), topic.get("increment"), topic.get("thesis"))
            if str(value or "").strip()
        ]
        if isinstance(triggers, (str, dict)):
            triggers = [triggers]
        for trigger in triggers[:3]:
            if isinstance(trigger, dict):
                trigger_text = str(trigger.get("text") or "").strip()
                trigger_conclusion = str(trigger.get("conclusion") or "").strip()
                trigger_sources = [
                    sources[source_id] for source_id in trigger.get("source_ids", []) if source_id in sources
                ]
            else:
                trigger_text = str(trigger).strip()
                trigger_conclusion = ""
                trigger_sources = []
            if not trigger_text:
                continue
            paragraph = doc.add_paragraph()
            format_body(paragraph)
            if trigger_conclusion:
                set_font(paragraph.add_run("- "), size=10.5)
                set_font(paragraph.add_run(f"{trigger_conclusion}："), size=10.5, bold=True)
            set_font(paragraph.add_run(trigger_text), size=10.5)
            for source in trigger_sources:
                used_sources.setdefault(str(source.get("source_id")), source)
        sections = topic.get("sections", [])
        for section_item in sections:
            paragraph = doc.add_paragraph()
            format_body(paragraph)
            paragraph.paragraph_format.space_before = Pt(6)
            set_font(paragraph.add_run(section_item.get("title", "")), size=11, bold=True)
            for point in section_item.get("points", []):
                label = str(point.get("label") or "").strip()
                if label:
                    paragraph = doc.add_paragraph()
                    format_body(paragraph)
                    set_font(paragraph.add_run(label), size=10.5, bold=True)
                for fact_idx, fact in enumerate(point.get("facts", [])):
                    conclusion, data = fact_text(fact, f"{topic['topic_id']}.facts[{fact_idx}]")
                    paragraph = doc.add_paragraph()
                    format_body(paragraph)
                    set_font(paragraph.add_run("- "), size=10.5)
                    set_font(paragraph.add_run(f"{conclusion}："), size=10.5, bold=True)
                    set_font(paragraph.add_run(data), size=10.5)
                for source_id in point.get("source_ids", []):
                    source = sources.get(source_id)
                    if source:
                        used_sources.setdefault(str(source_id), source)

        outline = topic.get("outline") or []
        if isinstance(outline, str):
            outline = [outline]
        if outline:
            paragraph = doc.add_paragraph()
            format_body(paragraph)
            set_font(paragraph.add_run("提纲："), size=11, bold=True)
            for item in outline[:3]:
                paragraph = doc.add_paragraph()
                format_body(paragraph)
                set_font(paragraph.add_run(f"- {item}"), size=10.5)

    sources_heading = doc.add_paragraph()
    format_body(sources_heading)
    sources_heading.paragraph_format.space_before = Pt(12)
    set_font(sources_heading.add_run("主要信源"), size=11, bold=True)
    if used_sources:
        for index, source in enumerate(used_sources.values(), 1):
            paragraph = doc.add_paragraph()
            format_body(paragraph)
            set_font(paragraph.add_run(f"{index}. {source_text(source)}"), size=9)
    else:
        paragraph = doc.add_paragraph()
        format_body(paragraph)
        set_font(paragraph.add_run("本次没有成功选题引用的主要信源。"), size=9)

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    doc.save(output)
    print(json.dumps({"topics": len(topics), "total_submitted": total_submitted, "word_max": WORD_MAX_TOPICS, "sources": len(used_sources), "notes": 0, "complete": not failures, "failures": failures, "output": str(output.resolve())}, ensure_ascii=False))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument(
        "--directed", action="store_true",
        help="Render an editor-assigned topic without batch status or empty-result boilerplate",
    )
    args = parser.parse_args()
    build(args)


if __name__ == "__main__":
    main()
