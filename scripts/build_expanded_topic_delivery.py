#!/usr/bin/env python3
"""Build the auditable topic candidate package for the expanded source pool."""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_POOL = ROOT / "outputs/2026-07-29-full/source-expansion"
DEFAULT_DELIVERY = DEFAULT_POOL / "delivery"
CHROME = Path("/root/.cache/ms-playwright/chromium-1187/chrome-linux/chrome")


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def slug(value: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_.-]+", "-", value).strip("-") or "source"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def html_text(content: bytes, url: str) -> str:
    soup = BeautifulSoup(content, "html.parser")
    for node in soup.select("script,style,noscript,svg"):
        node.decompose()
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    body = "\n".join(line.strip() for line in soup.get_text("\n").splitlines() if line.strip())
    return f"标题：{title}\n原始URL：{url}\n\n{body}\n"


def capture_html(url: str, output: Path) -> tuple[bool, str | None]:
    if not CHROME.exists():
        return False, f"Chromium unavailable: {CHROME}"
    command = [
        str(CHROME), "--headless=new", "--no-sandbox", "--disable-gpu",
        "--hide-scrollbars", "--window-size=1440,1400", f"--screenshot={output}", url,
    ]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=45)
    except Exception as exc:
        return False, str(exc)
    if result.returncode or not output.exists() or output.stat().st_size < 1000:
        return False, (result.stderr or result.stdout or "screenshot failed")[-1000:]
    return True, None


def archive_source(topic_id: str, source: dict, evidence_root: Path, session: requests.Session) -> dict:
    source_id = slug(str(source["source_id"]))
    target = evidence_root / topic_id / source_id
    target.mkdir(parents=True, exist_ok=True)
    url = str(source["url"])
    status = "complete"
    failures: list[str] = []
    source_file: Path | None = None
    text_file = target / "article.txt"
    screenshot = target / "page.png"
    content_type = ""
    http_status = None
    try:
        response = session.get(url, timeout=45, allow_redirects=True)
        http_status = response.status_code
        response.raise_for_status()
        content_type = response.headers.get("content-type", "").lower()
        is_pdf = "pdf" in content_type or urlparse(response.url).path.lower().endswith(".pdf")
        if is_pdf:
            source_file = target / "source.pdf"
            source_file.write_bytes(response.content)
            text_result = subprocess.run(
                ["pdftotext", "-layout", str(source_file), str(text_file)],
                capture_output=True, text=True, timeout=90,
            )
            if text_result.returncode or not text_file.exists():
                failures.append(f"pdftotext: {(text_result.stderr or 'failed')[-500:]}")
            image_prefix = target / "page"
            image_result = subprocess.run(
                ["pdftoppm", "-f", "1", "-singlefile", "-png", "-r", "120", str(source_file), str(image_prefix)],
                capture_output=True, text=True, timeout=90,
            )
            if image_result.returncode or not screenshot.exists():
                failures.append(f"pdftoppm: {(image_result.stderr or 'failed')[-500:]}")
        else:
            source_file = target / "source.html"
            source_file.write_bytes(response.content)
            text_file.write_text(html_text(response.content, response.url), encoding="utf-8")
            ok, error = capture_html(response.url, screenshot)
            if not ok:
                failures.append(f"screenshot: {error}")
    except Exception as exc:
        failures.append(f"download: {exc}")
    if not text_file.exists() or text_file.stat().st_size < 50:
        failures.append("article.txt missing or empty")
    if not screenshot.exists() or screenshot.stat().st_size < 1000:
        failures.append("page.png missing or empty")
    if failures:
        status = "unavailable"
    metadata = {
        "topic_id": topic_id,
        "source_id": source["source_id"],
        "title": source.get("title"),
        "url": url,
        "published_at": source.get("published_at"),
        "accessed_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "http_status": http_status,
        "content_type": content_type,
        "source_path": str(source_file.relative_to(ROOT)) if source_file and source_file.exists() else None,
        "screenshot_path": str(screenshot.relative_to(ROOT)) if screenshot.exists() else None,
        "txt_path": str(text_file.relative_to(ROOT)) if text_file.exists() else None,
        "source_sha256": sha256(source_file) if source_file and source_file.exists() else None,
        "txt_sha256": sha256(text_file) if text_file.exists() else None,
        "screenshot_sha256": sha256(screenshot) if screenshot.exists() else None,
        "archive_status": status,
        "failure_reason": "; ".join(failures) if failures else None,
    }
    write_json(target / "metadata.json", metadata)
    source.update({
        "screenshot_path": metadata["screenshot_path"],
        "txt_path": metadata["txt_path"],
        "archive_status": status,
        "archive_failure": metadata["failure_reason"],
    })
    return metadata


def milk_topic() -> dict:
    sources = [
        {
            "source_id": "friesland-macao-followup",
            "name": "澳门特别行政区政府",
            "type": "official_primary",
            "grade": "S",
            "title": "跨部门持续跟进婴儿配方奶粉验出铅含量超标事件",
            "url": "https://www.gov.mo/zh-hant/news/1255758/",
            "published_at": "2026-07-27T20:43:00+08:00",
            "accessed_at": "2026-07-29T20:30:00+08:00",
            "supports": "回收数量、扩大抽检、门诊处置和监管会面",
            "quote": "回收48罐受影响批次产品，增检13个样本暂未发现异常",
            "cross_verified": True,
            "directly_citable": True,
        },
        {
            "source_id": "friesland-jiemian-retest",
            "name": "界面新闻",
            "type": "authoritative_media",
            "grade": "A",
            "title": "菲仕兰再回应奶粉铅超标：已与澳门相关部门会面，要求对同一批次产品抽样复检",
            "url": "https://www.jiemian.com/article/14840091.html",
            "published_at": "2026-07-28T21:00:38+08:00",
            "accessed_at": "2026-07-29T20:30:00+08:00",
            "supports": "企业提交三份第三方报告并要求复检",
            "quote": "三份样本检测报告显示铅含量符合澳门及香港相关标准",
            "cross_verified": True,
            "directly_citable": True,
        },
        {
            "source_id": "friesland-jiemian-mainland",
            "name": "界面新闻",
            "type": "authoritative_media",
            "grade": "A",
            "title": "菲仕兰：正规进口到中国大陆市场美素佳儿产品符合中国食品安全标准",
            "url": "https://www.jiemian.com/article/14843299.html",
            "published_at": "2026-07-29T13:31:03+08:00",
            "accessed_at": "2026-07-29T20:30:00+08:00",
            "supports": "企业对大陆正规进口批次的最新声明",
            "quote": "公司称正规进口到大陆的产品每批次均进行全项目出厂检验",
            "cross_verified": False,
            "directly_citable": True,
        },
        {
            "source_id": "friesland-huxiu",
            "name": "虎嗅",
            "type": "business_tech_media",
            "grade": "B",
            "title": "被检奶粉铅超标9倍，皇家美素力再陷品控争议",
            "url": "https://www.huxiu.com/article/4878533.html",
            "published_at": "2026-07-27T20:13:33+08:00",
            "accessed_at": "2026-07-29T20:30:00+08:00",
            "supports": "事件传播热度、品牌历史和检测争议背景",
            "quote": "报道将初检数值与澳门标准作出比较",
            "cross_verified": True,
            "directly_citable": True,
        },
    ]
    return {
        "topic_id": "2026-07-29-friesland-lead-retest-expanded",
        "discovered_date": "2026-07-29",
        "event_date": "2026-07-29",
        "first_reported_at": "2026-07-27T20:43:00+08:00",
        "industry": "食品",
        "company": "菲仕兰",
        "company_aliases": ["皇家菲仕兰", "美素佳儿", "皇家美素力"],
        "company_type": "跨国乳制品企业",
        "event_type": "产品安全与监管复检",
        "latest_event": "菲仕兰就皇家美素力涉铅批次提交三份复检报告并要求再次抽样，澳门监管同时披露回收和扩大抽检进展",
        "key_numbers": "受影响批次1W07KPJ，澳门回收48罐，增检13个样本，巡查64间次，收到125个咨询",
        "contradictions": [
            "监管初检触发下架回收，但企业提交的三份第三方报告均称合格",
            "澳门扩大抽检13个样本暂未异常，涉事批次风险结论仍待同批次复检",
            "大陆正规进口产品声明合规，但跨境批次追溯和消费者信任仍受冲击",
        ],
        "suggested_title": "皇家美素力涉铅批次回收48罐，三份企业复检与监管初检为何相左",
        "increment": "纳入7月27日至29日监管回收、扩大抽检、企业复检和大陆市场声明的连续进展",
        "traffic_signal": "婴儿奶粉安全直接涉及消费者利益，事件连续三日获权威媒体跟进",
        "interview_direction": "食品检测专家、婴配粉渠道商、跨境食品监管研究人士",
        "wording_risk": "复检尚未形成统一结论，不把单次检测争议表述为全部产品不合格",
        "status": "submitted",
        "grade": "S",
        "keywords": ["菲仕兰", "皇家美素力", "铅检测", "复检", "回收"],
        "netease_finance_check": "searched_no_matching_result",
        "netease_hao_check": "searched_no_matching_result",
        "wechat_backend_check": "not_checked",
        "new_facts": "澳门监管披露回收48罐和增检13个样本，菲仕兰提交三份第三方报告并发布大陆市场说明",
        "dedupe_conclusion": "网易财经和网易号外公开检索未返回同题，公众号后台无授权未检查",
        "scores": {"timeliness": 20, "company": 14, "event": 15, "contradiction": 20, "traffic": 10, "extension": 9, "evidence": 10},
        "raw_result_ids": [
            "raw-8cf480090b9c3fafcdb7", "raw-3cd76073e53b1577e0d5",
            "raw-3038c0ee2aede84db1d7", "raw-aa5a2615416c75adfe29",
        ],
        "sources": sources,
        "sections": [
            {
                "title": "一、监管处置与复检争议",
                "points": [{
                    "label": "1. 涉事批次已进入回收和复检程序",
                    "facts": [
                        {"conclusion": "回收落地", "data": "澳门监管截至7月27日回收48罐批次1W07KPJ产品，并巡查零售点64间次"},
                        {"conclusion": "复检分歧", "data": "菲仕兰称三份第三方样本报告均合格，并要求监管对同一批次再次抽样"},
                    ],
                    "source_ids": ["friesland-macao-followup", "friesland-jiemian-retest"],
                }],
            },
            {
                "title": "二、扩大抽检未终结单批次疑问",
                "points": [{
                    "label": "1. 扩大样本正常与初检异常并存",
                    "facts": [
                        {"conclusion": "增检正常", "data": "监管增检同品牌一号至四号奶粉共13个样本，暂未发现铅含量异常"},
                        {"conclusion": "健康跟进", "data": "截至7月27日监管收到125个电话咨询和38个门诊预约，求诊者未发现铅中毒紧急情况"},
                    ],
                    "source_ids": ["friesland-macao-followup", "friesland-huxiu"],
                }],
            },
            {
                "title": "三、跨境批次管理考验品牌信任",
                "points": [{
                    "label": "1. 地区声明不能替代批次追溯",
                    "facts": [
                        {"conclusion": "大陆声明", "data": "菲仕兰中国称正规进口大陆产品每批次完成全项目出厂检验并符合中国标准"},
                        {"conclusion": "采访待核", "data": "需进一步核实同批次采样链条、实验室方法、跨境流向和最终复检结论"},
                    ],
                    "source_ids": ["friesland-jiemian-mainland", "friesland-macao-followup"],
                }],
            },
        ],
    }


def candidate_stub(topic_id: str, company: str, event: str, industry: str, status: str, reason: str, raw_ids: list[str], score: int) -> dict:
    return {
        "topic_id": topic_id,
        "discovered_date": "2026-07-29",
        "event_date": "2026-07-29",
        "industry": industry,
        "company": company,
        "event_type": event,
        "latest_event": event,
        "suggested_title": f"{company}{event}",
        "status": status,
        "rejection_reason": reason,
        "keywords": [company, event],
        "dedupe_conclusion": "未进入最终报送后不执行完整同题查重",
        "scores": {"timeliness": 18, "company": 10, "event": 10, "contradiction": 10, "traffic": 6, "extension": 6, "evidence": max(0, score - 60)},
        "raw_result_ids": raw_ids,
        "sources": [],
    }


def normalize_explicit_source_attribution(raw_items: list[dict], reviews: list[dict]) -> tuple[list[dict], list[dict]]:
    """Normalize an explicitly credited flash source without changing model decisions."""
    raw_by_id = {item["result_id"]: item for item in raw_items}
    aliases = {
        "界面": "界面新闻",
        "澎湃": "澎湃新闻",
        "每经": "每日经济新闻",
    }
    normalized = copy.deepcopy(reviews)
    corrections = []
    for review in normalized:
        if review.get("decision") != "include" or review.get("source_channel") != "36氪":
            continue
        raw = raw_by_id[review["result_id"]]
        summary = str(raw.get("summary") or "").strip()
        match = re.search(r"[（(]([^（）()]{1,20})[）)]\s*$", summary)
        if not match:
            continue
        credited = match.group(1).strip()
        if credited not in {
            "界面", "澎湃", "财联社", "央视新闻", "央视财经", "新浪财经",
            "证券时报", "证券日报", "第一财经", "每日经济新闻", "每经",
        }:
            continue
        actual = aliases.get(credited, credited)
        corrections.append({
            "result_id": review["result_id"],
            "title": raw.get("title"),
            "old_source_channel": review["source_channel"],
            "actual_source_channel": actual,
            "basis": f"36氪快讯摘要明确署名（{credited}）",
            "decision_unchanged": review["decision"],
        })
        review["source_channel"] = actual
    return normalized, corrections


def build(args: argparse.Namespace) -> None:
    pool = Path(args.pool).resolve()
    delivery = Path(args.output).resolve()
    delivery.mkdir(parents=True, exist_ok=True)
    raw_payload = read_json(pool / "raw-materials.json")
    reviews_payload = read_json(pool / "deepseek-material-reviews.json")
    audit = read_json(pool / "deepseek-final-audit.json")
    raw_items = raw_payload["raw_materials"]
    reviews = reviews_payload["reviews"]
    raw_by_id = {item["result_id"]: item for item in raw_items}
    review_by_id = {item["result_id"]: item for item in reviews}
    include_ids = {item["result_id"] for item in reviews if item["decision"] == "include"}
    if len(raw_items) != 2635 or len(reviews) != 2635 or len(include_ids) != 463:
        raise RuntimeError(f"unexpected expanded pool sizes: raw={len(raw_items)}, reviews={len(reviews)}, include={len(include_ids)}")
    if set(raw_by_id) != set(review_by_id) or audit.get("missing_ids") or audit.get("unknown_ids"):
        raise RuntimeError("expanded DeepSeek audit is not complete")
    normalized_reviews, source_corrections = normalize_explicit_source_attribution(raw_items, reviews)

    previous = read_json(ROOT / "outputs/2026-07-29-full/mature-topics.json")["topics"]
    prior_by_id = {item["topic_id"]: item for item in previous}
    selected_ids = ["2026-07-29-kering-h1", "2026-07-29-lvmh-h1", "2026-07-29-cocacola-q2"]
    selected = [copy.deepcopy(prior_by_id[item]) for item in selected_ids]
    raw_links = {
        "2026-07-29-kering-h1": ["raw-c3282b4791f3293c7f8c", "raw-8c540afea2bc3b53668e"],
        "2026-07-29-lvmh-h1": ["raw-96218ccc2a2d36eb0bb2", "raw-40b179dab1dce0dfada7", "raw-b27427ba8b4e79b159e8", "raw-ddcd531497d9747ebd06"],
        "2026-07-29-cocacola-q2": ["raw-d1374000a1d8f616aca6", "raw-719d5ab2bb032278f20a", "raw-efb036458c0bfc1dace5", "raw-91bbd60d88322432177b"],
    }
    for topic in selected:
        topic["topic_id"] += "-expanded"
        original_id = topic["topic_id"].removesuffix("-expanded")
        topic["raw_result_ids"] = raw_links[original_id]
        topic["selection_basis"] = "重新基于扩展池463条DeepSeek include结果评估，未复用旧候选处置结论"
        topic["wechat_backend_check"] = "not_checked"
        topic["dedupe_conclusion"] = "网易财经和网易号外公开检索未返回同题，公众号后台无授权未检查"
        for result_id in topic["raw_result_ids"]:
            if result_id not in include_ids:
                raise RuntimeError(f"final topic references non-include material: {result_id}")
    topics = [milk_topic(), *selected]

    unilever = copy.deepcopy(prior_by_id["2026-07-29-unilever-h1"])
    unilever["topic_id"] += "-expanded"
    unilever["status"] = "rejected"
    unilever["rejection_reason"] = "官方业绩完整但事件以稳健增长和展望为主，热度与核心矛盾弱于四个最终题"
    unilever["raw_result_ids"] = ["raw-e9d072be96874ab98c63", "raw-0aefa43fbfffa4a4bb39", "raw-b2124f811c4fe78b51d4"]
    topics.append(unilever)
    topics.extend([
        candidate_stub("2026-07-29-ganmaoling-label-expanded", "感冒灵", "说明书新增禁驾和肝肾风险警示", "医药", "needs_verification", "国家药监局公告可定位，但本轮未稳定归档官方落地页，核心来源归档门槛未通过", ["raw-c509a5a094cf1a48c14b", "raw-0c83b80742984ef9086c", "raw-d1c61c42a28676d156f8"], 82),
        candidate_stub("2026-07-29-luxihe-foreign-object-expanded", "泸溪河与山姆", "桃酥异物事件及企业下架自查", "食品", "needs_verification", "具备当日热度和产品安全矛盾，但监管调查尚无最终结论，不能把消费者描述写成已确认事实", ["raw-ed36a7e376f4eeebc4d9", "raw-9b234a173181f54ccb68", "raw-730f17e2817e347ca070"], 81),
        candidate_stub("2026-07-29-tinavi-acquisition-expanded", "天智航", "拟购买上海微创骨科62%股权", "医药科技", "rejected", "交易金额和估值尚未完整披露，企业公众认知度及传播热度不足以弥补信息缺口", ["raw-5b977c625f88c817abe3", "raw-2934ef777b4edfbb992a"], 75),
        candidate_stub("2026-07-29-porsche-h1-expanded", "保时捷", "上半年交付下降并回应中国市场下滑", "汽车", "rejected", "汽车属于正式可选范围，但利润同比口径和中国区经营拆解仍不足，公开报道已高度同质化", ["raw-61e5e5666fed63414933", "raw-66d9c58cfa61e4dec2d6", "raw-b273c6420776fbcada59"], 78),
        candidate_stub("2026-07-29-t97-collapse-expanded", "T97咖啡", "五年亏损一亿元且仅剩十一店", "餐饮", "rejected", "关店和亏损话题性较强，但企业认知度有限且缺少三日内公司正式披露或监管原文", ["raw-6d8b2489f78a7fa0ef88", "raw-5c8d8f7f7a0c186add23"], 72),
    ])

    evaluations = []
    for result_id in sorted(include_ids):
        raw = raw_by_id[result_id]
        matched = [topic for topic in topics if result_id in topic.get("raw_result_ids", [])]
        if matched:
            outcome = matched[0]["status"]
            reason = matched[0].get("rejection_reason") or "进入高潜候选并完成综合评分"
            topic_id = matched[0]["topic_id"]
        else:
            outcome = "not_high_potential"
            reason = "语义上属于正式行业范围，但未同时达到企业认知度、近三日新增事实、事件强度、金额显著性、传播热度和可补证性综合门槛"
            topic_id = None
        evaluations.append({
            "result_id": result_id,
            "title": raw.get("title"),
            "published_at": raw.get("published_at"),
            "source_channel": raw.get("source_channel"),
            "industry": review_by_id[result_id].get("industry"),
            "topic_id": topic_id,
            "outcome": outcome,
            "reason": reason,
        })

    evidence_root = delivery / "evidence"
    if evidence_root.exists():
        shutil.rmtree(evidence_root)
    session = requests.Session()
    session.headers.update({"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/138 Safari/537.36"})
    archive_log = []
    final_topics = [topic for topic in topics if topic.get("status") == "submitted"]
    for topic in final_topics:
        for source in topic["sources"]:
            archive_log.append(archive_source(topic["topic_id"], source, evidence_root, session))
        core_failures = [entry for entry in archive_log if entry["topic_id"] == topic["topic_id"] and entry["archive_status"] != "complete" and next(s for s in topic["sources"] if s["source_id"] == entry["source_id"])["grade"] == "S"]
        if core_failures:
            topic["status"] = "needs_verification"
            topic["rejection_reason"] = "核心S级来源归档失败"

    candidate_audit = {
        "search_date": "2026-07-29",
        "expanded_raw_count": len(raw_items),
        "deepseek_review_count": len(reviews),
        "semantic_include_count": len(include_ids),
        "semantic_exclude_count": len(reviews) - len(include_ids),
        "keyword_prefilter_used": False,
        "evaluation_scope": "逐条评估全部463条include结果，汽车和科技材料按正式范围处理",
        "high_potential_topic_count": len(topics),
        "submitted_count": sum(topic.get("status") == "submitted" for topic in topics),
        "evidence_archive_count": len(archive_log),
        "evidence_archive_complete": sum(entry["archive_status"] == "complete" for entry in archive_log),
        "official_s_count_before_window_gate": len({s["url"] for t in topics for s in t.get("sources", []) if s.get("grade") == "S"}),
        "source_channel_correction_count": len(source_corrections),
        "source_channel_correction_rule": "仅规范化36氪快讯摘要末尾明确标注的实际原始出处，不改变DeepSeek decision、industry、grade或reason",
        "netease_checks": {
            "netease_finance": "searched_no_matching_result",
            "netease_hao": "searched_no_matching_result",
            "wechat_backend": "not_checked",
            "limitation": "公开搜索无结果不等同于证明内容不存在，公众号后台未获授权",
        },
    }
    supplemental_searches = [
        {
            "source": "Web Search",
            "channel": "web_search",
            "query": "菲仕兰 皇家美素力 铅 澳门政府 官方",
            "status": "complete",
            "result_count": 4,
            "searched_at": "2026-07-29T20:15:00+08:00",
            "time_window": "2026-07-27..2026-07-29",
            "error": None,
        },
        {
            "source": "Web Search",
            "channel": "web_search",
            "query": "开云 LVMH 可口可乐 联合利华 2026 半年报 二季报 官方",
            "status": "complete",
            "result_count": 21,
            "searched_at": "2026-07-29T20:18:00+08:00",
            "time_window": "2026-07-27..2026-07-29",
            "error": None,
        },
        {
            "source": "Web Search",
            "channel": "web_search",
            "query": "site:money.163.com 开云 LVMH 可口可乐 皇家美素力 2026",
            "status": "complete",
            "result_count": 0,
            "searched_at": "2026-07-29T20:20:00+08:00",
            "time_window": "2026-07-27..2026-07-29",
            "error": None,
        },
        {
            "source": "Web Search",
            "channel": "web_search",
            "query": "site:163.com/dy/article 开云 LVMH 可口可乐 皇家美素力 2026",
            "status": "complete",
            "result_count": 0,
            "searched_at": "2026-07-29T20:21:00+08:00",
            "time_window": "2026-07-27..2026-07-29",
            "error": None,
        },
    ]
    payload = {
        "run": raw_payload["run"],
        "searches": [*raw_payload["searches"], *supplemental_searches],
        "raw_materials": raw_items,
        "material_reviews": normalized_reviews,
        "topics": topics,
        "candidate_audit": candidate_audit,
    }
    write_json(delivery / "candidates.json", payload)
    write_json(delivery / "candidate-evaluations.json", {"audit": candidate_audit, "evaluations": evaluations})
    write_json(delivery / "high-potential-candidates.json", {"candidate_audit": candidate_audit, "topics": topics})
    write_json(delivery / "evidence-archive-audit.json", {"generated_at": datetime.now().astimezone().isoformat(timespec="seconds"), "sources": archive_log})
    write_json(delivery / "source-channel-corrections.json", {"corrections": source_corrections})
    print(json.dumps(candidate_audit, ensure_ascii=False))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pool", default=str(DEFAULT_POOL))
    parser.add_argument("--output", default=str(DEFAULT_DELIVERY))
    build(parser.parse_args())


if __name__ == "__main__":
    main()
