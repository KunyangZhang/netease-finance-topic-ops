#!/usr/bin/env python3
"""Render a searchable standalone browser for semantic review results."""

from __future__ import annotations

import argparse
import html
import json
from collections import Counter
from pathlib import Path
from typing import Any


def load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def options(values: Counter[str], label: str) -> str:
    rows = [f'<option value="">{html.escape(label)}</option>']
    rows.extend(
        f'<option value="{html.escape(value, quote=True)}">{html.escape(value)} ({count})</option>'
        for value, count in sorted(values.items(), key=lambda pair: (-pair[1], pair[0]))
    )
    return "".join(rows)


def render(raw_payload: dict[str, Any], review_payload: dict[str, Any], audit: dict[str, Any]) -> str:
    materials = raw_payload.get("raw_materials") or []
    reviews = review_payload.get("reviews") or []
    by_id = {str(row.get("result_id") or ""): row for row in reviews}
    decisions = Counter(str(row.get("decision") or "unknown") for row in reviews)
    grades = Counter(str(row.get("grade") or "未评级") for row in reviews)
    sources = Counter(str(row.get("source_channel") or "未标注") for row in reviews)
    industries = Counter(str(row.get("industry") or "未归类") for row in reviews)
    table_rows: list[str] = []
    for item in materials:
        result_id = str(item.get("result_id") or "")
        review = by_id.get(result_id, {})
        decision = str(review.get("decision") or "missing")
        grade = str(review.get("grade") or "未评级")
        source = str(review.get("source_channel") or item.get("source_channel") or "未标注")
        industry = str(review.get("industry") or "未归类")
        text = " ".join(str(value or "") for value in (
            item.get("title"), item.get("summary"), review.get("reason"), source, industry,
        )).lower()
        table_rows.append(
            f'<tr data-decision="{html.escape(decision, quote=True)}" '
            f'data-grade="{html.escape(grade, quote=True)}" '
            f'data-source="{html.escape(source, quote=True)}" '
            f'data-industry="{html.escape(industry, quote=True)}" '
            f'data-text="{html.escape(text, quote=True)}">'
            f'<td><a href="{html.escape(str(item.get("url") or ""), quote=True)}" target="_blank" rel="noreferrer">{html.escape(str(item.get("title") or ""))}</a>'
            f'<p>{html.escape(str(item.get("summary") or ""))}</p><code>{html.escape(result_id)}</code></td>'
            f'<td><span class="badge {"include" if decision == "include" else "exclude"}">{html.escape(decision)}</span></td>'
            f'<td>{html.escape(industry)}</td><td>{html.escape(source)}</td><td>{html.escape(grade)}</td>'
            f'<td>{html.escape(str(review.get("reason") or "缺少审核记录"))}</td>'
            f'<td>{html.escape(str(item.get("published_at") or ""))}</td></tr>'
        )
    missing = len(materials) - len(by_id)
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>扩展新闻池 DeepSeek 语义审核</title><style>
:root{{--ink:#182026;--muted:#65717a;--line:#d8dee4;--wash:#f4f6f7;--blue:#155d8d;--green:#176b3a;--red:#a02b23}}
*{{box-sizing:border-box}}body{{margin:0;color:var(--ink);font:14px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}}header{{padding:26px clamp(16px,4vw,52px) 20px;border-bottom:1px solid var(--line)}}h1{{margin:0 0 6px;font-size:27px;letter-spacing:0}}header p,.muted{{margin:0;color:var(--muted)}}main{{padding:18px clamp(16px,4vw,52px) 44px}}.metrics{{display:flex;gap:28px;flex-wrap:wrap;margin-bottom:16px}}.metric strong{{display:block;font-size:25px}}.metric span{{color:var(--muted)}}.controls{{position:sticky;top:0;z-index:3;display:grid;grid-template-columns:minmax(240px,1fr) repeat(4,minmax(120px,190px));gap:8px;padding:12px 0;background:#fffffff2;backdrop-filter:blur(8px)}}input,select{{height:38px;border:1px solid #aeb8c0;border-radius:4px;background:#fff;padding:0 10px;min-width:0}}.table-wrap{{overflow:auto;border-top:2px solid var(--ink)}}table{{width:100%;border-collapse:collapse;min-width:1250px}}th,td{{padding:10px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}}th{{position:sticky;top:62px;background:var(--wash);z-index:2;white-space:nowrap}}td:first-child{{min-width:360px}}td:nth-child(6){{min-width:320px}}td p{{margin:5px 0;color:var(--muted);font-size:13px}}a{{color:var(--blue)}}code{{font-size:11px;color:var(--muted)}}.badge{{display:inline-block;padding:2px 7px;border-radius:3px;font-weight:700}}.include{{color:var(--green);background:#e7f4eb}}.exclude{{color:var(--red);background:#f8e9e7}}.hidden{{display:none}}@media(max-width:900px){{.controls{{grid-template-columns:1fr 1fr}}.controls input{{grid-column:1/-1}}}}
</style></head><body><header><h1>扩展新闻池 DeepSeek 语义审核</h1><p>独立审核扩展抓取池；模型只做行业相关性与信源评级，不用关键词、企业名气或目标比例决定纳入。</p></header><main>
<div class="metrics"><div class="metric"><strong>{len(materials)}</strong><span>输入资料</span></div><div class="metric"><strong>{decisions.get('include', 0)}</strong><span>include</span></div><div class="metric"><strong>{decisions.get('exclude', 0)}</strong><span>exclude</span></div><div class="metric"><strong>{audit.get('resumed_count', 0)}</strong><span>复用旧审核</span></div><div class="metric"><strong>{missing}</strong><span>缺失审核</span></div></div>
<p class="muted">模型：{html.escape(str(audit.get('model') or ''))}；处理时长：{html.escape(str(audit.get('duration_seconds') or ''))} 秒；请求：{html.escape(str(audit.get('request_count') or 0))}；输入/输出 tokens：{html.escape(str(audit.get('prompt_tokens') or 0))} / {html.escape(str(audit.get('completion_tokens') or 0))}。</p>
<div class="controls"><input id="q" type="search" placeholder="搜索标题、摘要、来源或理由"><select id="decision">{options(decisions, '全部决定')}</select><select id="grade">{options(grades, '全部等级')}</select><select id="source">{options(sources, '全部来源')}</select><select id="industry">{options(industries, '全部行业')}</select></div>
<div class="table-wrap"><table><thead><tr><th>资料</th><th>决定</th><th>行业</th><th>实际来源</th><th>等级</th><th>审核理由</th><th>发布时间</th></tr></thead><tbody id="rows">{''.join(table_rows)}</tbody></table></div></main>
<script>const q=document.querySelector('#q'),d=document.querySelector('#decision'),g=document.querySelector('#grade'),s=document.querySelector('#source'),i=document.querySelector('#industry'),rs=[...document.querySelectorAll('#rows tr')];function f(){{const t=q.value.trim().toLowerCase();for(const r of rs)r.classList.toggle('hidden',!!((t&&!r.dataset.text.includes(t))||(d.value&&r.dataset.decision!==d.value)||(g.value&&r.dataset.grade!==g.value)||(s.value&&r.dataset.source!==s.value)||(i.value&&r.dataset.industry!==i.value)))}}for(const e of[q,d,g,s,i])e.addEventListener(e===q?'input':'change',f);</script></body></html>"""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", required=True)
    parser.add_argument("--reviews", required=True)
    parser.add_argument("--audit", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        render(load(Path(args.raw)), load(Path(args.reviews)), load(Path(args.audit))),
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
