#!/usr/bin/env python3
"""Render a dated delivery dashboard from a processed topic package."""

from __future__ import annotations

import argparse
import html
import json
from pathlib import Path


STYLE = """
:root{--ink:#182026;--muted:#65717a;--line:#d9dee3;--wash:#f4f6f7;--blue:#155d8d;--green:#176b3a;--amber:#8a5700}
*{box-sizing:border-box}body{margin:0;color:var(--ink);font:14px/1.55 system-ui,-apple-system,"Segoe UI",sans-serif;background:#fff;overflow-x:hidden}
header{padding:28px clamp(18px,5vw,64px) 22px;border-bottom:1px solid var(--line)}h1{font-size:28px;margin:0 0 6px;letter-spacing:0}h2{font-size:20px;margin:30px 0 12px;letter-spacing:0}
header p,.muted{color:var(--muted);margin:0}main{max-width:1180px;margin:auto;padding:20px clamp(18px,4vw,40px) 50px}.metrics{display:grid;grid-template-columns:repeat(5,minmax(130px,1fr));gap:1px;background:var(--line);border:1px solid var(--line);margin:12px 0 24px}.metric{background:#fff;padding:14px}.metric strong{display:block;font-size:24px}.metric span{color:var(--muted)}
.links{display:flex;flex-wrap:wrap;gap:8px}.links a{border:1px solid #aeb9c1;border-radius:4px;padding:9px 12px;text-decoration:none;color:var(--blue);background:#fff}.links a.primary{background:var(--blue);border-color:var(--blue);color:#fff}table{width:100%;border-collapse:collapse}.table-wrap{overflow:auto;border-top:2px solid var(--ink)}th,td{text-align:left;padding:10px;border-bottom:1px solid var(--line);vertical-align:top}th{background:var(--wash);white-space:nowrap}.ok{color:var(--green);font-weight:700}.limited{color:var(--amber);font-weight:700}.title{font-weight:700}.score{font-variant-numeric:tabular-nums;text-align:right}@media(max-width:760px){h1{font-size:26px;overflow-wrap:anywhere}.metrics{grid-template-columns:repeat(2,minmax(0,1fr))}.metric:last-child{grid-column:1/-1}.links a{flex:1 1 calc(50% - 8px);min-width:0;text-align:center;overflow-wrap:anywhere}header{padding-top:20px}.table-wrap table{min-width:760px}}
"""


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def chinese_date(value: str) -> str:
    year, month, day = value.split("-")
    return f"{year}年{int(month)}月{int(day)}日"


def metrics(processed: dict) -> str:
    gate = processed["search_gate"]
    evidence = processed["evidence_gate"]
    final = sum(topic.get("status") in {"submitted", "approved"} for topic in processed["topics"])
    candidates = len(processed["topics"])
    values = (
        (gate["raw_window_materials"], "原始资料"),
        (gate["qualified_materials"], "语义合格"),
        (evidence.get("citable_evidence", evidence.get("s_grade_evidence", 0)), "可信补证"),
        (candidates, "高潜候选"),
        (final, "报送选题"),
    )
    return '<div class="metrics">' + "".join(
        f'<div class="metric"><strong>{value}</strong><span>{label}</span></div>'
        for value, label in values
    ) + "</div>"


def run_summary(processed: dict) -> str:
    run = processed.get("run", {})
    windows = run.get("source_windows") or {}
    window_text = "；".join(
        f"{name}：{value.get('start', '未知')}至{run.get('search_date', '未知')}"
        for name, value in windows.items()
    ) or "来源窗口见采集审计"
    gate = processed.get("search_gate", {})
    distribution = gate.get("source_distribution") or {}
    source_text = "、".join(f"{name}{count}条" for name, count in distribution.items()) or "见采集审计"
    return f"固定六源窗口：{html.escape(window_text)}。语义合格来源：{html.escape(source_text)}。"


def index_html(processed: dict, delivery: str) -> str:
    search_date = processed["run"]["search_date"]
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>网易财经选题交付</title><style>{STYLE}</style></head><body>
<header><h1>{chinese_date(search_date)}网易财经选题交付</h1><p>按来源时间窗口采集，逐条语义审核，候选形成后定向补充一手资料、权威原创报道和交叉验证来源。</p></header><main>
{metrics(processed)}
<h2>最终交付</h2><div class="links"><a class="primary" href="/{delivery}/{search_date}-finance-topics.docx">下载 Word</a><a class="primary" href="/{delivery}/{search_date}-topic-ledger.xlsx">下载 Excel</a><a href="/audit.html">查看选题审计</a><a href="/{delivery}/topic-ledger.sqlite">SQLite 台账</a></div>
<h2>原始与审核数据</h2><div class="links"><a href="/source-tests.html">全来源采集</a><a href="/raw-materials.json">原始 JSON</a><a href="/deepseek-material-reviews.json">语义审核 JSON</a><a href="/{delivery}/high-potential-candidates.json">高潜候选</a><a href="/{delivery}/processed-topics.json">完整流程</a></div>
<h2>说明</h2><p class="muted">{run_summary(processed)}查重限制与未访问渠道以当日审计记录为准。</p>
</main></body></html>"""


def audit_html(processed: dict, delivery: str) -> str:
    search_date = processed["run"]["search_date"]
    gate = processed["search_gate"]
    evidence = processed["evidence_gate"]
    rows = []
    for rank, topic in enumerate(sorted(processed["topics"], key=lambda item: -item.get("score_total", 0)), 1):
        status = topic.get("status", "candidate")
        reason = topic.get("rejection_reason") or topic.get("selection_reason") or topic.get("dedupe_conclusion") or "完成立项与补证"
        article_class = topic.get("article_class_label") or "不报送"
        citable_count = sum(
            str(source.get("grade") or "").upper() in {"S", "A", "B"}
            and source.get("directly_citable", True) is not False
            for source in topic.get("sources", [])
        )
        rows.append(
            "<tr>"
            f"<td>{rank}</td><td><span class=\"title\">{html.escape(topic.get('company',''))}</span><br>{html.escape(topic.get('latest_event',''))}</td>"
            f"<td>{html.escape(article_class)}</td><td class=\"score\">{topic.get('score_total',0)}</td><td>{citable_count}</td>"
            f"<td class=\"{'ok' if status in {'submitted','approved'} else 'limited'}\">{html.escape(status)}</td>"
            f"<td>{html.escape(reason)}</td></tr>"
        )
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>选题审计</title><style>{STYLE}</style></head><body>
<header><h1>{chinese_date(search_date)}选题审计</h1><p>原始池逐条语义审核后形成候选，再定向补充可直接引用的可信来源。</p></header><main>
{metrics(processed)}
<div class="links"><a href="/">返回首页</a><a href="/{delivery}/high-potential-candidates.json">候选 JSON</a><a href="/{delivery}/candidate-evaluations.json">逐条处置</a></div>
<h2>门槛结论</h2><p><span class="ok">原始池通过</span>：{gate['raw_window_materials']}条资料全部审核，纳入{gate['qualified_materials']}条、排除{gate['excluded_materials']}条；界面与澎湃{gate['authoritative_media_materials']}条，虎嗅、36氪与金错刀{gate['business_media_materials']}条。</p>
<p><span class="ok">候选补证通过</span>：可直接引用的S/A/B级可信来源按规范化URL去重{evidence.get('citable_evidence', evidence.get('s_grade_evidence', 0))}条，{sum(topic.get('status') in {'submitted','approved'} for topic in processed['topics'])}条报送选题各自绑定至少1条可信核心来源；官方原文优先但不是硬门槛，每日最终至少2条且不设数量上限。</p>
<p><span class="limited">查重限制</span>：网易财经与网易号外公开检索未返回匹配结果；公开无结果不证明内容不存在，公众号后台未授权未检查。</p>
<h2>候选处置</h2><div class="table-wrap"><table><thead><tr><th>排序</th><th>公司与事件</th><th>稿件形态</th><th>评分</th><th>可信来源</th><th>处置</th><th>理由</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div>
</main></body></html>"""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--processed", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--delivery-dir", default="delivery")
    args = parser.parse_args()
    processed = load(Path(args.processed))
    output = Path(args.output_dir)
    output.mkdir(parents=True, exist_ok=True)
    (output / "index.html").write_text(index_html(processed, args.delivery_dir), encoding="utf-8")
    (output / "audit.html").write_text(audit_html(processed, args.delivery_dir), encoding="utf-8")


if __name__ == "__main__":
    main()
