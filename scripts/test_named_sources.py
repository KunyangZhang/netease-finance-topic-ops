#!/usr/bin/env python3
"""Fetch the three-day raw-news pool from named media and Tencent News CLI."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import html
import json
import re
import subprocess
import time
import urllib.parse
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

SHANGHAI = ZoneInfo("Asia/Shanghai")
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; FinanceTopicOps/1.0)"}
MAX_PAGES = 30


@dataclass
class SourceResult:
    source: str
    window_days: int = 3
    window_start: str | None = None
    status: str = "ok"
    duration_ms: int = 0
    queries: list[str] = field(default_factory=list)
    returned_count: int = 0
    raw_window_count: int = 0
    pages_fetched: int = 0
    boundary_crossed: bool = False
    coverage_complete: bool = False
    oldest_fetched_at: str | None = None
    coverage_note: str | None = None
    error: str | None = None
    items: list[dict[str, Any]] = field(default_factory=list)


def fetch(url: str, **kwargs: Any) -> requests.Response:
    headers = dict(HEADERS)
    headers.update(kwargs.pop("headers", {}))
    response = requests.get(url, headers=headers, timeout=25, **kwargs)
    response.raise_for_status()
    return response


def window_start(search_day: date, days: int = 3) -> date:
    return search_day - timedelta(days=days - 1)


def in_window(stamp: datetime, search_day: date, days: int = 3) -> bool:
    local = stamp.astimezone(SHANGHAI).date() if stamp.tzinfo else stamp.date()
    return window_start(search_day, days) <= local <= search_day


def iso(stamp: datetime) -> str:
    return stamp.astimezone(SHANGHAI).isoformat(timespec="seconds")


def infer_year_stamp(text: str, search_day: date) -> datetime | None:
    relative = re.search(r"(今天|昨天)\s*(\d{1,2}):(\d{2})", text)
    if relative:
        label, hour, minute = relative.groups()
        target_day = search_day - timedelta(days=1 if label == "昨天" else 0)
        return datetime.combine(
            target_day, datetime.min.time(), tzinfo=SHANGHAI
        ).replace(hour=int(hour), minute=int(minute))
    match = re.search(r"(\d{2})/(\d{2})\s+(\d{2}):(\d{2})", text)
    if not match:
        return None
    month, day_value, hour, minute = map(int, match.groups())
    stamp = datetime(search_day.year, month, day_value, hour, minute, tzinfo=SHANGHAI)
    if stamp.date() > search_day:
        stamp = stamp.replace(year=search_day.year - 1)
    return stamp


def deduplicate(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    unique: dict[str, dict[str, Any]] = {}
    for item in items:
        raw_url = str(item.get("url") or "")
        parsed = urllib.parse.urlsplit(raw_url)
        clean_url = urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))
        key = clean_url or f"{item.get('title')}|{item.get('published_at')}"
        item["url"] = clean_url or raw_url
        item.setdefault("result_id", "raw-" + hashlib.sha256(key.encode()).hexdigest()[:20])
        unique.setdefault(key, item)
    return list(unique.values())


def timed_test(source: str, function: Callable[[date], SourceResult], search_day: date) -> SourceResult:
    started = time.perf_counter()
    try:
        result = function(search_day)
    except Exception as exc:
        result = SourceResult(source=source, status="error", error=str(exc), coverage_note="抓取任务异常")
    result.duration_ms = round((time.perf_counter() - started) * 1000)
    result.raw_window_count = len(result.items)
    return result


def jiemian_rows(markup: str, category: str, search_day: date) -> tuple[list[dict[str, Any]], list[datetime]]:
    soup = BeautifulSoup(markup, "html.parser")
    items: list[dict[str, Any]] = []
    stamps: list[datetime] = []
    for row in soup.select(".card-list"):
        link = row.select_one('a[href*="/article/"]')
        title_node = row.select_one(".card-list__title")
        date_node = row.select_one(".news-footer__date")
        if not link or not title_node or not date_node:
            continue
        stamp = infer_year_stamp(date_node.get_text(" ", strip=True), search_day)
        if stamp is None:
            continue
        stamps.append(stamp)
        if in_window(stamp, search_day, days=2):
            summary_node = row.select_one(".card-list__summary")
            author_node = row.select_one(".news-footer__author")
            items.append({
                "title": title_node.get_text(" ", strip=True),
                "url": urllib.parse.urljoin("https://www.jiemian.com", link.get("href", "")),
                "published_at": iso(stamp),
                "query": category, "source_channel": "界面新闻",
                "channel": "direct_site",
                "summary": summary_node.get_text(" ", strip=True) if summary_node else "",
                "author": author_node.get_text(" ", strip=True) if author_node else "",
            })
    return items, stamps


def jiemian_newsflash_rows(
    markup: str, channel: str, search_day: date
) -> tuple[list[dict[str, Any]], list[datetime]]:
    soup = BeautifulSoup(markup, "html.parser")
    items: list[dict[str, Any]] = []
    stamps: list[datetime] = []
    for row in soup.select(".columns-right-center__newsflash-item[data-time]"):
        link = row.select_one("h4 a[href]")
        if not link:
            continue
        try:
            stamp = datetime.fromtimestamp(int(row.get("data-time", "0")), SHANGHAI)
        except (TypeError, ValueError, OSError):
            continue
        stamps.append(stamp)
        if in_window(stamp, search_day, days=2):
            summary_node = row.select_one(".columns-right-center__newsflash-content__summary")
            items.append({
                "title": link.get_text(" ", strip=True),
                "url": urllib.parse.urljoin("https://www.jiemian.com", link.get("href", "")),
                "published_at": iso(stamp),
                "query": channel,
                "source_channel": "界面新闻",
                "channel": "direct_site",
                "summary": summary_node.get_text(" ", strip=True) if summary_node else "",
            })
    return items, stamps


def jiemian_newsflash_api_rows(
    rows: list[dict[str, Any]], channel: str, search_day: date
) -> tuple[list[dict[str, Any]], list[datetime]]:
    items: list[dict[str, Any]] = []
    stamps: list[datetime] = []
    for row in rows:
        try:
            stamp = datetime.fromtimestamp(int(row.get("publishtime", 0)), SHANGHAI)
        except (TypeError, ValueError, OSError):
            continue
        stamps.append(stamp)
        if in_window(stamp, search_day, days=2):
            article_id = str(row.get("id") or "")
            items.append({
                "title": BeautifulSoup(str(row.get("title") or ""), "html.parser").get_text(" ", strip=True),
                "url": f"https://www.jiemian.com/article/{article_id}.html",
                "published_at": iso(stamp),
                "query": channel,
                "source_channel": "界面新闻",
                "channel": "direct_site",
                "summary": BeautifulSoup(str(row.get("summary") or ""), "html.parser").get_text(" ", strip=True),
            })
    return items, stamps


def test_jiemian(search_day: date) -> SourceResult:
    categories = {
        "财经": 800, "金融": 9, "证券": 112, "投资": 86, "IPO": 699,
        "宏观": 174, "股市": 418, "财富": 410, "消费": 31, "时尚": 68,
        "医药": 472, "食品": 845, "酒业": 676,
        "零售": 847, "美妆": 838, "餐饮": 848, "美食美酒": 865,
    }
    newsflash_channels = {
        "今日热点": ("1324kb", "1324"),
        "公司头条": ("1322kb", "1322"),
        "股市前沿": ("1327kb", "1327"),
        "监管通报": ("1330kb", "1330"),
        "财经速览": ("1326kb", "1326"),
    }
    result = SourceResult(
        source="界面新闻", window_days=2,
        window_start=window_start(search_day, 2).isoformat(),
        queries=[*categories, *newsflash_channels],
    )
    all_items: list[dict[str, Any]] = []
    oldest: datetime | None = None
    incomplete: list[str] = []
    crossed_count = 0
    for category, category_id in categories.items():
        crossed = False
        pagination: dict[str, str] | None = None
        for page_number in range(1, MAX_PAGES + 1):
            if page_number == 1:
                markup = fetch(f"https://www.jiemian.com/lists/{category_id}.html").text
                page_soup = BeautifulSoup(markup, "html.parser")
                load_more = page_soup.select_one(".channel-load-more[data-action='async_load_more']")
                if load_more:
                    pagination = {
                        "tid": str(load_more.get("data-tid") or ""),
                        "tpl": str(load_more.get("data-tpl") or ""),
                        "cid": str(load_more.get("data-cid") or category_id),
                        "repeat": str(load_more.get("data-repeat") or ""),
                        "list_type": str(load_more.get("data-list_type") or ""),
                    }
            else:
                if not pagination:
                    break
                try:
                    response = fetch(
                        "https://a.jiemian.com/index.php?m=newLists&a=loadMore",
                        params={**pagination, "page": page_number},
                        headers={"Referer": f"https://www.jiemian.com/lists/{category_id}.html"},
                    ).text
                except requests.RequestException:
                    break
                match = re.match(r"jsonpReturn\((.*)\)\s*;?\s*$", response, re.S)
                if not match:
                    break
                response_data = json.loads(match.group(1))
                markup = str(response_data.get("html") or "")
            page_items, stamps = jiemian_rows(markup, category, search_day)
            result.pages_fetched += 1
            result.returned_count += len(stamps)
            all_items.extend(page_items)
            if not stamps:
                break
            page_oldest = min(stamps)
            oldest = min(oldest, page_oldest) if oldest else page_oldest
            if page_oldest.date() < window_start(search_day, 2):
                crossed = True
                crossed_count += 1
                break
        if not crossed:
            incomplete.append(category)

    endpoint = "https://papi.jiemian.com/page/api/kuaixun/getlistmore"
    for channel, (cid, tagid) in newsflash_channels.items():
        page_url = f"https://www.jiemian.com/lists/{cid}.html"
        markup = fetch(page_url).text
        page_items, stamps = jiemian_newsflash_rows(markup, channel, search_day)
        result.pages_fetched += 1
        result.returned_count += len(stamps)
        all_items.extend(page_items)
        if not stamps:
            incomplete.append(channel)
            continue
        cursor = min(int(stamp.timestamp()) for stamp in stamps)
        oldest = min(oldest, min(stamps)) if oldest else min(stamps)
        crossed = min(stamps).date() < window_start(search_day, 2)
        seen_ids: set[str] = set()
        for _ in range(MAX_PAGES - 1):
            if crossed:
                break
            response_rows: list[dict[str, Any]] = []
            # The public endpoint validates its time cursor. Trying a small set of
            # backward offsets keeps the sequence monotonic without keyword filtering.
            for offset in (0, -60, -120, -300, -600, -900):
                response = fetch(
                    endpoint,
                    params={"cid": cid, "start_time": cursor + offset, "page": 2, "tagid": tagid},
                    headers={"Referer": page_url, "X-Requested-With": "XMLHttpRequest"},
                )
                response.raise_for_status()
                data = response.json()
                candidate = (data.get("result") or {}).get("list", []) if isinstance(data.get("result"), dict) else []
                candidate_ids = {str(row.get("id") or "") for row in candidate}
                candidate_stamps = [int(row.get("publishtime", 0)) for row in candidate]
                if (
                    str(data.get("code")) == "0" and candidate_stamps
                    and min(candidate_stamps) < cursor and bool(candidate_ids - seen_ids)
                ):
                    response_rows = candidate
                    seen_ids.update(candidate_ids)
                    break
            if not response_rows:
                break
            api_items, api_stamps = jiemian_newsflash_api_rows(response_rows, channel, search_day)
            result.pages_fetched += 1
            result.returned_count += len(api_stamps)
            all_items.extend(api_items)
            page_oldest = min(api_stamps)
            oldest = min(oldest, page_oldest) if oldest else page_oldest
            cursor = int(page_oldest.timestamp())
            crossed = page_oldest.date() < window_start(search_day, 2)
        if crossed:
            crossed_count += 1
        else:
            incomplete.append(channel)
    result.items = deduplicate(all_items)
    target_count = len(categories) + len(newsflash_channels)
    result.boundary_crossed = crossed_count == target_count
    result.coverage_complete = not incomplete
    result.oldest_fetched_at = iso(oldest) if oldest else None
    result.coverage_note = (
        f"{target_count}个财经、消费及快报入口均已翻页越过两天窗口，入口间重复文章已按URL去重"
        if not incomplete else f"未越过时间边界的频道：{', '.join(incomplete)}"
    )
    if incomplete:
        result.status = "incomplete"
    return result


def test_thepaper(search_day: date) -> SourceResult:
    result = SourceResult(source="澎湃新闻", queries=["财经频道分页API"])
    endpoint = "https://api.thepaper.cn/contentapi/nodeCont/getByChannelId"
    cursor = int(datetime.now(SHANGHAI).timestamp() * 1000)
    rows: list[dict[str, Any]] = []
    oldest: datetime | None = None
    exhausted = False
    for _ in range(MAX_PAGES):
        response = requests.post(
            endpoint,
            json={"channelId": 25951, "excludeContIds": [], "listRecommendIds": [],
                  "pageSize": 20, "startTime": cursor},
            headers={**HEADERS, "Client-Type": "1", "Content-Type": "application/json"},
            timeout=25,
        )
        response.raise_for_status()
        data = response.json().get("data") or {}
        page = data.get("list") or []
        result.pages_fetched += 1
        result.returned_count += len(page)
        rows.extend(page)
        if not page:
            exhausted = True
            break
        stamps = [datetime.fromtimestamp(int(row["pubTimeLong"]) / 1000, SHANGHAI) for row in page]
        oldest = min(oldest, min(stamps)) if oldest else min(stamps)
        if min(stamps).date() < window_start(search_day):
            result.boundary_crossed = True
            break
        if not data.get("hasNext"):
            exhausted = True
            break
        cursor = int(data.get("startTime") or min(int(row["pubTimeLong"]) for row in page) - 1)
    accepted = []
    for row in rows:
        stamp = datetime.fromtimestamp(int(row.get("pubTimeLong", 0)) / 1000, SHANGHAI)
        if in_window(stamp, search_day):
            accepted.append({
                "title": BeautifulSoup(str(row.get("name") or ""), "html.parser").get_text(" ", strip=True),
                "url": f"https://www.thepaper.cn/newsDetail_forward_{row.get('contId')}",
                "published_at": iso(stamp), "query": "财经频道分页API",
                "source_channel": "澎湃新闻", "channel": "direct_site",
                "summary": str(row.get("summarize") or row.get("summary") or ""),
            })
    result.items = deduplicate(accepted)
    result.coverage_complete = result.boundary_crossed or exhausted
    result.oldest_fetched_at = iso(oldest) if oldest else None
    result.coverage_note = "已翻页越过三天窗口" if result.boundary_crossed else "接口已无下一页"
    return result


def test_huxiu(search_day: date) -> SourceResult:
    channels = {"商业消费": 103, "医疗": 120, "健康": 118}
    result = SourceResult(source="虎嗅", queries=list(channels))
    endpoint = "https://api-ms-article.huxiu.com/v1/channel/pcArticleList"
    all_items: list[dict[str, Any]] = []
    oldest: datetime | None = None
    incomplete: list[str] = []
    crossed_count = 0
    for channel, channel_id in channels.items():
        last_id = 0
        crossed = False
        exhausted = False
        for _ in range(MAX_PAGES):
            response = requests.post(
                endpoint, data={"platform": "www", "channel_id": channel_id,
                                "last_id": last_id, "pagesize": 12},
                headers={**HEADERS, "Content-Type": "application/x-www-form-urlencoded"}, timeout=25,
            )
            response.raise_for_status()
            data = response.json().get("data") or {}
            page = data.get("datalist") or []
            result.pages_fetched += 1
            result.returned_count += len(page)
            if not page:
                exhausted = True
                break
            stamps = [datetime.fromtimestamp(int(row["dateline"]), SHANGHAI) for row in page]
            page_oldest = min(stamps)
            oldest = min(oldest, page_oldest) if oldest else page_oldest
            for row, stamp in zip(page, stamps):
                if in_window(stamp, search_day):
                    user = row.get("user_info") or {}
                    all_items.append({
                        "title": str(row.get("title") or ""),
                        "url": urllib.parse.urljoin("https://www.huxiu.com", str(row.get("url") or "")),
                        "published_at": iso(stamp), "query": channel, "source_channel": "虎嗅",
                        "channel": "direct_site", "summary": str(row.get("short_content") or ""),
                        "author": str(user.get("username") or ""),
                    })
            if page_oldest.date() < window_start(search_day):
                crossed = True
                crossed_count += 1
                break
            next_id = int(data.get("last_id") or 0)
            if not next_id or next_id == last_id:
                exhausted = True
                break
            last_id = next_id
        if not (crossed or exhausted):
            incomplete.append(channel)
    result.items = deduplicate(all_items)
    result.boundary_crossed = crossed_count == len(channels)
    result.coverage_complete = not incomplete
    result.oldest_fetched_at = iso(oldest) if oldest else None
    result.coverage_note = ("3个目标频道均已越过三天窗口" if not incomplete
                            else f"未完成频道：{', '.join(incomplete)}")
    if incomplete:
        result.status = "incomplete"
    return result


def test_36kr(search_day: date) -> SourceResult:
    result = SourceResult(source="36氪", queries=["消费频道"])
    page = fetch("https://36kr.com/information/happy_life/").text
    marker = "window.initialState="
    start = page.index(marker) + len(marker)
    state, _ = json.JSONDecoder().raw_decode(page[start:])
    info = state["information"]["informationList"]
    rows = list(info.get("itemList") or [])
    result.pages_fetched = 1
    result.returned_count = len(rows)
    callback = info.get("pageCallback")
    has_next = bool(info.get("hasNextPage"))
    oldest: datetime | None = None
    exhausted = False
    for page_number in range(1, MAX_PAGES + 1):
        page_rows = rows if page_number == 1 else []
        if page_number > 1:
            response = requests.post(
                "https://gateway.36kr.com/api/mis/nav/ifm/subNav/flow",
                json={"partner_id": "web", "param": {
                    "siteId": 1, "platformId": 2, "subnavId": 11,
                    "subnavNick": "happy_life", "subnavType": 1, "pageSize": 30,
                    "pageEvent": 1, "pageCallback": callback,
                }}, headers={**HEADERS, "Content-Type": "application/json"}, timeout=25,
            )
            response.raise_for_status()
            data = response.json().get("data") or {}
            page_rows = data.get("itemList") or []
            result.pages_fetched += 1
            result.returned_count += len(page_rows)
            callback = data.get("pageCallback")
            has_next = bool(data.get("hasNextPage"))
            rows.extend(page_rows)
        stamps = [datetime.fromtimestamp(int((row.get("templateMaterial") or {}).get("publishTime", 0)) / 1000, SHANGHAI)
                  for row in page_rows if (row.get("templateMaterial") or {}).get("publishTime")]
        if not stamps:
            exhausted = True
            break
        page_oldest = min(stamps)
        oldest = min(oldest, page_oldest) if oldest else page_oldest
        if page_oldest.date() < window_start(search_day):
            result.boundary_crossed = True
            break
        if not has_next or not callback:
            exhausted = True
            break
    accepted = []
    for row in rows:
        material = row.get("templateMaterial") or {}
        stamp = datetime.fromtimestamp(int(material.get("publishTime", 0)) / 1000, SHANGHAI)
        if in_window(stamp, search_day):
            accepted.append({
                "title": str(material.get("widgetTitle") or ""),
                "url": f"https://36kr.com/p/{row.get('itemId')}", "published_at": iso(stamp),
                "query": "消费频道", "source_channel": "36氪", "channel": "direct_site",
                "summary": str(material.get("summary") or ""),
                "author": str(material.get("authorName") or ""),
            })
    result.items = deduplicate(accepted)
    result.coverage_complete = result.boundary_crossed or exhausted
    result.oldest_fetched_at = iso(oldest) if oldest else None
    result.coverage_note = "已翻页越过三天窗口" if result.boundary_crossed else "接口已无下一页"
    return result


def test_jincuodao(search_day: date) -> SourceResult:
    queries = ["金错刀", "金错刀 新消费", "金错刀 品牌", "金错刀 零售"]
    result = SourceResult(source="金错刀", queries=queries, status="limited")
    accepted: list[dict[str, Any]] = []
    stamps: list[datetime] = []
    for query in queries:
        url = "https://weixin.sogou.com/weixin?" + urllib.parse.urlencode({"type": 2, "query": query})
        soup = BeautifulSoup(fetch(url).text, "html.parser")
        rows = soup.select("ul.news-list li")
        result.pages_fetched += 1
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
            stamp = datetime.fromtimestamp(int(match.group(1)), SHANGHAI)
            stamps.append(stamp)
            if in_window(stamp, search_day):
                account = account_node.get_text(" ", strip=True)
                accepted.append({
                    "title": title_node.get_text(" ", strip=True),
                    "url": urllib.parse.urljoin("https://weixin.sogou.com", title_node.get("href", "")),
                    "published_at": iso(stamp), "query": query,
                    "source_channel": account or "搜狗微信搜索", "channel": "wechat_search",
                    "summary": row.get_text(" ", strip=True), "author": account,
                    "requested_source": "金错刀",
                })
    result.items = deduplicate(accepted)
    result.oldest_fetched_at = iso(min(stamps)) if stamps else None
    result.boundary_crossed = bool(stamps and min(stamps).date() < window_start(search_day))
    result.coverage_complete = False
    result.coverage_note = "搜狗微信仅返回有限搜索结果，无法证明金错刀公众号三天内文章全量覆盖"
    return result


def test_tencent(search_day: date) -> SourceResult:
    queries = ["食品饮料", "餐饮连锁", "零售百货", "美妆日化", "服装品牌", "医药药店"]
    result = SourceResult(source="腾讯新闻 CLI", queries=queries, status="limited")
    runner = (
        Path(__file__).resolve().parent.parent / "assets" / "bundled-skills"
        / "tencent-news" / "scripts" / "run-cli.sh"
    )
    pattern = re.compile(
        r"\d+\. 标题：(.*?)\n\s+摘要: (.*?)\n\s+来源: (.*?)\n"
        r"\s+发布时间: (.*?)\n\s+链接: (.*?)(?=\n\n|\Z)",
        re.S,
    )
    accepted: list[dict[str, Any]] = []
    stamps: list[datetime] = []
    for query in queries:
        proc = subprocess.run(
            ["sh", str(runner), "search", query, "--limit", "100"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            check=False,
        )
        result.pages_fetched += 1
        if proc.returncode:
            raise RuntimeError(proc.stderr.strip() or f"腾讯新闻 CLI 退出码 {proc.returncode}")
        rows = pattern.findall(proc.stdout)
        result.returned_count += len(rows)
        for title, summary, source, published, url in rows:
            try:
                stamp = datetime.fromisoformat(published.strip()).replace(tzinfo=SHANGHAI)
            except ValueError:
                continue
            stamps.append(stamp)
            if in_window(stamp, search_day):
                accepted.append({
                    "title": title.strip(),
                    "url": url.strip(),
                    "published_at": iso(stamp),
                    "query": query,
                    "source_channel": source.strip() or "腾讯新闻",
                    "channel": "tencent_news_cli",
                    "summary": summary.strip(),
                    "retrieval_method": "tencent-news-cli",
                })
    result.items = deduplicate(accepted)
    result.oldest_fetched_at = iso(min(stamps)) if stamps else None
    result.boundary_crossed = bool(stamps and min(stamps).date() < window_start(search_day))
    result.coverage_complete = False
    result.coverage_note = (
        "官方 CLI 每个主题最多返回50条且不提供分页，"
        "已按6个行业主题取最大返回并按URL去重"
    )
    return result


def render_html(payload: dict[str, Any]) -> str:
    rows: list[str] = []
    details: list[str] = []
    for result in payload["results"]:
        window_label = f"{result['window_days']}天"
        badge = "完整" if result["coverage_complete"] else "受限"
        badge_class = "ok" if result["coverage_complete"] else "warn"
        rows.append(
            "<tr>"
            f"<td>{html.escape(result['source'])}</td><td>{html.escape(result['status'])}</td>"
            f"<td><span class=\"badge {badge_class}\">{badge}</span></td>"
            f"<td>{result['pages_fetched']}</td><td>{result['returned_count']}</td>"
            f"<td>{window_label}</td><td>{result['raw_window_count']}</td><td>{html.escape(result['oldest_fetched_at'] or '')}</td>"
            f"<td>{html.escape(result['coverage_note'] or result['error'] or '')}</td></tr>"
        )
        item_rows = "".join(
            f"<li><a href=\"{html.escape(item['url'], quote=True)}\" target=\"_blank\">"
            f"{html.escape(item['title'])}</a><small>{html.escape(item['published_at'])}"
            f" · {html.escape(item.get('query') or '')}</small></li>"
            for item in result["items"]
        ) or "<li>该来源时间窗口内没有取得条目。</li>"
        details.append(
            f"<section><h2>{html.escape(result['source'])}<span>{window_label}窗口 · {result['raw_window_count']} 条</span></h2>"
            f"<p class=\"note\">{html.escape(result['coverage_note'] or '')}</p><ul>{item_rows}</ul></section>"
        )
    complete_count = sum(bool(row["coverage_complete"]) for row in payload["results"])
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>按来源时间窗口的原始新闻池</title>
<style>body{{font:14px/1.55 system-ui,sans-serif;color:#1f2328;max-width:1280px;margin:28px auto;padding:0 20px;background:#fff}}h1{{font-size:26px;margin-bottom:4px}}h2{{display:flex;justify-content:space-between;align-items:center;font-size:20px;margin-top:30px;border-bottom:1px solid #d8dee4;padding-bottom:8px}}h2 span{{font-size:14px;color:#59636e}}table{{border-collapse:collapse;width:100%;margin:20px 0}}th,td{{border:1px solid #d0d7de;padding:8px;vertical-align:top}}th{{background:#f6f8fa}}li{{margin:7px 0}}small{{display:block;color:#66707a}}a{{color:#0969da}}.meta,.note{{color:#59636e}}.badge{{display:inline-block;padding:1px 7px;border-radius:4px;font-weight:600}}.ok{{color:#116329;background:#dafbe1}}.warn{{color:#7d4e00;background:#fff1c2}}.summary{{padding:12px 14px;background:#f6f8fa;border-left:4px solid #0969da}}</style></head><body>
<h1>原始新闻池</h1><p class="meta">搜索日 {payload['search_date']}（上海时区）。界面新闻窗口为当天和前一天；其他来源窗口为当天及此前两天。采集阶段不做关键词筛选，不做模型或子 agent 评价。巨潮资讯网不在本池堆量，待候选形成后按公司与事件定向补证。</p>
<p class="summary">六个来源按各自时间窗口进行 URL 去重，共 {payload['total_raw_window']} 条；{complete_count}/6 个来源已验证翻页边界或接口耗尽。检索型来源受接口能力限制，不会标成全量完成。</p>
<table><thead><tr><th>来源</th><th>状态</th><th>覆盖</th><th>抓取批次</th><th>页面返回</th><th>窗口</th><th>窗口内条目</th><th>最早抓取时间</th><th>覆盖说明</th></tr></thead><tbody>{''.join(rows)}</tbody></table>
{''.join(details)}</body></html>"""


async def run(search_day: date) -> dict[str, Any]:
    tests = (
        ("界面新闻", test_jiemian), ("澎湃新闻", test_thepaper), ("虎嗅", test_huxiu),
        ("36氪", test_36kr), ("金错刀", test_jincuodao),
        ("腾讯新闻 CLI", test_tencent),
    )
    results = await asyncio.gather(*(
        asyncio.to_thread(timed_test, source, function, search_day) for source, function in tests
    ))
    for result in results:
        if result.window_start is None:
            result.window_start = window_start(search_day, result.window_days).isoformat()
    return {
        "search_date": search_day.isoformat(), "window_start": window_start(search_day).isoformat(),
        "source_windows": {
            result.source: {"days": result.window_days, "start": result.window_start}
            for result in results
        },
        "execution": "concurrent_per_source_then_join",
        "total_returned": sum(result.returned_count for result in results),
        "total_raw_window": sum(result.raw_window_count for result in results),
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
    raw_materials = deduplicate([item for result in payload["results"] for item in result["items"]])
    payload["total_raw_window"] = len(raw_materials)
    (output_dir / "source-tests.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    (output_dir / "source-tests.html").write_text(render_html(payload), encoding="utf-8")
    (output_dir / "raw-materials.json").write_text(json.dumps({
        "run": {
            "search_date": payload["search_date"],
            "window_start": payload["window_start"],
            "source_windows": payload["source_windows"],
        },
        "searches": payload["results"], "raw_materials": raw_materials,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "output": str(output_dir), "total_returned": payload["total_returned"],
        "total_raw_window": payload["total_raw_window"],
        "sources": {row["source"]: {"items": row["raw_window_count"],
                    "complete": row["coverage_complete"]} for row in payload["results"]},
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
