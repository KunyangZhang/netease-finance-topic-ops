#!/usr/bin/env python3
"""Validate the audit data, workbook, and always-generated source-list DOCX."""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REQUIRED_SHEETS = {"每日选题", "信息来源", "历史去重库", "配置与词表"}
REQUIRED_LAYERS = {
    "newsflash": {"event_documents"},
    "company_deep_dive": {"event_documents"},
    "industry_feature": {"event_documents", "industry_data"},
}
ARTICLE_CLASSES = {
    "information_feature": ("资讯-中深度/深度资讯", "1-2天", "围绕主线按需组织"),
    "information_brief": ("资讯-小稿件", "1-2小时", "围绕主线按需组织"),
    "deep_feature": ("深度稿件", "约1周", "围绕主线按需组织"),
}
# Word 只收录资讯-中深度/深度资讯与深度稿件，最多 10 篇；资讯-小稿件只进前端。
WORD_ARTICLE_CLASSES = {"information_feature", "deep_feature"}
WORD_CLASS_LABELS = {"资讯-中深度/深度资讯", "深度稿件"}
WORD_MAX_TOPICS = 10
REQUIRED_COLLECTION_SOURCES = (
    "界面新闻", "澎湃新闻", "虎嗅", "36氪", "腾讯新闻 CLI", "同花顺财经",
    "新京报财经", "第一财经", "每日经济新闻", "凤凰财经", "央视财经", "新浪财经",
)
CORE_SOURCE_GRADES_SQL = "'S','A','B'"
FORBIDDEN_CONTRADICTIONS = {
    "现有资料能证明事件和直接后果，但仍需拆分形成机制与持续性",
    "官方文件中的程序状态不能提前写成最终结论",
}
EDITORIAL_HARD_GATES = {
    "no_concrete_subject", "outside_consumer_scope", "foreign_without_china_link",
    "local_or_niche_subject", "pure_macro_or_policy", "no_substantive_consequence",
    "insufficient_verifiable_facts", "direct_veto", "non_news_content",
}


def validate_contradictions(rows) -> list[str]:
    violations: list[str] = []
    owners: dict[str, list[str]] = {}
    for topic_id, raw in rows:
        try:
            contradictions = json.loads(raw or "[]")
        except json.JSONDecodeError:
            violations.append(f"{topic_id}:矛盾字段不是有效JSON")
            continue
        if not isinstance(contradictions, list) or not contradictions:
            violations.append(f"{topic_id}:缺少逐题矛盾")
            continue
        for contradiction in contradictions:
            value = str(contradiction or "").strip()
            if not value:
                violations.append(f"{topic_id}:存在空矛盾")
                continue
            if value in FORBIDDEN_CONTRADICTIONS:
                violations.append(f"{topic_id}:使用通用矛盾模板")
            normalized = re.sub(r"\s+", "", value)
            owners.setdefault(normalized, []).append(str(topic_id))
    for text, topic_ids in owners.items():
        unique_ids = list(dict.fromkeys(topic_ids))
        if len(unique_ids) > 1:
            violations.append(f"跨题重复矛盾:{text}:{','.join(unique_ids)}")
    return violations


def validate_db(path: Path) -> dict:
    conn = sqlite3.connect(path)
    report_date = conn.execute(
        "SELECT MAX(search_date) FROM (SELECT search_date FROM search_logs UNION ALL SELECT search_date FROM search_materials)"
    ).fetchone()[0]
    topic_count = conn.execute("SELECT COUNT(*) FROM topics").fetchone()[0]
    source_count = conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0]
    orphan_count = conn.execute(
        "SELECT COUNT(*) FROM topic_sources ts LEFT JOIN topics t ON t.topic_id=ts.topic_id "
        "LEFT JOIN sources s ON s.source_id=ts.source_id WHERE t.topic_id IS NULL OR s.source_id IS NULL"
    ).fetchone()[0]
    final_count = conn.execute(
        "SELECT COUNT(*) FROM topics WHERE status IN ('submitted','approved') AND discovered_date=?",
        (report_date,),
    ).fetchone()[0] if report_date else 0
    word_eligible = conn.execute(
        """SELECT COUNT(*) FROM topics t JOIN topic_editorial e ON e.topic_id=t.topic_id
           WHERE t.status IN ('submitted','approved') AND t.discovered_date=?
             AND e.article_class IN ('information_feature','deep_feature')""",
        (report_date,),
    ).fetchone()[0] if report_date else 0
    contradiction_rows = conn.execute(
        "SELECT topic_id,contradictions_json FROM topics WHERE status IN ('submitted','approved') AND discovered_date=?",
        (report_date,),
    ).fetchall() if report_date else []
    contradiction_violations = validate_contradictions(contradiction_rows)
    material_count = conn.execute(
        "SELECT COUNT(*) FROM search_materials WHERE in_window=1 AND search_date=?", (report_date,)
    ).fetchone()[0] if report_date else 0
    tencent_count = conn.execute(
        "SELECT COUNT(*) FROM search_materials WHERE in_window=1 AND lower(channel) IN ('tencent_news','tencent_news_cli','tencent_news_channel','tencent_news_qa') AND search_date=?",
        (report_date,),
    ).fetchone()[0] if report_date else 0
    search_rows = conn.execute(
        "SELECT channel,status FROM search_logs WHERE search_date=?", (report_date,)
    ).fetchall() if report_date else []
    attempted_sources = {str(channel) for channel, _ in search_rows}
    missing_sources = [source for source in REQUIRED_COLLECTION_SOURCES if source not in attempted_sources]
    incomplete_sources = [
        str(channel) for channel, status in search_rows
        if str(channel) in REQUIRED_COLLECTION_SOURCES and str(status).lower() in {"error", "incomplete", "unavailable"}
    ]
    include_count = conn.execute(
        "SELECT COUNT(*) FROM material_reviews WHERE search_date=? AND decision='include'",
        (report_date,),
    ).fetchone()[0] if report_date else 0
    disposition_count = conn.execute(
        "SELECT COUNT(*) FROM editorial_material_dispositions WHERE search_date=?",
        (report_date,),
    ).fetchone()[0] if report_date else 0
    disposition_columns = {
        row[1] for row in conn.execute("PRAGMA table_info(editorial_material_dispositions)")
    }
    grouped_mode = "candidate_group_id" in disposition_columns and bool(conn.execute(
        "SELECT COUNT(*) FROM editorial_material_dispositions WHERE search_date=? AND candidate_group_id IS NOT NULL",
        (report_date,),
    ).fetchone()[0] if report_date else 0)
    grouped_violations: list[str] = []
    if grouped_mode:
        incomplete_grouped = conn.execute(
            """SELECT COUNT(*) FROM editorial_material_dispositions
               WHERE search_date=? AND (
                 candidate_group_id IS NULL OR candidate_group_id='' OR
                 event_type IS NULL OR event_type='' OR event_key IS NULL OR event_key='' OR
                 report_period IS NULL OR report_period='' OR confidence NOT IN ('high','medium','low')
               )""",
            (report_date,),
        ).fetchone()[0]
        preliminary_rows = conn.execute(
            """SELECT COUNT(*) FROM editorial_material_dispositions
               WHERE search_date=? AND (decision!='promote' OR evaluated_by NOT LIKE 'Agent%')""",
            (report_date,),
        ).fetchone()[0]
        invalid_promotes = conn.execute(
            """SELECT COUNT(*) FROM editorial_material_dispositions d
               LEFT JOIN topics t ON t.topic_id=d.topic_id
               WHERE d.search_date=? AND d.decision='promote' AND (
                 COALESCE(d.story_route,'') NOT IN ('A_company','B_industry_case','C_newsflash') OR
                 COALESCE(d.hard_gate,'')!='' OR d.topic_id IS NULL OR t.topic_id IS NULL
               )""",
            (report_date,),
        ).fetchone()[0]
        inconsistent_groups = conn.execute(
            """SELECT COUNT(*) FROM (
                 SELECT candidate_group_id
                 FROM editorial_material_dispositions WHERE search_date=?
                 GROUP BY candidate_group_id
                 HAVING COUNT(DISTINCT decision || '|' || COALESCE(story_route,'') || '|' ||
                   COALESCE(topic_id,'') || '|' || COALESCE(hard_gate,'')) > 1
               )""",
            (report_date,),
        ).fetchone()[0]
        if incomplete_grouped:
            grouped_violations.append(f"分组元数据不完整:{incomplete_grouped}")
        if preliminary_rows:
            grouped_violations.append(f"DeepSeek预分流或非Agent确认记录进入交付:{preliminary_rows}")
        if invalid_promotes:
            grouped_violations.append(f"promote未完成Agent候选关联:{invalid_promotes}")
        if inconsistent_groups:
            grouped_violations.append(f"同组去向不一致:{inconsistent_groups}")
    s_material_count = conn.execute(
        "SELECT COUNT(*) FROM search_materials WHERE in_window=1 AND upper(grade)='S' AND search_date=?",
        (report_date,),
    ).fetchone()[0] if report_date else 0
    s_evidence_count = conn.execute(
        """SELECT COUNT(DISTINCT s.url) FROM sources s
           JOIN topic_sources ts ON ts.source_id=s.source_id
           JOIN topics t ON t.topic_id=ts.topic_id
           WHERE t.discovered_date=? AND upper(s.grade)='S' AND s.directly_citable=1
             AND date(substr(s.published_at, 1, 10)) BETWEEN date(?, '-2 day') AND date(?)""",
        (report_date, report_date, report_date),
    ).fetchone()[0] if report_date else 0
    citable_evidence_count = conn.execute(
        f"""SELECT COUNT(DISTINCT s.url) FROM sources s
           JOIN topic_sources ts ON ts.source_id=s.source_id
           JOIN topics t ON t.topic_id=ts.topic_id
           WHERE t.discovered_date=? AND upper(s.grade) IN ({CORE_SOURCE_GRADES_SQL})
             AND s.directly_citable!=0
             AND date(substr(s.published_at, 1, 10)) BETWEEN date(?, '-2 day') AND date(?)""",
        (report_date, report_date, report_date),
    ).fetchone()[0] if report_date else 0
    final_without_citable = conn.execute(
        """SELECT COUNT(*) FROM topics t
           WHERE t.status IN ('submitted','approved') AND t.discovered_date=?
             AND NOT EXISTS (
               SELECT 1 FROM topic_sources ts JOIN sources s ON s.source_id=ts.source_id
               WHERE ts.topic_id=t.topic_id AND upper(s.grade) IN ('S','A','B') AND s.directly_citable!=0
                 AND s.is_current_trigger=1
                 AND date(substr(s.published_at, 1, 10)) BETWEEN date(?, '-2 day') AND date(?)
             )
             AND NOT (
               EXISTS (
                 SELECT 1 FROM decisions d
                 WHERE d.topic_id=t.topic_id AND d.actor='website-adhoc'
                   AND d.new_status IN ('submitted','approved')
               )
               AND EXISTS (
                 SELECT 1 FROM topic_sources ts JOIN sources s ON s.source_id=ts.source_id
                 WHERE ts.topic_id=t.topic_id AND upper(s.grade) IN ('S','A','B') AND s.directly_citable!=0
               )
             )""",
        (report_date, report_date, report_date),
    ).fetchone()[0] if report_date else 0
    coverage_violations = []
    final_rows = conn.execute(
        """SELECT t.topic_id,e.article_type,e.article_class,e.article_class_label,e.writing_cycle,e.section_plan,
                  e.story_route,e.selection_gate_json,e.quick_news_gate_json,e.five_question_answers_json,
                  e.research_coverage_json,e.research_questions_json
           FROM topics t LEFT JOIN topic_editorial e ON e.topic_id=t.topic_id
           WHERE t.status IN ('submitted','approved') AND t.discovered_date=?""",
        (report_date,),
    ).fetchall() if report_date else []
    for (topic_id, article_type, article_class, article_class_label, writing_cycle, section_plan,
         story_route, gate_json, quick_gate_json, answers_json, coverage_json, questions_json) in final_rows:
        required = REQUIRED_LAYERS.get(article_type or "")
        declared = set(json.loads(coverage_json or "[]"))
        source_rows = conn.execute(
            """SELECT material_layers_json,source_role,source_use,relevance_note FROM sources s
               JOIN topic_sources ts ON ts.source_id=s.source_id WHERE ts.topic_id=?""",
            (topic_id,),
        ).fetchall()
        source_layers = {
            layer for layers_json, _, _, _ in source_rows for layer in json.loads(layers_json or "[]")
        }
        errors = []
        gate = json.loads(gate_json or "{}")
        answers = [value for value in json.loads(answers_json or "[]") if str(value).strip()]
        quick_gate = json.loads(quick_gate_json or "{}")
        class_spec = ARTICLE_CLASSES.get(article_class or "")
        if class_spec is None:
            errors.append("稿件形态缺失或无效")
        elif (article_class_label, writing_cycle, section_plan) != class_spec:
            errors.append("稿件形态标签、周期或板块计划不匹配")
        if story_route == "C_newsflash":
            quick_checks = {
                "recent_trigger", "current_primary_source", "facts_verified",
                "stands_without_speculation", "fits_one_to_two_hours", "passed",
            }
            if article_type != "newsflash" or article_class != "information_brief":
                errors.append("C类未标记为资讯小稿")
            if not all(quick_gate.get(key) is True for key in quick_checks):
                errors.append("未通过快讯门槛")
        elif story_route in {"A_company", "B_industry_case"}:
            if article_class not in {"information_feature", "deep_feature"}:
                errors.append("A/B类稿件形态错误")
            if not gate.get("passed") or not gate.get("substantive_consequence"):
                errors.append("未通过选题价值门槛")
            if float(gate.get("evidence_support_pct") or 0) < 70:
                errors.append("核心判断证据支持不足70%")
            if len(answers) < 3:
                errors.append("三个价值问题回答不完整")
        else:
            errors.append("分流不是可报送的A/B/C类")
        if required is None:
            errors.append("稿件类型缺失或无效")
        else:
            missing = required - declared | required - source_layers
            if missing:
                errors.append(f"资料层缺失:{','.join(sorted(missing))}")
        questions = [value for value in json.loads(questions_json or "[]") if str(value).strip()]
        if article_class == "information_brief":
            if not 1 <= len(questions) <= 2:
                errors.append("小稿问题数量必须为1至2个")
        elif not 2 <= len(questions) <= 4:
            errors.append("证据问题数量必须为2至4个")
        invalid_sources = [
            role or "未命名来源"
            for _, role, source_use, relevance_note in source_rows
            if source_use not in {"result", "explanation", "test"} or not str(relevance_note or "").strip()
        ]
        if invalid_sources:
            errors.append(f"来源缺少主线用途:{','.join(invalid_sources)}")
        if errors:
            coverage_violations.append(f"{topic_id}({'；'.join(errors)})")
    if orphan_count or final_without_citable or coverage_violations or contradiction_violations:
        raise ValueError(
            "SQLite integrity failed: "
            f"orphans={orphan_count}, final_without_citable={final_without_citable}, "
            f"coverage_violations={coverage_violations}, "
            f"contradiction_violations={contradiction_violations}"
        )
    failures = []
    if material_count < 100:
        failures.append(f"三天内去重资料不足100条：{material_count}条")
    if missing_sources:
        failures.append(f"固定十二源未全部执行：{', '.join(missing_sources)}")
    if word_eligible > WORD_MAX_TOPICS:
        failures.append(f"资讯-中深度/深度资讯与深度稿件超过{WORD_MAX_TOPICS}篇选入上限：{word_eligible}篇")
    failures.extend(grouped_violations)
    warnings = []
    if incomplete_sources:
        warnings.append(f"固定十二源覆盖受限：{', '.join(sorted(set(incomplete_sources)))}")
    return {
        "topics": topic_count,
        "sources": source_count,
        "report_date": report_date,
        "final": final_count,
        "word_eligible": word_eligible,
        "final_count_warning": f"每日正式报送不足2条：{final_count}条" if final_count < 2 else "",
        "orphans": orphan_count,
        "qualified_materials": material_count,
        "tencent_news_materials": tencent_count,
        "s_grade_materials": s_material_count,
        "s_grade_evidence": s_evidence_count,
        "citable_evidence": citable_evidence_count,
        "final_without_citable": final_without_citable,
        "included_material_reviews": include_count,
        "editorial_dispositions": disposition_count,
        "grouped_editorial_mode": grouped_mode,
        "grouped_editorial_violations": grouped_violations,
        "coverage_violations": coverage_violations,
        "contradiction_violations": contradiction_violations,
        "warnings": warnings,
        "complete": not failures,
        "failures": failures,
    }


def validate_xlsx(path: Path) -> dict:
    with zipfile.ZipFile(path) as archive:
        workbook = ET.fromstring(archive.read("xl/workbook.xml"))
        sheets = {sheet.attrib["name"] for sheet in workbook.findall(f".//{{{S}}}sheet")}
        missing = REQUIRED_SHEETS - sheets
        if missing:
            raise ValueError(f"XLSX missing sheets: {sorted(missing)}")
        error_hits = []
        for name in archive.namelist():
            if name.startswith("xl/worksheets/sheet") and name.endswith(".xml"):
                data = archive.read(name).decode("utf-8", errors="ignore")
                for token in ("#REF!", "#DIV/0!", "#VALUE!", "#NAME?", "#N/A"):
                    if token in data:
                        error_hits.append(f"{name}:{token}")
        if error_hits:
            raise ValueError(f"XLSX formula errors: {error_hits}")
    return {"complete": True, "sheets": sorted(sheets), "formula_errors": 0}


def validate_docx(path: Path, expected_topics: int | None = None) -> dict:
    if not path.is_file() or path.stat().st_size == 0:
        raise ValueError("DOCX was not generated")
    with zipfile.ZipFile(path) as archive:
        names = set(archive.namelist())
        if "word/footnotes.xml" in names or "word/endnotes.xml" in names:
            raise ValueError("DOCX must not contain footnotes or endnotes")
        document = ET.fromstring(archive.read("word/document.xml"))
        if document.findall(f".//{{{W}}}footnoteReference") or document.findall(f".//{{{W}}}endnoteReference"):
            raise ValueError("DOCX body contains note references")
        vertical_align = [
            item.attrib.get(f"{{{W}}}val") for item in document.findall(f".//{{{W}}}vertAlign")
            if item.attrib.get(f"{{{W}}}val") in {"superscript", "subscript"}
        ]
        if vertical_align:
            raise ValueError(f"DOCX body contains superscript or subscript runs: {vertical_align}")
        paragraphs = ["".join(paragraph.itertext()).strip() for paragraph in document.findall(f".//{{{W}}}p")]
        source_heading = "主要信源" if "主要信源" in paragraphs else "信息来源"
        if source_heading not in paragraphs:
            raise ValueError("DOCX has no final major sources section")
        source_index = len(paragraphs) - 1 - paragraphs[::-1].index(source_heading)
        if source_index >= len(paragraphs) - 1:
            raise ValueError("DOCX major sources section has no content")
        source_text = "".join(paragraphs[source_index + 1:])
        if re.search(r"【[SABCD]】", source_text):
            raise ValueError("DOCX source list exposes internal source grades")
        document_text = "".join(paragraphs)
        if "完成状态：" not in document_text or "实际结果：" not in document_text:
            raise ValueError("DOCX does not report completion status and actual result")
        topic_match = re.search(r"形成(\d+)条报送选题", document_text)
        if topic_match is None:
            raise ValueError("DOCX does not report a numeric topic count")
        reported_topics = int(topic_match.group(1))
        classified_count = sum(paragraph.startswith("稿件类型：") for paragraph in paragraphs)
        if classified_count != reported_topics:
            raise ValueError(
                f"DOCX article classifications do not match topic count: {classified_count}/{reported_topics}"
            )
        if reported_topics > WORD_MAX_TOPICS:
            raise ValueError(
                f"DOCX topic count exceeds the Word cap of {WORD_MAX_TOPICS}: {reported_topics}"
            )
        word_labels = [
            paragraph[len("稿件类型："):].split("｜", 1)[0].strip()
            for paragraph in paragraphs if paragraph.startswith("稿件类型：")
        ]
        unexpected = [label for label in word_labels if label not in WORD_CLASS_LABELS]
        if unexpected:
            raise ValueError(
                f"DOCX contains article classes that do not generate Word: {', '.join(sorted(set(unexpected)))}"
            )
        if expected_topics is not None and reported_topics != expected_topics:
            raise ValueError(
                f"DOCX topic count does not match SQLite Word-eligible topics: {reported_topics}/{expected_topics}"
            )
        fact_count = 0
        native_bullets = 0
        hyphen_items = 0
        for paragraph in document.findall(f".//{{{W}}}p"):
            ppr = paragraph.find(f"{{{W}}}pPr")
            style = ppr.find(f"{{{W}}}pStyle") if ppr is not None else None
            numbering = ppr.find(f"{{{W}}}numPr") if ppr is not None else None
            if (style is not None and style.attrib.get(f"{{{W}}}val") == "ListBullet") or numbering is not None:
                native_bullets += 1
            text = "".join(paragraph.itertext()).strip()
            if not text.startswith("- "):
                continue
            hyphen_items += 1
            conclusion, separator, data = text[2:].partition("：")
            if separator == "：":
                fact_count += 1
                if not 2 <= len(conclusion) <= 10 or not data.strip():
                    raise ValueError(f"invalid fact paragraph format: {text}")
                if not all("\u3400" <= char <= "\u9fff" for char in conclusion):
                    raise ValueError(f"invalid fact conclusion: {conclusion}")
        if native_bullets:
            raise ValueError(f"DOCX contains native bullet paragraphs: {native_bullets}")
        zero_topic_report = (
            "形成0条报送选题" in document_text
            and (
                "本批材料没有达到网易财经报送标准的选题。" in document_text
                or "资讯小稿仅展示于前端，不生成Word" in document_text
            )
        )
        if fact_count == 0 and not zero_topic_report:
            raise ValueError("DOCX has no '- conclusion: data' fact paragraphs")
    return {
        "complete": True,
        "exists": True,
        "notes": 0,
        "superscript": 0,
        "subscript": 0,
        "native_bullets": native_bullets,
        "hyphen_items": hyphen_items,
        "sources_section": True,
        "fact_paragraphs": fact_count,
        "classified_topics": classified_count,
        "reported_topics": reported_topics,
    }


def validate_web(path: Path, docx: Path, xlsx: Path, db: Path) -> dict:
    index = path / "index.html"
    audit = path / "audit.html"
    missing = [str(item) for item in (index, audit) if not item.is_file()]
    if missing:
        raise ValueError(f"web dashboard missing files: {missing}")
    text = index.read_text(encoding="utf-8")
    expected = [docx.name, xlsx.name, db.name]
    absent = [name for name in expected if name not in text]
    if absent:
        raise ValueError(f"web dashboard missing delivery links: {absent}")
    forbidden = ["IT之家"]
    hits = [value for value in forbidden if value in text or value in audit.read_text(encoding="utf-8")]
    if hits:
        raise ValueError(f"web dashboard contains forbidden source expansion text: {hits}")
    return {"complete": True, "index": str(index), "audit": str(audit), "delivery_links": expected}


def validate_editorial_group_artifacts(path: Path, required: bool) -> dict:
    if not required:
        return {"complete": True, "mode": "legacy", "files": {}}
    names = {
        "groups": "deepseek-editorial-groups.json",
        "grouping_audit": "deepseek-editorial-grouping-audit.json",
        "dispositions": "deepseek-editorial-dispositions.json",
        "disposition_audit": "deepseek-editorial-disposition-audit.json",
    }
    files = {key: path / name for key, name in names.items()}
    missing = [str(file) for file in files.values() if not file.is_file()]
    if missing:
        raise ValueError(f"DeepSeek editorial grouping artifacts are missing: {missing}")
    groups = json.loads(files["groups"].read_text(encoding="utf-8"))
    dispositions = json.loads(files["dispositions"].read_text(encoding="utf-8"))
    audit = json.loads(files["disposition_audit"].read_text(encoding="utf-8"))
    material_grouping = groups.get("material_grouping") or []
    disposition_rows = dispositions.get("editorial_material_dispositions") or []
    if len(material_grouping) != len(disposition_rows):
        raise ValueError("DeepSeek editorial grouping and disposition counts do not match")
    if audit.get("all_drop_decisions_are_high_confidence_hard_gates") is not True:
        raise ValueError("DeepSeek editorial drop audit did not pass")
    if audit.get("agent_review_scope") != "promote_groups_only":
        raise ValueError("DeepSeek editorial audit has an unexpected Agent review scope")
    return {
        "complete": True,
        "mode": "grouped",
        "grouped_materials": len(material_grouping),
        "candidate_groups": len(groups.get("candidate_groups") or []),
        "files": {key: str(file) for key, file in files.items()},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True)
    parser.add_argument("--xlsx", required=True)
    parser.add_argument("--docx", required=True)
    parser.add_argument("--web-dir", required=True)
    args = parser.parse_args()
    db, xlsx, docx = Path(args.db), Path(args.xlsx), Path(args.docx)
    sqlite_result = validate_db(db)
    result = {
        "sqlite": sqlite_result,
        "xlsx": validate_xlsx(xlsx),
        "docx": validate_docx(docx, expected_topics=sqlite_result["word_eligible"]),
        "web": validate_web(Path(args.web_dir), docx, xlsx, db),
        "editorial_grouping": validate_editorial_group_artifacts(
            Path(args.web_dir), required=sqlite_result["grouped_editorial_mode"]
        ),
    }
    result["failures"] = list(result["sqlite"].get("failures", []))
    result["complete"] = not result["failures"] and all(
        section.get("complete") is True for section in result.values() if isinstance(section, dict)
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if not result["complete"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
