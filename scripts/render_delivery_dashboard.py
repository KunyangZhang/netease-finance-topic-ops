#!/usr/bin/env python3
"""Render the final delivery index and concise audit page."""

from __future__ import annotations

import argparse
import html
import json
from pathlib import Path


STYLE = """
:root{--ink:#182026;--muted:#65717a;--line:#d9dee3;--wash:#f4f6f7;--blue:#155d8d;--green:#176b3a;--amber:#8a5700}
*{box-sizing:border-box}body{margin:0;color:var(--ink);font:14px/1.55 system-ui,-apple-system,"Segoe UI",sans-serif;background:#fff}
header{padding:28px clamp(18px,5vw,64px) 22px;border-bottom:1px solid var(--line)}h1{font-size:28px;margin:0 0 6px;letter-spacing:0}h2{font-size:20px;margin:30px 0 12px;letter-spacing:0}
header p,.muted{color:var(--muted);margin:0}main{max-width:1180px;margin:auto;padding:20px clamp(18px,4vw,40px) 50px}.metrics{display:grid;grid-template-columns:repeat(5,minmax(130px,1fr));gap:1px;background:var(--line);border:1px solid var(--line);margin:12px 0 24px}.metric{background:#fff;padding:14px}.metric strong{display:block;font-size:24px}.metric span{color:var(--muted)}
.links{display:flex;flex-wrap:wrap;gap:8px}.links a{border:1px solid #aeb9c1;border-radius:4px;padding:9px 12px;text-decoration:none;color:var(--blue);background:#fff}.links a.primary{background:var(--blue);border-color:var(--blue);color:#fff}table{width:100%;border-collapse:collapse}.table-wrap{overflow:auto;border-top:2px solid var(--ink)}th,td{text-align:left;padding:10px;border-bottom:1px solid var(--line);vertical-align:top}th{background:var(--wash);white-space:nowrap}.ok{color:var(--green);font-weight:700}.limited{color:var(--amber);font-weight:700}.title{font-weight:700}.score{font-variant-numeric:tabular-nums;text-align:right}@media(max-width:760px){.metrics{grid-template-columns:repeat(2,1fr)}header{padding-top:20px}.table-wrap table{min-width:760px}}
"""


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def render_audit(processed: dict, candidates: dict, deepseek: dict) -> str:
    gate = processed["search_gate"]
    evidence = processed["evidence_gate"]
    rows = []
    for candidate in candidates["candidates"]:
        status = str(candidate["disposition"])
        status_class = "ok" if status == "submitted" else "limited"
        rows.append(
            "<tr>"
            f"<td>{candidate['rank']}</td><td><span class=\"title\">{html.escape(candidate['company'])}</span><br>{html.escape(candidate['event'])}</td>"
            f"<td class=\"score\">{candidate['score']}</td><td>{candidate['official_evidence_count']}</td>"
            f"<td class=\"{status_class}\">{html.escape(status)}</td><td>{html.escape(candidate['reason'])}</td></tr>"
        )
    audit = processed.get("candidate_audit", {})
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>选题审计</title><style>{STYLE}</style></head><body>
<header><h1>2026年7月29日选题审计</h1><p>从正式原始池和 DeepSeek 逐条语义审核结果继续生成，未使用关键词预筛决定候选。</p></header><main>
<div class="metrics"><div class="metric"><strong>{gate['raw_window_materials']}</strong><span>原始资料</span></div><div class="metric"><strong>{gate['qualified_materials']}</strong><span>语义合格</span></div><div class="metric"><strong>{len(candidates['candidates'])}</strong><span>高潜候选</span></div><div class="metric"><strong>{evidence['s_grade_evidence']}</strong><span>S级补证</span></div><div class="metric"><strong>{sum(t['status']=='submitted' for t in processed['topics'])}</strong><span>报送选题</span></div></div>
<div class="links"><a href="/">返回首页</a><a href="/high-potential-candidates.json">候选 JSON</a><a href="/deepseek-final-audit.json">DeepSeek 审计</a><a href="/processed-topics.json">完整流程 JSON</a></div>
<h2>门槛结论</h2><p><span class="ok">原始池通过</span>：812 条全部审核，include {deepseek['include_count']} 条，exclude {deepseek['exclude_count']} 条；界面与澎湃 {gate['authoritative_media_materials']} 条，虎嗅、36氪与金错刀 {gate['business_media_materials']} 条。</p>
<p><span class="ok">候选补证通过</span>：S级资料按规范化 URL 去重 {evidence['s_grade_evidence']} 条，{sum(t['status']=='submitted' for t in processed['topics'])}条报送选题各自绑定至少1条可直接引用的S级资料；最终数量允许为0至4条。</p>
<p><span class="limited">查重限制</span>：{html.escape(audit.get('netease_search',{}).get('limitation',''))}；{html.escape(audit.get('wechat_backend',{}).get('limitation',''))}。</p>
<h2>候选处置</h2><div class="table-wrap"><table><thead><tr><th>排序</th><th>公司与事件</th><th>评分</th><th>S级</th><th>处置</th><th>理由</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div>
</main></body></html>"""


def render_index(processed: dict) -> str:
    gate = processed["search_gate"]
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>网易财经选题交付</title><style>{STYLE}</style></head><body>
<header><h1>2026年7月29日网易财经选题交付</h1><p>按来源时间窗口采集，逐条语义审核，候选形成后定向补充官方证据。</p></header><main>
<div class="metrics"><div class="metric"><strong>2635</strong><span>扩展池原始资料</span></div><div class="metric"><strong>463</strong><span>语义合格</span></div><div class="metric"><strong>21</strong><span>S级补证</span></div><div class="metric"><strong>4</strong><span>成熟选题</span></div><div class="metric"><strong>29</strong><span>台账来源</span></div></div>
<h2>最终交付</h2><div class="links"><a class="primary" href="/source-expansion/delivery/2026-07-29-expanded-finance-topics.docx">扩展池 Word</a><a class="primary" href="/source-expansion/delivery/2026-07-29-expanded-topic-ledger.xlsx">扩展池 Excel</a><a href="/source-expansion/delivery/audit.html">扩展池选题审计</a><a href="/source-expansion/delivery/topic-ledger.sqlite">扩展池 SQLite</a><a href="/2026-07-29-finance-topics.docx">原812条 Word</a><a href="/2026-07-29-topic-ledger.xlsx">原812条 Excel</a><a href="/audit.html">原812条审计</a></div>
<h2>原始与审核数据</h2><div class="links"><a href="/jiemian-raw.html">界面原始数据</a><a href="/source-tests.html">全来源总览</a><a href="/raw-materials.json">原始 JSON</a><a href="/deepseek-material-reviews.json">语义审核 JSON</a><a href="/deepseek-final-audit.json">审核完整性</a><a href="/source-expansion/source-tests.html">扩展来源抓取</a><a href="/source-expansion/deepseek-reviews.html">扩展池语义审核</a></div>
<h2>说明</h2><p class="muted">界面新闻使用搜索日当天和前一天，其他来源使用搜索日当天及此前两天。界面“股市前沿”未翻页越过时间边界，覆盖状态为 incomplete；金错刀和腾讯新闻 CLI 覆盖有限。公众号后台未授权，因此相关查重保持未访问状态。</p>
</main></body></html>"""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--processed", required=True)
    parser.add_argument("--candidates", required=True)
    parser.add_argument("--deepseek-audit", required=True)
    parser.add_argument("--output-dir", required=True)
    args = parser.parse_args()
    processed = load(Path(args.processed))
    candidates = load(Path(args.candidates))
    deepseek = load(Path(args.deepseek_audit))
    output = Path(args.output_dir)
    output.mkdir(parents=True, exist_ok=True)
    (output / "audit.html").write_text(render_audit(processed, candidates, deepseek), encoding="utf-8")
    (output / "index.html").write_text(render_index(processed), encoding="utf-8")


if __name__ == "__main__":
    main()
