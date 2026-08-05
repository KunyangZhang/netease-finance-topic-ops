#!/usr/bin/env python3
"""Build the four-sheet editorial ledger when artifact-tool is unavailable."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.formatting.rule import ColorScaleRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.worksheet.table import Table, TableStyleInfo

HEADER_FILL = PatternFill("solid", fgColor="1F4E78")
HEADER_FONT = Font(name="Microsoft YaHei", size=10, bold=True, color="FFFFFF")
BODY_FONT = Font(name="Microsoft YaHei", size=10, color="1F2933")
THIN = Side(style="thin", color="C9D2D9")


def parsed(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    try:
        result = json.loads(value or "[]")
        return result if isinstance(result, list) else []
    except (TypeError, json.JSONDecodeError):
        return []


def prepare(sheet, headers: list[str], rows: list[list[Any]], table_name: str, widths: dict[int, int]) -> None:
    sheet.freeze_panes = "A2"
    sheet.sheet_view.showGridLines = False
    sheet.append(headers)
    for row in rows or [[""] * len(headers)]:
        sheet.append(row)
    for cell in sheet[1]:
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    sheet.row_dimensions[1].height = 30
    for row in sheet.iter_rows(min_row=2):
        for cell in row:
            cell.font = BODY_FONT
            cell.alignment = Alignment(vertical="center", wrap_text=True)
            cell.border = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
    for column, width in widths.items():
        sheet.column_dimensions[sheet.cell(1, column).column_letter].width = width
    ref = f"A1:{sheet.cell(sheet.max_row, len(headers)).coordinate}"
    table = Table(displayName=table_name, ref=ref)
    table.tableStyleInfo = TableStyleInfo(name="TableStyleMedium2", showRowStripes=True, showFirstColumn=False, showLastColumn=False)
    sheet.add_table(table)
    sheet.auto_filter.ref = ref


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    payload = json.loads(Path(args.input).read_text(encoding="utf-8"))
    workbook = Workbook()
    topic_sheet = workbook.active
    topic_sheet.title = "每日选题"
    source_sheet = workbook.create_sheet("信息来源")
    dedupe_sheet = workbook.create_sheet("历史去重库")
    config_sheet = workbook.create_sheet("配置与词表")

    topic_headers = [
        "选题ID", "发现日期", "事件时间", "首次报道时间", "行业", "公司标准名", "别名", "企业属性", "事件类型", "最新事件",
        "核心数字", "矛盾点1", "矛盾点2", "矛盾点3", "建议标题", "选题增量", "流量信号", "采访方向", "表述风险", "状态",
        "等级", "淘汰/驳回原因", "编辑反馈", "栏目", "成稿链接", "发布日期", "去重指纹", "语义摘要", "标准关键词", "相似度",
        "网易财经查重", "网易号外查重", "公众号后台查重", "新增事实", "去重结论", "人工覆盖理由", "时效", "企业主体", "事件强度", "矛盾点",
        "流量", "延展性", "证据完整度", "总分", "稿件类型", "稿件形态代码", "稿件形态", "写稿周期", "板块计划",
        "选题分流", "价值门槛", "快讯门槛", "五问回答", "分流理由", "资料覆盖", "证据问题",
    ]
    topic_rows = []
    for topic in payload.get("topics", []):
        contradictions = parsed(topic.get("contradictions_json"))
        topic_rows.append([
            topic.get("topic_id"), topic.get("discovered_date"), topic.get("event_date"), topic.get("first_reported_at"), topic.get("industry"), topic.get("company"),
            "、".join(parsed(topic.get("company_aliases_json"))), topic.get("company_type"), topic.get("event_type"), topic.get("latest_event"), topic.get("key_numbers"),
            *(contradictions + ["", "", ""])[:3], topic.get("suggested_title"), topic.get("increment_text"), topic.get("traffic_signal"), topic.get("interview_direction"),
            topic.get("wording_risk"), topic.get("status"), topic.get("grade"), topic.get("rejection_reason"), topic.get("editor_feedback"), topic.get("channel_name"),
            topic.get("article_url"), topic.get("published_date"), topic.get("fingerprint"), topic.get("semantic_summary"), "、".join(parsed(topic.get("keywords_json"))),
            float(topic.get("similarity") or 0), topic.get("netease_finance_check"), topic.get("netease_hao_check"), topic.get("wechat_backend_check"), topic.get("new_facts"),
            topic.get("dedupe_conclusion"), topic.get("override_reason"), topic.get("score_timeliness"), topic.get("score_company"), topic.get("score_event"),
            topic.get("score_contradiction"), topic.get("score_traffic"), topic.get("score_extension"), topic.get("score_evidence"), None,
            topic.get("article_type"), topic.get("article_class"), topic.get("article_class_label"), topic.get("writing_cycle"), topic.get("section_plan"),
            topic.get("story_route"), topic.get("selection_gate_json"), topic.get("quick_news_gate_json"),
            "；".join(parsed(topic.get("five_question_answers_json"))), topic.get("selection_reason"),
            "、".join(parsed(topic.get("research_coverage_json"))), "；".join(parsed(topic.get("research_questions_json"))),
        ])
    widths = {index: 14 for index in range(1, 57)}
    widths.update({1: 23, 6: 18, 10: 34, 11: 27, 12: 26, 13: 26, 14: 26, 15: 40, 16: 30, 18: 30, 19: 28, 27: 24, 28: 40, 29: 28, 34: 30, 35: 28, 46: 20, 47: 26, 49: 24, 52: 44, 53: 44, 54: 52, 55: 42, 56: 48})
    prepare(topic_sheet, topic_headers, topic_rows, "DailyTopicsTable", widths)
    if topic_rows:
        for row in range(2, len(topic_rows) + 2):
            topic_sheet.cell(row, 44, f"=SUM(AK{row}:AQ{row})")
            topic_sheet.cell(row, 30).number_format = "0.0%"
        topic_sheet.conditional_formatting.add(f"AR2:AR{len(topic_rows) + 1}", ColorScaleRule(start_type="min", start_color="F8696B", mid_type="percentile", mid_value=50, mid_color="FFEB84", end_type="max", end_color="63BE7B"))
        status_validation = DataValidation(type="list", formula1='"candidate,needs_verification,shortlisted,submitted,approved,published,rejected,duplicate,expired"')
        grade_validation = DataValidation(type="list", formula1='"S,A,B,C,D"')
        topic_sheet.add_data_validation(status_validation)
        topic_sheet.add_data_validation(grade_validation)
        status_validation.add(f"T2:T{len(topic_rows) + 1}")
        grade_validation.add(f"U2:U{len(topic_rows) + 1}")

    source_headers = ["来源ID", "选题ID", "来源名称", "类型", "等级", "原文标题", "URL", "发布时间", "抓取时间", "支持事实", "原文关键句", "文号", "交叉验证", "可直接引用", "资料层级", "来源角色", "主线用途", "关联说明", "报告期间", "当期核心触发"]
    source_rows = [[
        source.get("source_id"), source.get("topic_id"), source.get("name"), source.get("source_type"), source.get("grade"), source.get("title"), source.get("url"),
        source.get("published_at"), source.get("accessed_at"), source.get("supports"), source.get("quote_text"), source.get("document_no"),
        "是" if source.get("cross_verified") else "否", "是" if source.get("directly_citable") else "否",
        "、".join(parsed(source.get("material_layers_json"))), source.get("source_role"), source.get("source_use"), source.get("relevance_note"), source.get("period_label"),
        "是" if source.get("is_current_trigger") else "否",
    ] for source in payload.get("sources", [])]
    prepare(source_sheet, source_headers, source_rows, "SourcesTable", {1: 20, 2: 23, 3: 22, 4: 16, 5: 8, 6: 42, 7: 52, 8: 22, 9: 22, 10: 34, 11: 40, 12: 16, 13: 12, 14: 12, 15: 28, 16: 24, 17: 14, 18: 42, 19: 16, 20: 16})

    dedupe_headers = ["选题ID", "公司标准名", "事件类型", "事件时间", "去重指纹", "语义摘要", "标准关键词", "相似选题ID", "相似度", "网易财经查重", "网易号外查重", "公众号后台查重", "新增事实", "去重结论", "人工覆盖理由", "状态"]
    dedupe_rows = [[
        topic.get("topic_id"), topic.get("company"), topic.get("event_type"), topic.get("event_date"), topic.get("fingerprint"), topic.get("semantic_summary"),
        "、".join(parsed(topic.get("keywords_json"))), topic.get("similar_topic_id"), float(topic.get("similarity") or 0), topic.get("netease_finance_check"),
        topic.get("netease_hao_check"), topic.get("wechat_backend_check"), topic.get("new_facts"), topic.get("dedupe_conclusion"), topic.get("override_reason"), topic.get("status"),
    ] for topic in payload.get("topics", [])]
    prepare(dedupe_sheet, dedupe_headers, dedupe_rows, "DedupeTable", {1: 23, 2: 18, 3: 16, 4: 14, 5: 28, 6: 42, 7: 30, 8: 23, 9: 10, 10: 20, 11: 20, 12: 20, 13: 32, 14: 30, 15: 28, 16: 18})
    for row in range(2, len(dedupe_rows) + 2):
        dedupe_sheet.cell(row, 9).number_format = "0.0%"

    config_headers = ["类别", "值", "说明", "权重或上限"]
    config_rows = [
        ["行业", "食品、餐饮、酒水、饮料、美妆、日化、服装、医药、零售、汽车、科技", "允许的主要行业", ""],
        ["状态", "candidate / needs_verification / shortlisted / submitted / approved / published / rejected / duplicate / expired", "选题状态机", ""],
        ["来源等级", "S / A / B / C / D", "S为原始官方，D为社交线索", ""],
        ["评分", "时效", "当前报道与编辑处理时效", 20], ["评分", "企业主体", "消费领域全国知名或大众熟知", 15], ["评分", "事件强度", "关键动作和数字", 15],
        ["评分", "矛盾点", "可证实张力", 20], ["评分", "流量", "大众关注", 10], ["评分", "延展性", "数据与采访空间", 10], ["评分", "证据完整度", "每题至少一条可直接引用的S/A/B级可信核心来源", 10],
        ["否决项", "小众主体", "非消费领域或公众认知很弱的企业", "直接淘汰"],
    ]
    prepare(config_sheet, config_headers, config_rows, "ConfigTable", {1: 16, 2: 60, 3: 42, 4: 18})

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(output)
    print(json.dumps({"topics": len(topic_rows), "sources": len(source_rows), "output": str(output.resolve()), "engine": "openpyxl"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
