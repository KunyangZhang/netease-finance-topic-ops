#!/usr/bin/env python3
"""Render a searchable browser for the unreviewed Jiemian raw pool."""

from __future__ import annotations

import argparse
import html
import json
from collections import Counter
from pathlib import Path


def render(source_path: Path) -> str:
    payload = json.loads(source_path.read_text(encoding="utf-8"))
    result = next(row for row in payload["results"] if row["source"] == "界面新闻")
    items = result["items"]
    counts = Counter(str(item.get("query") or "未标注") for item in items)
    options = "".join(
        f'<option value="{html.escape(channel, quote=True)}">{html.escape(channel)} ({count})</option>'
        for channel, count in sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))
    )
    rows = "".join(
        "<tr "
        f'data-channel="{html.escape(str(item.get("query") or "未标注"), quote=True)}" '
        f'data-text="{html.escape((str(item.get("title") or "") + " " + str(item.get("summary") or "")).lower(), quote=True)}">'
        f'<td><a href="{html.escape(str(item.get("url") or ""), quote=True)}" target="_blank" rel="noreferrer">{html.escape(str(item.get("title") or ""))}</a>'
        f'<p>{html.escape(str(item.get("summary") or ""))}</p></td>'
        f'<td>{html.escape(str(item.get("query") or "未标注"))}</td>'
        f'<td>{html.escape(str(item.get("published_at") or ""))}</td>'
        f'<td><code>{html.escape(str(item.get("result_id") or ""))}</code></td></tr>'
        for item in items
    )
    count_chips = "".join(
        f"<span>{html.escape(channel)} <b>{count}</b></span>"
        for channel, count in sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))
    )
    data_href = source_path.name
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>界面新闻原始数据</title><style>
:root{{--ink:#182026;--muted:#687078;--line:#d9dee3;--paper:#fff;--wash:#f4f6f7;--accent:#b42318}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--paper);color:var(--ink);font:14px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}}
header{{border-bottom:1px solid var(--line);padding:24px clamp(16px,4vw,52px) 18px}}h1{{font-size:26px;margin:0 0 5px;letter-spacing:0}}
header p{{margin:0;color:var(--muted)}}main{{padding:18px clamp(16px,4vw,52px) 40px}}.metrics{{display:flex;gap:24px;flex-wrap:wrap;margin-bottom:18px}}
.metric strong{{font-size:25px;display:block}}.metric span,.note{{color:var(--muted)}}.controls{{position:sticky;top:0;background:#fffffff2;backdrop-filter:blur(8px);padding:12px 0;display:flex;gap:10px;z-index:2}}
input,select,a.button{{height:38px;border:1px solid #aeb6bd;border-radius:4px;background:#fff;padding:0 11px;color:var(--ink)}}input{{min-width:280px;flex:1}}a.button{{display:inline-flex;align-items:center;text-decoration:none}}
.channels{{display:flex;gap:7px;flex-wrap:wrap;margin:4px 0 16px}}.channels span{{background:var(--wash);padding:4px 7px;border-radius:3px;color:#394149}}
.table-wrap{{overflow:auto;border-top:2px solid var(--ink)}}table{{width:100%;border-collapse:collapse;min-width:920px}}th{{text-align:left;background:var(--wash);position:sticky;top:62px;z-index:1}}th,td{{padding:10px;border-bottom:1px solid var(--line);vertical-align:top}}
th:nth-child(2),td:nth-child(2){{width:110px}}th:nth-child(3),td:nth-child(3){{width:190px}}th:nth-child(4),td:nth-child(4){{width:195px}}td p{{margin:5px 0 0;color:var(--muted);font-size:13px}}
a{{color:#1b5c8a}}code{{font-size:12px}}.hidden{{display:none}}@media(max-width:700px){{.controls{{flex-wrap:wrap}}input{{min-width:100%;width:100%}}}}
</style></head><body><header><h1>界面新闻原始数据</h1><p>{result['window_start']} 至 {payload['search_date']}，仅搜索当天和前一天；采集后仅按 URL 去重，未做关键词筛选、行业筛选或子 agent 评价。</p></header>
<main><div class="metrics"><div class="metric"><strong>{len(items)}</strong><span>两天窗口原始记录</span></div><div class="metric"><strong>{len(counts)}</strong><span>有记录的频道入口</span></div><div class="metric"><strong>{result['returned_count']}</strong><span>页面解析总记录</span></div></div>
<p class="note">覆盖状态：{html.escape(str(result.get('status') or ''))}。{html.escape(str(result.get('coverage_note') or ''))}</p>
<div class="channels">{count_chips}</div><div class="controls"><input id="q" type="search" placeholder="搜索标题或摘要"><select id="channel"><option value="">全部频道 ({len(items)})</option>{options}</select><a class="button" href="{html.escape(data_href, quote=True)}">下载完整 JSON</a></div>
<div class="table-wrap"><table><thead><tr><th>标题与摘要</th><th>频道</th><th>发布时间</th><th>原始 ID</th></tr></thead><tbody id="rows">{rows}</tbody></table></div></main>
<script>const q=document.querySelector('#q'),c=document.querySelector('#channel'),rs=[...document.querySelectorAll('#rows tr')];function f(){{const t=q.value.trim().toLowerCase(),v=c.value;for(const r of rs)r.classList.toggle('hidden',!!((v&&r.dataset.channel!==v)||(t&&!r.dataset.text.includes(t))))}}q.addEventListener('input',f);c.addEventListener('change',f);</script></body></html>"""


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    source = Path(args.input)
    Path(args.output).write_text(render(source), encoding="utf-8")


if __name__ == "__main__":
    main()
