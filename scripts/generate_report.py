#!/usr/bin/env python3
"""Always generate the daily topic report with a consolidated source list."""

from __future__ import annotations

import argparse
import json
import re
from xml.sax.saxutils import escape
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.style import WD_STYLE_TYPE
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.opc.constants import CONTENT_TYPE as CT
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.opc.packuri import PackURI
from docx.opc.part import Part
from docx.shared import Cm, Pt

FINAL_STATUSES = {"submitted", "approved"}


def set_font(run, name="宋体", size=11, bold=False) -> None:
    run.font.name = name
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.superscript = False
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
    grade = str(source.get("grade", "C")).upper()
    return f"【{grade}】{source.get('name', '未知来源')}：《{source.get('title', '未命名原文')}》{doc_no}，{pub}，{source.get('url', '')}（抓取日期：{accessed}）"


def footnote_source_text(source: dict) -> str:
    pub = chinese_date(source.get("published_at", ""), "日期未注明")
    return f"{source.get('name', '未知来源')}：《{source.get('title', '未命名原文')}》，{pub}，{source.get('url', '')}。"


def format_body(paragraph, *, line_spacing: float = 1.15) -> None:
    paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT
    paragraph.paragraph_format.space_before = Pt(0)
    paragraph.paragraph_format.space_after = Pt(0)
    paragraph.paragraph_format.line_spacing = line_spacing
    paragraph.paragraph_format.first_line_indent = Pt(0)


def add_footnote_reference(paragraph, note_id: int) -> None:
    run = paragraph.add_run()
    properties = run._r.get_or_add_rPr()
    style = OxmlElement("w:rStyle")
    style.set(qn("w:val"), "FootnoteReference")
    properties.append(style)
    reference = OxmlElement("w:footnoteReference")
    reference.set(qn("w:id"), str(note_id))
    run._r.append(reference)


def add_footnotes_part(doc: Document, notes: list[tuple[int, str]]) -> None:
    if not notes:
        return
    rows = [
        '<w:footnote w:type="separator" w:id="-1"><w:p><w:r><w:separator/></w:r></w:p></w:footnote>',
        '<w:footnote w:type="continuationSeparator" w:id="0"><w:p><w:r><w:continuationSeparator/></w:r></w:p></w:footnote>',
    ]
    for note_id, note_text in notes:
        rows.append(
            f'<w:footnote w:id="{note_id}"><w:p><w:pPr><w:pStyle w:val="FootnoteText"/></w:pPr>'
            '<w:r><w:rPr><w:rStyle w:val="FootnoteReference"/></w:rPr><w:footnoteRef/></w:r>'
            f'<w:r><w:t xml:space="preserve"> {escape(note_text)}</w:t></w:r></w:p></w:footnote>'
        )
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:footnotes xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        + "".join(rows)
        + "</w:footnotes>"
    ).encode("utf-8")
    part = Part(PackURI("/word/footnotes.xml"), CT.WML_FOOTNOTES, xml, doc.part.package)
    doc.part.relate_to(part, RT.FOOTNOTES)


def validate_topic(topic: dict) -> None:
    topic_id = str(topic.get("topic_id", "未命名选题"))
    title = str(topic.get("suggested_title", ""))
    if not title:
        raise ValueError(f"{topic_id} missing suggested_title")
    sources = {source.get("source_id"): source for source in topic.get("sources", [])}
    sections = topic.get("sections", [])
    if not 2 <= len(sections) <= 3:
        raise ValueError(f"{topic_id} must contain two or three sections")
    for section_item in sections:
        for point in section_item.get("points", []):
            for fact_idx, fact in enumerate(point.get("facts", [])):
                fact_text(fact, f"{topic_id}.facts[{fact_idx}]")
            for source_id in point.get("source_ids", []):
                if source_id not in sources:
                    raise ValueError(f"unknown source_id {source_id} in {topic_id}")


def completion_failures(payload: dict, topic_count: int, skipped: list[str]) -> list[str]:
    gate = payload.get("search_gate") or {}
    failures = [str(item) for item in gate.get("failures", []) if str(item).strip()]
    if topic_count < 4:
        failures.append(f"成功选题不足4条：{topic_count}条")
    failures.extend(f"选题格式不合格：{reason}" for reason in skipped)
    return failures


def build(args: argparse.Namespace) -> None:
    payload = json.loads(Path(args.input).read_text(encoding="utf-8"))
    candidates = [topic for topic in payload.get("topics", []) if topic.get("status") in FINAL_STATUSES]
    candidates.sort(key=lambda topic: (-int(topic.get("score_total", sum((topic.get("scores") or {}).values()))), topic.get("topic_id", "")))
    topics = []
    skipped = []
    for topic in candidates:
        try:
            validate_topic(topic)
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

    if "List Bullet" not in doc.styles:
        list_style = doc.styles.add_style("List Bullet", WD_STYLE_TYPE.PARAGRAPH)
        list_style.base_style = normal

    date_text = topic_date(payload.get("run", {}).get("search_date", ""), "日期未注明")
    heading = doc.add_paragraph()
    format_body(heading)
    set_font(heading.add_run(date_text), size=10.5)

    status = doc.add_paragraph()
    set_font(status.add_run("完成状态："), bold=True)
    set_font(status.add_run("达标" if not failures else "未达标"))
    summary = doc.add_paragraph()
    set_font(summary.add_run("实际结果："), bold=True)
    set_font(summary.add_run(f"形成{len(topics)}条成功选题"))
    if failures:
        reason = doc.add_paragraph()
        set_font(reason.add_run("未达标原因："), bold=True)
        set_font(reason.add_run("；".join(failures)))

    used_sources: dict[str, dict] = {}
    if not topics:
        empty = doc.add_paragraph()
        format_body(empty)
        set_font(empty.add_run("本次未形成符合全部门槛的成功选题。"))

    footnotes: list[tuple[int, str]] = []
    for topic_no, topic in enumerate(topics, 1):
        if topic_no > 1:
            doc.add_page_break()
        paragraph = doc.add_paragraph()
        format_body(paragraph)
        paragraph.paragraph_format.space_after = Pt(6)
        set_font(paragraph.add_run(topic["suggested_title"]), size=14, bold=True)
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
                trigger_sources = [
                    sources[source_id] for source_id in trigger.get("source_ids", []) if source_id in sources
                ]
            else:
                trigger_text = str(trigger).strip()
                trigger_sources = []
            if not trigger_text:
                continue
            paragraph = doc.add_paragraph()
            format_body(paragraph)
            set_font(paragraph.add_run(trigger_text), size=10.5)
            if trigger_sources:
                note_id = len(footnotes) + 1
                add_footnote_reference(paragraph, note_id)
                footnotes.append((note_id, " ".join(footnote_source_text(source) for source in trigger_sources)))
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
                point_sources = [sources[source_id] for source_id in point.get("source_ids", []) if source_id in sources]
                for fact_idx, fact in enumerate(point.get("facts", [])):
                    conclusion, data = fact_text(fact, f"{topic['topic_id']}.facts[{fact_idx}]")
                    paragraph = doc.add_paragraph(style="List Bullet")
                    format_body(paragraph)
                    set_font(paragraph.add_run(f"{conclusion}："), size=10.5, bold=True)
                    set_font(paragraph.add_run(data), size=10.5)
                    if point_sources:
                        note_id = len(footnotes) + 1
                        add_footnote_reference(paragraph, note_id)
                        footnotes.append((note_id, " ".join(footnote_source_text(source) for source in point_sources)))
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
                paragraph = doc.add_paragraph(style="List Bullet")
                format_body(paragraph)
                set_font(paragraph.add_run(str(item)), size=10.5)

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
    add_footnotes_part(doc, footnotes)
    doc.save(output)
    print(json.dumps({"topics": len(topics), "sources": len(used_sources), "footnotes": len(footnotes), "complete": not failures, "failures": failures, "output": str(output.resolve())}, ensure_ascii=False))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    build(args)


if __name__ == "__main__":
    main()
