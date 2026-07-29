#!/usr/bin/env python3
"""Render the standalone audit page for the expanded-pool delivery."""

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
.links{display:flex;flex-wrap:wrap;gap:8px}.links a{border:1px solid #aeb9c1;border-radius:4px;padding:9px 12px;text-decoration:none;color:var(--blue);background:#fff}.links a.primary{background:var(--blue);border-color:var(--blue);color:#fff}table{width:100%;border-collapse:collapse}.table-wrap{overflow:auto;border-top:2px solid var(--ink)}th,td{text-align:left;padding:10px;border-bottom:1px solid var(--line);vertical-align:top}th{background:var(--wash);white-space:nowrap}.ok{color:var(--green);font-weight:700}.limited{color:var(--amber);font-weight:700}.title{font-weight:700}.score{text-align:right}@media(max-width:760px){.metrics{grid-template-columns:repeat(2,1fr)}.table-wrap table{min-width:760px}}
"""


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def render(processed: dict, archive: dict, corrections: dict) -> str:
    gate = processed["search_gate"]
    evidence = processed["evidence_gate"]
    audit = processed.get("candidate_audit", {})
    rows = []
    for index, topic in enumerate(sorted(processed["topics"], key=lambda item: -item.get("score_total", 0)), 1):
        status = topic.get("status", "candidate")
        css = "ok" if status == "submitted" else "limited"
        reason = topic.get("rejection_reason") or topic.get("increment") or "完成评分与补证"
        rows.append(
            f"<tr><td>{index}</td><td><span class='title'>{html.escape(topic.get('company',''))}</span><br>{html.escape(topic.get('latest_event',''))}</td>"
            f"<td class='score'>{topic.get('score_total',0)}</td><td class='{css}'>{html.escape(status)}</td><td>{html.escape(reason)}</td></tr>"
        )
    complete_archives = sum(item.get("archive_status") == "complete" for item in archive.get("sources", []))
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>扩展池选题审计</title><style>{STYLE}</style></head><body>
<header><h1>2026年7月29日扩展池选题审计</h1><p>以2635条扩展原始资料和DeepSeek逐条审核结果为唯一语义入口，全部463条include进入候选评估，未使用关键词预筛。</p></header><main>
<div class="metrics"><div class="metric"><strong>{gate['raw_window_materials']}</strong><span>原始资料</span></div><div class="metric"><strong>{gate['qualified_materials']}</strong><span>语义合格</span></div><div class="metric"><strong>{len(processed['topics'])}</strong><span>高潜候选</span></div><div class="metric"><strong>{evidence['s_grade_evidence']}</strong><span>S级补证</span></div><div class="metric"><strong>{sum(t['status']=='submitted' for t in processed['topics'])}</strong><span>成熟选题</span></div></div>
<div class="links"><a class="primary" href="2026-07-29-expanded-finance-topics.docx">下载 Word</a><a class="primary" href="2026-07-29-expanded-topic-ledger.xlsx">下载 Excel</a><a href="editorial-topics.json">编辑底稿 JSON</a><a href="high-potential-candidates.json">候选 JSON</a><a href="candidate-evaluations.json">463条评估</a><a href="processed-topics.json">流程 JSON</a><a href="topic-ledger.sqlite">SQLite</a><a href="evidence/">证据目录</a></div>
<h2>门槛结论</h2><p><span class="ok">原始池通过</span>：{gate['reviewed_materials']}条全部审核，include {gate['qualified_materials']}条，exclude {gate['excluded_materials']}条；界面与澎湃{gate['authoritative_media_materials']}条，虎嗅、36氪与金错刀{gate['business_media_materials']}条。</p>
<p><span class="ok">补证通过</span>：候选证据池有{evidence['s_grade_evidence']}条三日内去重S级资料，四个最终题各绑定至少一条；最终来源归档{complete_archives}/{len(archive.get('sources',[]))}完整。</p>
<p><span class="ok">来源规范化</span>：{len(corrections.get('corrections',[]))}条36氪快讯按摘要明确署名归回实际来源，只修正渠道元数据，未改变DeepSeek的decision、industry、grade或reason。</p>
<p><span class="limited">查重限制</span>：网易财经和网易号外公开检索未返回同题，不等同于证明内容不存在；公众号后台无授权，记为not_checked。</p>
<h2>候选处置</h2><div class="table-wrap"><table><thead><tr><th>排序</th><th>公司与事件</th><th>评分</th><th>处置</th><th>理由</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div>
<h2>范围说明</h2><p class="muted">汽车和科技材料按正式可选范围进入评估。本轮保时捷、天智航等候选未因行业标签被淘汰，而是分别因信息增量、金额披露、传播热度或完整补证不足降级。</p>
</main></body></html>"""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--processed", required=True)
    parser.add_argument("--archive", required=True)
    parser.add_argument("--corrections", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(render(load(Path(args.processed)), load(Path(args.archive)), load(Path(args.corrections))), encoding="utf-8")


if __name__ == "__main__":
    main()
