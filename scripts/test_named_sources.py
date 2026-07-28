#!/usr/bin/env python3
"""Test the five required editorial sources concurrently and keep per-site evidence."""

from __future__ import annotations

import argparse
import asyncio
import html
import json
import re
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

SHANGHAI = ZoneInfo("Asia/Shanghai")
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; FinanceTopicOps/1.0)"}
RELEVANCE_TERMS = (
    "食品", "饮料", "餐饮", "咖啡", "茶饮", "糖水", "零食", "乳品", "奶粉",
    "白酒", "啤酒", "葡萄酒", "美妆", "护肤", "日化", "清洁", "服装", "鞋服",
    "医药", "药店", "医院", "药监局", "说明书", "基因编辑", "治疗", "结肠癌", "减重",
    "零售", "门店", "商超", "炒货", "烘焙", "面霜", "化妆品", "鞋款", "消费品",
    "茅台", "瑞幸", "蜜雪冰城", "沃尔玛", "亚马逊", "希音", "匡威", "HBN",
)


@dataclass
class SourceResult:
    source: str
    status: str = "ok"
    duration_ms: int = 0
    queries: list[str] = field(default_factory=list)
    returned_count: int = 0
    accepted_count: int = 0
    error: str | None = None
    items: list[dict[str, Any]] = field(default_factory=list)


def fetch(url: str, **kwargs: Any) -> requests.Response:
    headers = dict(HEADERS)
    headers.update(kwargs.pop("headers", {}))
    response = requests.get(url, headers=headers, timeout=25, **kwargs)
    response.raise_for_status()
    return response


def in_window(stamp: datetime, search_day: date) -> bool:
    local = stamp.astimezone(SHANGHAI).date() if stamp.tzinfo else stamp.date()
    return search_day - timedelta(days=3) <= local <= search_day


def relevant(text: str) -> bool:
    return any(term in text for term in RELEVANCE_TERMS)


def deduplicate(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    unique: dict[str, dict[str, Any]] = {}
    for item in items:
        key = str(item.get("url") or f"{item.get('title')}|{item.get('published_at')}")
        unique.setdefault(key, item)
    return list(unique.values())


def timed_test(source: str, function: Callable[[date], SourceResult], search_day: date) -> SourceResult:
    started = time.perf_counter()
    try:
        result = function(search_day)
    except Exception as exc:  # A failed site must not cancel the other concurrent tasks.
        result = SourceResult(source=source, status="error", error=str(exc))
    result.duration_ms = round((time.perf_counter() - started) * 1000)
    result.accepted_count = len(result.items)
    return result


def test_jiemian(search_day: date) -> SourceResult:
    categories = {
        "消费": 31, "时尚": 68, "医药": 472, "食品": 845, "酒业": 676,
        "零售": 847, "美妆": 838, "餐饮": 848, "美食美酒": 865,
    }
    result = SourceResult(source="界面新闻", queries=[*categories, "站内搜索：食品"])
    search_items: list[dict[str, Any]] = []
    search_url = "https://a.jiemian.com/index.php?m=search&a=index&msg=%E9%A3%9F%E5%93%81"
    search_soup = BeautifulSoup(fetch(search_url).text, "html.parser")
    search_rows = search_soup.select(".news-view")
    for row in search_rows:
        link = row.select_one('h3 a[href*="/article/"]')
        date_node = row.select_one(".news-footer .date")
        if not link or not date_node:
            continue
        try:
            stamp = datetime.strptime(date_node.get_text(" ", strip=True), "%Y/%m/%d %H:%M").replace(tzinfo=SHANGHAI)
        except ValueError:
            continue
        title = link.get("title") or link.get_text(" ", strip=True)
        if in_window(stamp, search_day) and relevant(str(title)):
            search_items.append({
                "title": str(title), "url": link.get("href", ""),
                "published_at": stamp.isoformat(timespec="minutes"),
                "query": "站内搜索：食品", "grade": "C",
            })

    def parse_category(entry: tuple[str, int]) -> tuple[int, list[dict[str, Any]]]:
        name, category_id = entry
        url = f"https://www.jiemian.com/lists/{category_id}.html"
        soup = BeautifulSoup(fetch(url).text, "html.parser")
        rows = soup.select(".card-list")
        accepted: list[dict[str, Any]] = []
        for row in rows:
            link = row.select_one('a[href*="/article/"]')
            title_node = row.select_one(".card-list__title")
            date_node = row.select_one(".news-footer__date")
            if not link or not title_node or not date_node:
                continue
            match = re.search(r"(\d{2})/(\d{2})\s+(\d{2}):(\d{2})", date_node.get_text(" ", strip=True))
            if not match:
                continue
            month, day_value, hour, minute = map(int, match.groups())
            stamp = datetime(search_day.year, month, day_value, hour, minute, tzinfo=SHANGHAI)
            if in_window(stamp, search_day):
                accepted.append({
                    "title": title_node.get_text(" ", strip=True),
                    "url": urllib.parse.urljoin(url, link.get("href", "")),
                    "published_at": stamp.isoformat(timespec="minutes"),
                    "query": name,
                    "grade": "A",
                })
        return len(rows), accepted

    with ThreadPoolExecutor(max_workers=6) as pool:
        parsed = list(pool.map(parse_category, categories.items()))
    result.returned_count = len(search_rows) + sum(count for count, _ in parsed)
    result.items = deduplicate(search_items + [item for _, items in parsed for item in items])
    return result


def test_thepaper(search_day: date) -> SourceResult:
    result = SourceResult(source="澎湃新闻", queries=["财经频道分页API"])
    endpoint = "https://api.thepaper.cn/contentapi/nodeCont/getByChannelId"
    cursor = int((datetime.now(SHANGHAI)).timestamp() * 1000)
    rows: list[dict[str, Any]] = []
    for _ in range(10):
        payload = {
            "channelId": 25951, "excludeContIds": [], "listRecommendIds": [],
            "pageSize": 20, "startTime": cursor,
        }
        response = requests.post(
            endpoint, json=payload,
            headers={**HEADERS, "Client-Type": "1", "Content-Type": "application/json"},
            timeout=25,
        )
        response.raise_for_status()
        data = response.json().get("data") or {}
        page = data.get("list") or []
        rows.extend(page)
        if not page or not data.get("hasNext"):
            break
        cursor = int(data.get("startTime") or min(int(row["pubTimeLong"]) for row in page) - 1)
        oldest = datetime.fromtimestamp(min(int(row["pubTimeLong"]) for row in page) / 1000, SHANGHAI)
        if oldest.date() < search_day - timedelta(days=3):
            break
    result.returned_count = len(rows)
    accepted = []
    for row in rows:
        stamp = datetime.fromtimestamp(int(row.get("pubTimeLong", 0)) / 1000, SHANGHAI)
        title = BeautifulSoup(str(row.get("name") or ""), "html.parser").get_text(" ", strip=True)
        if in_window(stamp, search_day) and relevant(title):
            accepted.append({
                "title": title,
                "url": f"https://www.thepaper.cn/newsDetail_forward_{row.get('contId')}",
                "published_at": stamp.isoformat(timespec="seconds"),
                "query": "财经频道分页API",
                "grade": "A",
            })
    result.items = deduplicate(accepted)
    return result


def test_huxiu(search_day: date) -> SourceResult:
    channels = {"商业消费": 103, "医疗": 120, "健康": 118}
    result = SourceResult(source="虎嗅", queries=list(channels))
    article_urls: set[str] = set()
    for channel_id in channels.values():
        soup = BeautifulSoup(fetch(f"https://www.huxiu.com/channel/{channel_id}.html").text, "html.parser")
        for link in soup.select('a[href*="/article/"]'):
            url = urllib.parse.urljoin("https://www.huxiu.com", link.get("href", ""))
            if re.search(r"/article/\d+\.html", url):
                article_urls.add(url.split("?", 1)[0])
    result.returned_count = len(article_urls)

    def parse_article(url: str) -> dict[str, Any] | None:
        soup = BeautifulSoup(fetch(url).text, "html.parser")
        time_node = soup.select_one('meta[property="article:published_time"]')
        title_node = soup.select_one('meta[property="og:title"]') or soup.select_one("title")
        if not time_node or not time_node.get("content") or not title_node:
            return None
        stamp = datetime.fromisoformat(str(time_node["content"]).replace("Z", "+00:00"))
        title = str(title_node.get("content") or title_node.get_text(" ", strip=True))
        if not in_window(stamp, search_day) or not relevant(title):
            return None
        return {
            "title": title, "url": url, "published_at": stamp.isoformat(timespec="seconds"),
            "query": "商业消费/医疗/健康", "grade": "B",
        }

    with ThreadPoolExecutor(max_workers=6) as pool:
        parsed = list(pool.map(parse_article, sorted(article_urls)))
    result.items = deduplicate([item for item in parsed if item])
    return result


def test_36kr(search_day: date) -> SourceResult:
    result = SourceResult(source="36氪", queries=["消费频道"])
    page = fetch("https://36kr.com/information/happy_life/").text
    marker = "window.initialState="
    start = page.index(marker) + len(marker)
    state, _ = json.JSONDecoder().raw_decode(page[start:])
    rows = state["information"]["informationList"]["itemList"]
    result.returned_count = len(rows)
    accepted = []
    for row in rows:
        material = row.get("templateMaterial") or {}
        stamp = datetime.fromtimestamp(int(material.get("publishTime", 0)) / 1000, SHANGHAI)
        title = str(material.get("widgetTitle") or "")
        summary = str(material.get("summary") or "")
        if in_window(stamp, search_day) and relevant(f"{title} {summary}"):
            accepted.append({
                "title": title,
                "url": f"https://36kr.com/p/{row.get('itemId')}",
                "published_at": stamp.isoformat(timespec="seconds"),
                "query": "消费频道",
                "grade": "B" if material.get("authorName") == "36氪" else "C",
                "author": material.get("authorName"),
            })
    result.items = deduplicate(accepted)
    return result


def test_jincuodao(search_day: date) -> SourceResult:
    queries = ["金错刀", "金错刀 新消费", "金错刀 品牌", "金错刀 零售"]
    result = SourceResult(source="金错刀", queries=queries)
    accepted: list[dict[str, Any]] = []
    for query in queries:
        url = "https://weixin.sogou.com/weixin?" + urllib.parse.urlencode({"type": 2, "query": query})
        soup = BeautifulSoup(fetch(url).text, "html.parser")
        rows = soup.select("ul.news-list li")
        result.returned_count += len(rows)
        for row in rows:
            title_node = row.select_one("h3 a")
            account_node = row.select_one(".s-p .all-time-y2")
            script_node = row.select_one(".s-p .s2 script")
            if not title_node or not account_node or not script_node:
                continue
            match = re.search(r"timeConvert\(['\"]?(\d+)", script_node.get_text(" ", strip=True))
            if not match:
                continue
            account = account_node.get_text(" ", strip=True)
            stamp = datetime.fromtimestamp(int(match.group(1)), SHANGHAI)
            if not account.startswith("金错刀") or not in_window(stamp, search_day):
                continue
            accepted.append({
                "title": title_node.get_text(" ", strip=True),
                "url": urllib.parse.urljoin("https://weixin.sogou.com", title_node.get("href", "")),
                "published_at": stamp.isoformat(timespec="seconds"),
                "query": query,
                "grade": "C",
                "author": account,
            })
    result.items = deduplicate(accepted)
    return result


def render_html(payload: dict[str, Any]) -> str:
    rows = []
    details = []
    for result in payload["results"]:
        rows.append(
            "<tr>"
            f"<td>{html.escape(result['source'])}</td><td>{html.escape(result['status'])}</td>"
            f"<td>{result['returned_count']}</td><td>{result['accepted_count']}</td>"
            f"<td>{result['duration_ms']} ms</td><td>{html.escape(result['error'] or '')}</td></tr>"
        )
        item_rows = "".join(
            f"<li><a href=\"{html.escape(item['url'], quote=True)}\" target=\"_blank\">"
            f"{html.escape(item['title'])}</a><small>{html.escape(item['published_at'])} · {item['grade']}</small></li>"
            for item in result["items"]
        ) or "<li>四天窗口内无合格资料，已保留查询记录。</li>"
        details.append(f"<section><h2>{html.escape(result['source'])}</h2><ul>{item_rows}</ul></section>")
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>指定媒体逐站测试</title>
<style>body{{font:15px/1.55 system-ui,sans-serif;color:#202124;max-width:1120px;margin:32px auto;padding:0 20px}}h1{{font-size:26px}}table{{border-collapse:collapse;width:100%}}th,td{{border:1px solid #d8dce2;padding:9px;text-align:left}}th{{background:#f4f6f8}}section{{border-top:1px solid #ddd;margin-top:28px}}li{{margin:8px 0}}small{{display:block;color:#626970}}a{{color:#0758a6}}.meta{{color:#5f6368}}</style></head><body>
<h1>指定媒体逐站测试</h1><p class="meta">搜索日 {payload['search_date']}，窗口 {payload['window_start']} 至 {payload['search_date']}。五站并发执行，全部完成后统一汇总。</p>
<table><thead><tr><th>信源</th><th>状态</th><th>返回</th><th>四天内合格</th><th>耗时</th><th>错误</th></tr></thead><tbody>{''.join(rows)}</tbody></table>
<p>合计返回 {payload['total_returned']} 条，四天窗口内去重且符合行业范围 {payload['total_accepted']} 条。</p>{''.join(details)}</body></html>"""


async def run(search_day: date) -> dict[str, Any]:
    tests = (
        ("界面新闻", test_jiemian), ("澎湃新闻", test_thepaper), ("虎嗅", test_huxiu),
        ("36氪", test_36kr), ("金错刀", test_jincuodao),
    )
    results = await asyncio.gather(*(
        asyncio.to_thread(timed_test, source, function, search_day)
        for source, function in tests
    ))
    return {
        "search_date": search_day.isoformat(),
        "window_start": (search_day - timedelta(days=3)).isoformat(),
        "execution": "concurrent_per_source_then_join",
        "total_returned": sum(result.returned_count for result in results),
        "total_accepted": sum(result.accepted_count for result in results),
        "results": [asdict(result) for result in results],
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--search-date", default=datetime.now(SHANGHAI).date().isoformat())
    parser.add_argument("--output-dir", required=True)
    args = parser.parse_args()
    search_day = date.fromisoformat(args.search_date)
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    payload = asyncio.run(run(search_day))
    (output_dir / "source-tests.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (output_dir / "source-tests.html").write_text(render_html(payload), encoding="utf-8")
    print(json.dumps({
        "output": str(output_dir),
        "total_returned": payload["total_returned"],
        "total_accepted": payload["total_accepted"],
        "sources": {row["source"]: row["accepted_count"] for row in payload["results"]},
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
