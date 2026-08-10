#!/usr/bin/env python3
"""Fetch the source-window raw-news pool from named media and Tencent News CLI."""

from __future__ import annotations

import argparse
import asyncio
import concurrent.futures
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
REQUIRED_SOURCES = (
    "界面新闻", "澎湃新闻", "虎嗅", "36氪", "腾讯新闻 CLI", "同花顺财经",
    "新京报财经", "第一财经", "每日经济新闻", "凤凰财经", "央视财经", "新浪财经",
)
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; FinanceTopicOps/1.0)"}
REQUEST_ATTEMPTS = 3
REQUEST_RETRY_BACKOFF = (0.5, 1.5)
MAX_PAGES = 30
MAX_HIGH_VOLUME_PAGES = 120
THIRTY_SIX_KR_CHANNELS = (
    ("最新", 0, "web_news"),
    ("推荐", 1, "web_recommend"),
    ("创投", 2, "contact"),
    ("财经", 3, "ccs"),
    ("汽车", 4, "travel"),
    ("AI", 5, "AI"),
    ("科技", 6, "technology"),
    ("项目推荐", 7, "aireport"),
    ("专精特新", 8, "shuzihua"),
    ("创新", 9, "innovate"),
    ("企服", 10, "enterpriseservice"),
    ("消费", 11, "happy_life"),
    ("城市", 12, "real_estate"),
    ("职场", 13, "web_zhichang"),
    ("企业号", 14, "qiyehao"),
    ("红人", 15, "sensation"),
    ("其他", 16, "other"),
)


@dataclass
class SourceResult:
    source: str
    window_days: int = 3
    window_start: str | None = None
    status: str = "ok"
    duration_ms: int = 0
    queries: list[str] = field(default_factory=list)
    query_stats: dict[str, dict[str, Any]] = field(default_factory=dict)
    returned_count: int = 0
    raw_window_count: int = 0
    pages_fetched: int = 0
    boundary_crossed: bool = False
    coverage_complete: bool = False
    coverage_status: str = "limited"
    oldest_fetched_at: str | None = None
    coverage_note: str | None = None
    error: str | None = None
    items: list[dict[str, Any]] = field(default_factory=list)


def request_with_retry(method: str, url: str, **kwargs: Any) -> requests.Response:
    headers = dict(HEADERS)
    headers.update(kwargs.pop("headers", {}))
    request = getattr(requests, method.lower())
    last_error: requests.RequestException | None = None
    for attempt in range(REQUEST_ATTEMPTS):
        try:
            response = request(url, headers=headers, timeout=25, **kwargs)
            response.raise_for_status()
            _normalize_response_encoding(response)
            return response
        except (requests.Timeout, requests.ConnectionError) as exc:
            last_error = exc
        except requests.HTTPError as exc:
            status = exc.response.status_code if exc.response is not None else 0
            if status not in {429, 500, 502, 503, 504}:
                raise
            last_error = exc
        if attempt < REQUEST_ATTEMPTS - 1:
            time.sleep(REQUEST_RETRY_BACKOFF[attempt])
    assert last_error is not None
    raise last_error


def _normalize_response_encoding(response: requests.Response) -> None:
    """requests 对不带 charset 的 text/* 响应会硬编码 ISO-8859-1，导致 UTF-8 中文被按
    Latin-1 解码成乱码（新浪财经、央视财经首页即此类）。响应体本身是合法 UTF-8 时改按
    UTF-8 解码，否则保持原编码。"""
    if not response.encoding or response.encoding.lower() not in {
        "iso-8859-1", "latin-1", "windows-1252",
    }:
        return
    try:
        response.content.decode("utf-8")
    except UnicodeDecodeError:
        return
    response.encoding = "utf-8"


def fetch(url: str, **kwargs: Any) -> requests.Response:
    return request_with_retry("get", url, **kwargs)


def post(url: str, **kwargs: Any) -> requests.Response:
    return request_with_retry("post", url, **kwargs)


def window_start(search_day: date, days: int = 3) -> date:
    return search_day - timedelta(days=days - 1)


def in_window(stamp: datetime, search_day: date, days: int = 3) -> bool:
    local = stamp.astimezone(SHANGHAI).date() if stamp.tzinfo else stamp.date()
    return window_start(search_day, days) <= local <= search_day


def iso(stamp: datetime) -> str:
    return stamp.astimezone(SHANGHAI).isoformat(timespec="seconds")


def route_url(route: Any) -> str:
    value = str(route or "")
    parsed = urllib.parse.urlsplit(value)
    if parsed.path == "webview":
        return (urllib.parse.parse_qs(parsed.query).get("url") or [""])[0]
    return value if parsed.scheme in {"http", "https"} else ""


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
        query = str(item.get("query") or "")
        if key in unique:
            existing = unique[key]
            query_values = list(existing.get("queries") or ([existing.get("query")] if existing.get("query") else []))
            if query and query not in query_values:
                query_values.append(query)
            if query_values:
                existing["queries"] = query_values
            continue
        if query:
            item.setdefault("queries", [query])
        unique[key] = item
    return list(unique.values())


def collect_timed(source: str, function: Callable[[date], SourceResult], search_day: date) -> SourceResult:
    started = time.perf_counter()
    try:
        result = function(search_day)
    except Exception as exc:
        result = SourceResult(
            source=source, status="error", coverage_status="incomplete",
            error=str(exc), coverage_note="抓取任务异常",
        )
    result.duration_ms = round((time.perf_counter() - started) * 1000)
    result.raw_window_count = len(result.items)
    if result.status == "error":
        result.coverage_status = "incomplete"
    elif result.coverage_complete:
        result.coverage_status = "complete"
    else:
        result.coverage_status = "limited"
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
        if in_window(stamp, search_day):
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
        if in_window(stamp, search_day):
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
        if in_window(stamp, search_day):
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


def collect_jiemian(search_day: date) -> SourceResult:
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
        source="界面新闻", window_days=3,
        window_start=window_start(search_day).isoformat(),
        queries=[*categories, *newsflash_channels],
    )
    all_items: list[dict[str, Any]] = []
    oldest: datetime | None = None
    incomplete: list[str] = []
    request_errors: list[str] = []
    crossed_count = 0
    for category, category_id in categories.items():
        crossed = False
        pagination: dict[str, str] | None = None
        for page_number in range(1, MAX_PAGES + 1):
            if page_number == 1:
                try:
                    markup = fetch(f"https://www.jiemian.com/lists/{category_id}.html").text
                except requests.RequestException as exc:
                    request_errors.append(f"{category}第1页：{exc}")
                    break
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
                except requests.RequestException as exc:
                    request_errors.append(f"{category}第{page_number}页：{exc}")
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
            if page_oldest.date() < window_start(search_day):
                crossed = True
                crossed_count += 1
                break
        if not crossed:
            incomplete.append(category)

    endpoint = "https://papi.jiemian.com/page/api/kuaixun/getlistmore"
    for channel, (cid, tagid) in newsflash_channels.items():
        page_url = f"https://www.jiemian.com/lists/{cid}.html"
        try:
            markup = fetch(page_url).text
        except requests.RequestException as exc:
            request_errors.append(f"{channel}第1页：{exc}")
            incomplete.append(channel)
            continue
        page_items, stamps = jiemian_newsflash_rows(markup, channel, search_day)
        result.pages_fetched += 1
        result.returned_count += len(stamps)
        all_items.extend(page_items)
        if not stamps:
            incomplete.append(channel)
            continue
        cursor = min(int(stamp.timestamp()) for stamp in stamps)
        oldest = min(oldest, min(stamps)) if oldest else min(stamps)
        crossed = min(stamps).date() < window_start(search_day)
        seen_ids: set[str] = set()
        request_failed = False
        for _ in range(MAX_PAGES - 1):
            if crossed:
                break
            response_rows: list[dict[str, Any]] = []
            # The public endpoint validates its time cursor. Trying a small set of
            # backward offsets keeps the sequence monotonic without keyword filtering.
            for offset in (0, -60, -120, -300, -600, -900):
                try:
                    response = fetch(
                        endpoint,
                        params={"cid": cid, "start_time": cursor + offset, "page": 2, "tagid": tagid},
                        headers={"Referer": page_url, "X-Requested-With": "XMLHttpRequest"},
                    )
                except requests.RequestException as exc:
                    request_errors.append(f"{channel}快报分页：{exc}")
                    request_failed = True
                    break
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
            if request_failed:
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
            crossed = page_oldest.date() < window_start(search_day)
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
        f"{target_count}个财经、消费及快报入口均已翻页越过三天窗口，入口间重复文章已按URL去重"
        if not incomplete else f"未越过时间边界的频道：{', '.join(incomplete)}"
    )
    if incomplete:
        result.status = "incomplete" if request_errors else "limited"
    if request_errors:
        result.error = "；".join(request_errors)
    return result


def collect_thepaper(search_day: date) -> SourceResult:
    result = SourceResult(source="澎湃新闻", queries=["财经频道分页API", "快讯时间线API", "精选频道分页API"])
    channel_endpoint = "https://api.thepaper.cn/contentapi/nodeCont/getByChannelId"
    timeline_endpoint = "https://api.thepaper.cn/contentapi/node/timeline/contList"
    all_items: list[dict[str, Any]] = []
    oldest: datetime | None = None
    incomplete: list[str] = []
    request_errors: list[str] = []
    crossed_count = 0

    for query, channel_id in (("财经频道分页API", 25951), ("精选频道分页API", 143064)):
        pages_before = result.pages_fetched
        returned_before = result.returned_count
        items_before = len(all_items)
        cursor = int(datetime.now(SHANGHAI).timestamp() * 1000)
        crossed = False
        exhausted = False
        for page_number in range(1, MAX_PAGES + 1):
            try:
                response = post(
                    channel_endpoint,
                    json={"channelId": channel_id, "excludeContIds": [], "listRecommendIds": [],
                          "pageSize": 20, "startTime": cursor},
                    headers={"Client-Type": "1", "Content-Type": "application/json"},
                )
            except requests.RequestException as exc:
                request_errors.append(f"{query}第{page_number}页：{exc}")
                break
            data = response.json().get("data") or {}
            page = data.get("list") or []
            result.pages_fetched += 1
            result.returned_count += len(page)
            if not page:
                exhausted = True
                break
            stamps = [datetime.fromtimestamp(int(row["pubTimeLong"]) / 1000, SHANGHAI) for row in page]
            page_oldest = min(stamps)
            oldest = min(oldest, page_oldest) if oldest else page_oldest
            for row, stamp in zip(page, stamps):
                if in_window(stamp, search_day):
                    all_items.append({
                        "title": BeautifulSoup(str(row.get("name") or ""), "html.parser").get_text(" ", strip=True),
                        "url": urllib.parse.urljoin(
                            "https://www.thepaper.cn",
                            str(row.get("link") or f"/newsDetail_forward_{row.get('contId')}"),
                        ),
                        "published_at": iso(stamp), "query": query,
                        "source_channel": "澎湃新闻", "channel": "direct_site",
                        "summary": str(row.get("summarize") or row.get("summary") or ""),
                    })
            if page_oldest.date() < window_start(search_day):
                crossed = True
                crossed_count += 1
                break
            if not data.get("hasNext"):
                exhausted = True
                break
            next_cursor = int(data.get("startTime") or min(int(row["pubTimeLong"]) for row in page) - 1)
            if next_cursor >= cursor:
                break
            cursor = next_cursor
        if not (crossed or exhausted):
            incomplete.append(query)
        result.query_stats[query] = {
            "pages_fetched": result.pages_fetched - pages_before,
            "returned_count": result.returned_count - returned_before,
            "raw_window_count": len(all_items) - items_before,
            "boundary_crossed": crossed,
            "interface_exhausted": exhausted,
        }

    pages_before = result.pages_fetched
    returned_before = result.returned_count
    items_before = len(all_items)
    cursor = int(datetime.now(SHANGHAI).timestamp() * 1000)
    crossed = False
    exhausted = False
    for page_number in range(1, MAX_PAGES + 1):
        try:
            response = post(
                timeline_endpoint,
                json={"type": 2, "pageSize": 20, "startTime": cursor},
                headers={"Client-Type": "1", "Content-Type": "application/json"},
            )
        except requests.RequestException as exc:
            request_errors.append(f"快讯时间线API第{page_number}页：{exc}")
            break
        data = response.json().get("data") or {}
        page = [row for group in (data.get("dateList") or []) for row in (group.get("contList") or [])]
        result.pages_fetched += 1
        result.returned_count += len(page)
        if not page:
            exhausted = True
            break
        stamps = [
            datetime.fromtimestamp(int((row.get("shareInfo") or {}).get("pubTimeLong")) / 1000, SHANGHAI)
            for row in page
        ]
        page_oldest = min(stamps)
        oldest = min(oldest, page_oldest) if oldest else page_oldest
        for row, stamp in zip(page, stamps):
            if not in_window(stamp, search_day):
                continue
            content = BeautifulSoup(str(row.get("content") or ""), "html.parser")
            author_node = content.select_one("#author")
            all_items.append({
                "title": BeautifulSoup(str(row.get("name") or ""), "html.parser").get_text(" ", strip=True),
                "url": f"https://www.thepaper.cn/expressNews?contId={row.get('contId')}",
                "published_at": iso(stamp), "query": "快讯时间线API",
                "source_channel": "澎湃新闻", "channel": "direct_site",
                "summary": content.get_text(" ", strip=True),
                "author": author_node.get_text(" ", strip=True) if author_node else "",
            })
        if page_oldest.date() < window_start(search_day):
            crossed = True
            crossed_count += 1
            break
        if not data.get("hasNext"):
            exhausted = True
            break
        next_cursor = int(data.get("startTime") or min(int((row.get("shareInfo") or {}).get("pubTimeLong")) for row in page) - 1)
        if next_cursor >= cursor:
            break
        cursor = next_cursor
    if not (crossed or exhausted):
        incomplete.append("快讯时间线API")
    result.query_stats["快讯时间线API"] = {
        "pages_fetched": result.pages_fetched - pages_before,
        "returned_count": result.returned_count - returned_before,
        "raw_window_count": len(all_items) - items_before,
        "boundary_crossed": crossed,
        "interface_exhausted": exhausted,
    }

    result.items = deduplicate(all_items)
    result.boundary_crossed = crossed_count == 3
    result.coverage_complete = not incomplete
    result.oldest_fetched_at = iso(oldest) if oldest else None
    result.coverage_note = (
        "财经、快讯和精选3个入口均已翻页越过三天窗口或接口耗尽"
        if not incomplete else f"未完成入口：{', '.join(incomplete)}"
    )
    if incomplete:
        result.status = "incomplete"
    if request_errors:
        result.error = "；".join(request_errors)
    return result


def collect_huxiu(search_day: date) -> SourceResult:
    channels = {"商业消费": 103, "金融财经": 115, "医疗": 120, "健康": 118}
    result = SourceResult(source="虎嗅", queries=list(channels))
    endpoint = "https://api-ms-article.huxiu.com/v1/channel/pcArticleList"
    all_items: list[dict[str, Any]] = []
    oldest: datetime | None = None
    incomplete: list[str] = []
    crossed_count = 0
    for channel, channel_id in channels.items():
        pages_before = result.pages_fetched
        returned_before = result.returned_count
        items_before = len(all_items)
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
                        "is_original": bool(row.get("is_original")),
                        "source_label": row.get("label") or "",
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
        result.query_stats[channel] = {
            "pages_fetched": result.pages_fetched - pages_before,
            "returned_count": result.returned_count - returned_before,
            "raw_window_count": len(all_items) - items_before,
            "boundary_crossed": crossed,
            "interface_exhausted": exhausted,
        }
    result.items = deduplicate(all_items)
    result.boundary_crossed = crossed_count == len(channels)
    result.coverage_complete = not incomplete
    result.oldest_fetched_at = iso(oldest) if oldest else None
    result.coverage_note = (f"{len(channels)}个目标频道均已越过三天窗口" if not incomplete
                            else f"未完成频道：{', '.join(incomplete)}")
    if incomplete:
        result.status = "incomplete"
    return result


def fetch_36kr_stream(
    search_day: date, query: str, endpoint: str, params: dict[str, Any], is_newsflash: bool = False
) -> dict[str, Any]:
    accepted: list[dict[str, Any]] = []
    callback = ""
    oldest: datetime | None = None
    returned_count = 0
    pages_fetched = 0
    crossed = False
    exhausted = False
    for page_index in range(MAX_HIGH_VOLUME_PAGES):
        response = requests.post(
            endpoint,
            json={"partner_id": "web", "param": {
                **params, "pageEvent": 0 if page_index == 0 else 1,
                "pageCallback": callback,
            }},
            headers={**HEADERS, "Content-Type": "application/json"}, timeout=25,
        )
        response.raise_for_status()
        payload = response.json()
        if payload.get("code") != 0:
            raise RuntimeError(f"36氪{query}接口错误：{payload.get('msg') or payload.get('code')}")
        data = payload.get("data") or {}
        page_rows = data.get("itemList") or []
        pages_fetched += 1
        returned_count += len(page_rows)
        if not page_rows:
            exhausted = True
            break
        stamps: list[datetime] = []
        for row in page_rows:
            material = row.get("templateMaterial") or {}
            publish_time = material.get("publishTime")
            if not publish_time:
                continue
            stamp = datetime.fromtimestamp(int(publish_time) / 1000, SHANGHAI)
            stamps.append(stamp)
            if not in_window(stamp, search_day):
                continue
            item_id = row.get("itemId") or material.get("itemId")
            item = {
                "title": str(material.get("widgetTitle") or ""),
                "url": (
                    f"https://36kr.com/newsflashes/{item_id}"
                    if is_newsflash else f"https://36kr.com/p/{item_id}"
                ),
                "published_at": iso(stamp), "query": query,
                "source_channel": "36氪", "channel": "direct_site",
                "summary": str(material.get("widgetContent") or material.get("summary") or ""),
                "author": str(material.get("authorName") or ""),
            }
            source_url = route_url(material.get("sourceUrlRoute"))
            if source_url:
                item["source_url"] = source_url
            accepted.append(item)
        if not stamps:
            exhausted = True
            break
        page_oldest = min(stamps)
        page_newest = max(stamps)
        oldest = min(oldest, page_oldest) if oldest else page_oldest
        # Some channel pages contain old pinned stories alongside current items.
        if page_newest.date() < window_start(search_day):
            crossed = True
            break
        next_callback = str(data.get("pageCallback") or "")
        if not data.get("hasNextPage") or not next_callback or next_callback == callback:
            exhausted = True
            break
        callback = next_callback
    return {
        "query": query, "items": accepted, "oldest": oldest,
        "returned_count": returned_count, "pages_fetched": pages_fetched,
        "crossed": crossed, "exhausted": exhausted,
    }


def collect_36kr(search_day: date) -> SourceResult:
    streams = [
        (
            name,
            "https://gateway.36kr.com/api/mis/nav/ifm/subNav/flow",
            {"siteId": 1, "platformId": 2, "subnavId": channel_id,
             "subnavNick": slug, "subnavType": 1, "pageSize": 30},
            False,
        )
        for name, channel_id, slug in THIRTY_SIX_KR_CHANNELS
    ]
    streams.append((
        "快讯", "https://gateway.36kr.com/api/mis/nav/newsflash/flow",
        {"siteId": 1, "platformId": 2, "pageSize": 30, "type": 0}, True,
    ))
    result = SourceResult(source="36氪", queries=[row[0] for row in streams])
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
        futures = [
            executor.submit(fetch_36kr_stream, search_day, query, endpoint, params, is_newsflash)
            for query, endpoint, params, is_newsflash in streams
        ]
        stream_results = [future.result() for future in futures]
    result.items = deduplicate([
        item for stream_result in stream_results for item in stream_result["items"]
    ])
    result.query_stats = {
        row["query"]: {
            "pages_fetched": row["pages_fetched"],
            "returned_count": row["returned_count"],
            "raw_window_count": len(deduplicate(list(row["items"]))),
            "boundary_crossed": row["crossed"],
            "interface_exhausted": row["exhausted"],
        }
        for row in stream_results
    }
    result.pages_fetched = sum(row["pages_fetched"] for row in stream_results)
    result.returned_count = sum(row["returned_count"] for row in stream_results)
    oldest_values = [row["oldest"] for row in stream_results if row["oldest"]]
    result.oldest_fetched_at = iso(min(oldest_values)) if oldest_values else None
    incomplete = [
        row["query"] for row in stream_results if not (row["crossed"] or row["exhausted"])
    ]
    result.boundary_crossed = all(row["crossed"] for row in stream_results)
    result.coverage_complete = not incomplete
    result.coverage_note = (
        f"17个资讯频道和快讯均已翻页越过三天窗口或接口耗尽"
        if not incomplete else f"未完成入口：{', '.join(incomplete)}"
    )
    if incomplete:
        result.status = "incomplete"
    return result


def collect_10jqka(search_day: date) -> SourceResult:
    result = SourceResult(source="同花顺财经", queries=["财经头条分页API"])
    first_url = "https://news.10jqka.com.cn/app/headline/web/v1/first-page/"
    list_url = "https://news.10jqka.com.cn/app/headline/web/v1/list/{cursor}"
    all_items: list[dict[str, Any]] = []
    oldest: datetime | None = None
    cursor: int | None = None
    crossed = False
    try:
        for page_number in range(1, MAX_PAGES + 1):
            url = first_url if page_number == 1 else list_url.format(cursor=cursor)
            data = fetch(url, headers={"Referer": "https://www.10jqka.com.cn/"}).json()
            payload = data.get("data") or {}
            rows = payload.get("headlineList") or [] if page_number == 1 else payload
            if not isinstance(rows, list) or not rows:
                break
            result.pages_fetched += 1
            result.returned_count += len(rows)
            stamps = [datetime.fromtimestamp(int(row["ctime"]), SHANGHAI) for row in rows]
            page_oldest = min(stamps)
            oldest = min(oldest, page_oldest) if oldest else page_oldest
            for row, stamp in zip(rows, stamps):
                if not in_window(stamp, search_day):
                    continue
                all_items.append({
                    "title": str(row.get("title") or "").strip(),
                    "url": str(row.get("url") or ""),
                    "published_at": iso(stamp),
                    "query": "财经头条分页API",
                    "source_channel": str(row.get("source") or "同花顺财经"),
                    "channel": "ths_finance",
                    "summary": str(row.get("aiSummary") or ""),
                    "requested_source": "同花顺财经",
                    "retrieval_method": "10jqka-headline-public-api",
                })
            if page_oldest.date() < window_start(search_day):
                crossed = True
                break
            next_cursor = int(rows[-1].get("sortScore") or 0)
            if not next_cursor or next_cursor == cursor:
                break
            cursor = next_cursor
    except requests.RequestException as exc:
        result.error = str(exc)
    result.items = deduplicate(all_items)
    result.boundary_crossed = crossed
    result.coverage_complete = crossed and not result.error
    result.oldest_fetched_at = iso(oldest) if oldest else None
    result.coverage_note = (
        "财经头条公开接口已分页越过三天窗口"
        if result.coverage_complete else "财经头条公开接口未能验证完整三天边界"
    )
    if not result.coverage_complete:
        result.status = "incomplete"
    return result


def collect_yicai(search_day: date) -> SourceResult:
    result = SourceResult(source="第一财经", queries=["新闻结构化列表"])
    try:
        markup = fetch("https://www.yicai.com/news/").text
        match = re.search(r"var firstlist = (\[.*?\]);</script>", markup, re.S)
        if not match:
            raise ValueError("页面未找到结构化 firstlist")
        rows = json.loads(match.group(1))
        result.pages_fetched = 1
        result.returned_count = len(rows)
        stamps = [datetime.fromisoformat(str(row["CreateDate"])).replace(tzinfo=SHANGHAI) for row in rows]
        result.items = deduplicate([{
            "title": str(row.get("NewsTitle") or "").strip(),
            "url": urllib.parse.urljoin("https://www.yicai.com", str(row.get("url") or f"/news/{row.get('NewsID')}.html")),
            "published_at": iso(stamp),
            "query": "新闻结构化列表",
            "source_channel": "第一财经",
            "channel": "yicai_news",
            "summary": str(row.get("NewsNotes") or ""),
            "author": str(row.get("NewsAuthor") or ""),
            "requested_source": "第一财经",
            "retrieval_method": "yicai-public-structured-list",
        } for row, stamp in zip(rows, stamps) if in_window(stamp, search_day)])
        oldest = min(stamps) if stamps else None
        result.boundary_crossed = bool(oldest and oldest.date() < window_start(search_day))
        result.coverage_complete = result.boundary_crossed
        result.oldest_fetched_at = iso(oldest) if oldest else None
    except (requests.RequestException, ValueError, KeyError, json.JSONDecodeError) as exc:
        result.error = str(exc)
    result.coverage_note = (
        "新闻结构化列表已越过三天窗口"
        if result.coverage_complete else "新闻结构化列表未能验证完整三天边界"
    )
    if not result.coverage_complete:
        result.status = "incomplete"
    return result


def collect_nbd(search_day: date) -> SourceResult:
    pages = (("公司", "https://industry.nbd.com.cn/"), ("未来商业", "https://tmt.nbd.com.cn/"))
    result = SourceResult(source="每日经济新闻", queries=[name for name, _ in pages], status="limited")
    all_items: list[dict[str, Any]] = []
    oldest: datetime | None = None
    errors: list[str] = []
    for query, url in pages:
        try:
            markup = fetch(url).text
        except requests.RequestException as exc:
            errors.append(f"{query}：{exc}")
            continue
        result.pages_fetched += 1
        soup = BeautifulSoup(markup, "html.parser")
        seen: set[str] = set()
        for link in soup.select('a[href*="nbd.com.cn/articles/"]'):
            article_url = urllib.parse.urljoin(url, str(link.get("href") or ""))
            match = re.search(r"/articles/(\d{4})-(\d{2})-(\d{2})/\d+\.html", article_url)
            title = str(link.get("title") or link.get_text(" ", strip=True)).strip()
            if not match or not title or article_url in seen:
                continue
            seen.add(article_url)
            stamp = datetime(*map(int, match.groups()), tzinfo=SHANGHAI)
            oldest = min(oldest, stamp) if oldest else stamp
            result.returned_count += 1
            if in_window(stamp, search_day):
                all_items.append({
                    "title": title, "url": article_url, "published_at": iso(stamp),
                    "query": query, "source_channel": "每日经济新闻",
                    "channel": "nbd_section", "summary": "",
                    "requested_source": "每日经济新闻",
                    "retrieval_method": "nbd-public-section-page",
                })
    result.items = deduplicate(all_items)
    result.boundary_crossed = bool(oldest and oldest.date() < window_start(search_day))
    result.coverage_complete = False
    result.oldest_fetched_at = iso(oldest) if oldest else None
    result.error = "；".join(errors) or None
    result.coverage_note = "公司与未来商业页面已覆盖三天窗口；页面无连续分页能力，按受限覆盖记录"
    if errors:
        result.status = "incomplete"
    return result


def collect_ifeng(search_day: date) -> SourceResult:
    result = SourceResult(source="凤凰财经", queries=["财经首页结构化数据"], status="limited")
    try:
        markup = fetch("https://finance.ifeng.com/").text
        start = markup.find("var allData = ")
        end = markup.find(";\n", start)
        if start < 0 or end < 0:
            raise ValueError("页面未找到结构化 allData")
        payload = json.loads(markup[start + len("var allData = "):end])
        rows: dict[str, dict[str, Any]] = {}

        def visit(value: Any) -> None:
            if isinstance(value, dict):
                if value.get("title") and value.get("url") and value.get("newsTime"):
                    rows[str(value["url"])] = value
                for child in value.values():
                    visit(child)
            elif isinstance(value, list):
                for child in value:
                    visit(child)

        visit(payload)
        result.pages_fetched = 1
        result.returned_count = len(rows)
        stamps = [datetime.strptime(str(row["newsTime"]), "%Y-%m-%d %H:%M:%S").replace(tzinfo=SHANGHAI) for row in rows.values()]
        result.items = deduplicate([{
            "title": str(row.get("title") or ""), "url": url,
            "published_at": iso(stamp), "query": "财经首页结构化数据",
            "source_channel": "凤凰财经", "channel": "ifeng_finance",
            "summary": str(row.get("summary") or row.get("newsBrief") or ""),
            "requested_source": "凤凰财经", "retrieval_method": "ifeng-finance-allData",
        } for (url, row), stamp in zip(rows.items(), stamps) if in_window(stamp, search_day)])
        oldest = min(stamps) if stamps else None
        result.boundary_crossed = bool(oldest and oldest.date() < window_start(search_day))
        result.oldest_fetched_at = iso(oldest) if oldest else None
    except (requests.RequestException, ValueError, json.JSONDecodeError) as exc:
        result.error = str(exc)
        result.status = "incomplete"
    result.coverage_complete = False
    result.coverage_note = "财经首页结构化数据已覆盖三天窗口；首页聚合无连续分页能力，按受限覆盖记录"
    return result


def collect_cctv_finance(search_day: date) -> SourceResult:
    result = SourceResult(source="央视财经", queries=["财经首页"], status="limited")
    try:
        markup = fetch("https://finance.cctv.com/").text
        soup = BeautifulSoup(markup, "html.parser")
        rows: dict[str, tuple[str, datetime]] = {}
        for link in soup.select('a[href*="finance.cctv.com/"]'):
            url = str(link.get("href") or "")
            match = re.search(r"finance\.cctv\.com/(\d{4})/(\d{2})/(\d{2})/(?:ARTI|VIDE)[^?]+\.shtml", url)
            title = str(link.get("title") or link.get_text(" ", strip=True)).strip()
            if not match or not title:
                continue
            rows[url.split("?", 1)[0]] = (title, datetime(*map(int, match.groups()), tzinfo=SHANGHAI))
        result.pages_fetched = 1
        result.returned_count = len(rows)
        result.items = deduplicate([{
            "title": title, "url": url, "published_at": iso(stamp),
            "query": "财经首页", "source_channel": "央视财经",
            "channel": "cctv_finance", "summary": "",
            "requested_source": "央视财经", "retrieval_method": "cctv-finance-public-homepage",
        } for url, (title, stamp) in rows.items() if in_window(stamp, search_day)])
        oldest = min((stamp for _, stamp in rows.values()), default=None)
        result.boundary_crossed = bool(oldest and oldest.date() < window_start(search_day))
        result.oldest_fetched_at = iso(oldest) if oldest else None
    except requests.RequestException as exc:
        result.error = str(exc)
        result.status = "incomplete"
    result.coverage_complete = False
    result.coverage_note = "财经首页已覆盖三天窗口；首页无连续分页能力，按受限覆盖记录"
    return result


def collect_sina_finance(search_day: date) -> SourceResult:
    result = SourceResult(source="新浪财经", queries=["要闻", "突发"], status="limited")
    try:
        markup = fetch("https://finance.sina.com.cn/").text
        soup = BeautifulSoup(markup, "html.parser")
        all_items: list[dict[str, Any]] = []
        returned_urls: set[str] = set()
        oldest: datetime | None = None
        container = soup.select_one("#impNews1") or soup
        for link in container.select('a[href*="finance.sina.com.cn/"]'):
            url = str(link.get("href") or "").split("?", 1)[0]
            match = re.search(r"/(\d{4})-(\d{2})-(\d{2})/[^/]+\.shtml", url)
            title = link.get_text(" ", strip=True)
            if not match or not title or url in returned_urls:
                continue
            returned_urls.add(url)
            stamp = datetime(*map(int, match.groups()), tzinfo=SHANGHAI)
            oldest = min(oldest, stamp) if oldest else stamp
            if in_window(stamp, search_day):
                all_items.append({
                    "title": title, "url": url, "published_at": iso(stamp), "query": "要闻",
                    "source_channel": "新浪财经", "channel": "sina_finance_headline", "summary": "",
                    "requested_source": "新浪财经", "retrieval_method": "sina-finance-home-headline",
                })
        for row in soup.select("[breakingnews-id]"):
            link = row.find("a", href=lambda value: value and "/7x24/" in value)
            stamp_node = row.find("div")
            if not link or not stamp_node:
                continue
            try:
                stamp = datetime.strptime(stamp_node.get_text(strip=True), "%Y-%m-%d %H:%M:%S").replace(tzinfo=SHANGHAI)
            except ValueError:
                continue
            url = str(link.get("href") or "")
            returned_urls.add(url)
            oldest = min(oldest, stamp) if oldest else stamp
            if in_window(stamp, search_day):
                all_items.append({
                    "title": link.get_text(" ", strip=True), "url": url,
                    "published_at": iso(stamp), "query": "突发",
                    "source_channel": "新浪财经", "channel": "sina_finance_breaking",
                    "summary": "", "requested_source": "新浪财经",
                    "retrieval_method": "sina-finance-breaking-home",
                })
        result.pages_fetched = 1
        result.returned_count = len(returned_urls)
        result.items = deduplicate(all_items)
        result.boundary_crossed = bool(oldest and oldest.date() < window_start(search_day))
        result.oldest_fetched_at = iso(oldest) if oldest else None
    except requests.RequestException as exc:
        result.error = str(exc)
        result.status = "incomplete"
    result.coverage_complete = False
    result.coverage_note = "要闻与突发首页已执行；公开入口每次仅返回当前首屏，按受限覆盖记录"
    return result


def fetch_bjnews_page(page_number: int) -> str:
    host = "www.bjnews.com.cn"
    url = f"https://{host}/financial/{page_number}.html"
    try:
        response = requests.get(url, headers=HEADERS, timeout=5)
        response.raise_for_status()
        return response.text
    except requests.RequestException as original_error:
        try:
            dns_payload = fetch(
                "https://dns.alidns.com/resolve",
                params={"name": host, "type": "A"},
            ).json()
            ips = [
                str(answer.get("data")) for answer in dns_payload.get("Answer", [])
                if answer.get("type") == 1 and answer.get("data")
            ]
            for ip in ips:
                completed = subprocess.run(
                    ["curl", "-L", "-sS", "--connect-timeout", "5", "--max-time", "20",
                     "--resolve", f"{host}:443:{ip}", "-A", HEADERS["User-Agent"], url],
                    capture_output=True, text=True, timeout=25, check=False,
                )
                if completed.returncode == 0 and completed.stdout:
                    return completed.stdout
        except (requests.RequestException, subprocess.SubprocessError, ValueError):
            pass
        raise original_error


def collect_bjnews(search_day: date) -> SourceResult:
    result = SourceResult(source="新京报财经", queries=["财经频道分页"])
    all_items: list[dict[str, Any]] = []
    oldest: datetime | None = None
    crossed = False
    try:
        for page_number in range(1, MAX_PAGES + 1):
            soup = BeautifulSoup(fetch_bjnews_page(page_number), "html.parser")
            page_rows: dict[str, tuple[str, datetime]] = {}
            main_links = []
            for block in soup.select(".pin"):
                links = block.select('a[href*="bjnews.com.cn/detail/"]')
                unique_urls = {str(link.get("href") or "") for link in links}
                if len(unique_urls) == 1 and links:
                    main_links.append(links[0])
            for link in main_links:
                url = str(link.get("href") or "")
                match = re.search(r"/detail/(\d{13})\d*\.html", url)
                title = str(link.get("title") or link.get_text(" ", strip=True)).strip()
                if not match or not title:
                    continue
                stamp = datetime.fromtimestamp(int(match.group(1)) / 1000, SHANGHAI)
                page_rows[url] = (title, stamp)
            if not page_rows:
                break
            result.pages_fetched += 1
            result.returned_count += len(page_rows)
            page_oldest = min(stamp for _, stamp in page_rows.values())
            oldest = min(oldest, page_oldest) if oldest else page_oldest
            for url, (title, stamp) in page_rows.items():
                if in_window(stamp, search_day):
                    all_items.append({
                        "title": title, "url": url, "published_at": iso(stamp),
                        "query": "财经频道分页", "source_channel": "新京报财经",
                        "channel": "bjnews_finance", "summary": "",
                        "requested_source": "新京报财经", "retrieval_method": "bjnews-financial-pages",
                    })
            if page_oldest.date() < window_start(search_day):
                crossed = True
                break
    except requests.RequestException as exc:
        result.error = str(exc)
    result.items = deduplicate(all_items)
    result.boundary_crossed = crossed
    result.coverage_complete = crossed and not result.error
    result.oldest_fetched_at = iso(oldest) if oldest else None
    result.coverage_note = (
        "财经频道已分页越过三天窗口"
        if result.coverage_complete else "财经频道未能验证完整三天边界"
    )
    if not result.coverage_complete:
        result.status = "incomplete"
    return result


def collect_tencent(search_day: date) -> SourceResult:
    queries = ["食品饮料", "餐饮连锁", "零售百货", "美妆日化", "服装品牌", "医药药店"]
    result = SourceResult(
        source="腾讯新闻 CLI",
        queries=queries + ["财经频道公开信息流", "热问频道公开榜单"],
        status="limited",
    )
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

    finance_seen: set[str] = set()
    device_id = hashlib.sha256(f"finance-topic-ops:{search_day}".encode()).hexdigest()[:36]
    no_new_pages = 0
    for page_number in range(1, MAX_PAGES + 1):
        response = requests.get(
            "https://i.news.qq.com/web_feed/getPCList",
            params={
                "base_req[from]": "pc", "forward": "2" if page_number == 1 else "1",
                "qimei36": device_id, "device_id": device_id, "flush_num": page_number,
                "channel_id": "news_news_finance", "item_count": 12,
                "is_local_chlid": "0",
            },
            headers={**HEADERS, "Referer": "https://news.qq.com/ch/finance"}, timeout=25,
        )
        response.raise_for_status()
        page = response.json().get("data") or []
        result.pages_fetched += 1
        result.returned_count += len(page)
        flattened: list[dict[str, Any]] = []
        for row in page:
            if str(row.get("articletype")) == "525":
                flattened.extend(row.get("sub_item") or [])
            else:
                flattened.append(row)
        new_rows = [row for row in flattened if str(row.get("id") or "") not in finance_seen]
        finance_seen.update(str(row.get("id") or "") for row in new_rows)
        no_new_pages = no_new_pages + 1 if not new_rows else 0
        for row in new_rows:
            try:
                stamp = datetime.strptime(str(row.get("publish_time") or ""), "%Y-%m-%d %H:%M:%S").replace(
                    tzinfo=SHANGHAI
                )
            except ValueError:
                continue
            stamps.append(stamp)
            if not in_window(stamp, search_day):
                continue
            link_info = row.get("link_info") or {}
            media_info = row.get("media_info") or {}
            share_info = row.get("share_info") or {}
            accepted.append({
                "title": str(row.get("title") or ""),
                "url": str(link_info.get("url") or link_info.get("share_url") or ""),
                "published_at": iso(stamp), "query": "财经频道公开信息流",
                "source_channel": str(media_info.get("chl_name") or "腾讯新闻"),
                "channel": "tencent_news_channel",
                "summary": str(row.get("short_title") or share_info.get("share_subtitle") or ""),
                "author": str(media_info.get("chl_name") or ""),
                "requested_source": "腾讯新闻财经",
                "retrieval_method": "tencent-news-public-feed",
            })
        if not page or no_new_pages >= 3:
            break

    qa_page = 0
    qa_id_hash = ""
    for _ in range(MAX_PAGES):
        response = requests.get(
            "https://i.news.qq.com/web_feed/getHotQaChannelRankList",
            params={
                "rank_id": "thing_hot_rank_qa_channel_realtime",
                "page": qa_page, "size": 15, "id_hash": qa_id_hash,
            },
            headers={**HEADERS, "Referer": "https://news.qq.com/ch/qa"}, timeout=25,
        )
        response.raise_for_status()
        info = ((response.json().get("data") or {}).get("article_info") or {})
        page = info.get("articles") or []
        result.pages_fetched += 1
        result.returned_count += len(page)
        for wrapper in page:
            question = next(iter(wrapper.get("sub_item") or []), None)
            if not question:
                continue
            try:
                stamp = datetime.strptime(
                    str(question.get("publish_time") or ""), "%Y-%m-%d %H:%M:%S"
                ).replace(tzinfo=SHANGHAI)
            except ValueError:
                continue
            stamps.append(stamp)
            if not in_window(stamp, search_day):
                continue
            link_info = question.get("link_info") or wrapper.get("link_info") or {}
            user_info = question.get("user_info") or {}
            answers = question.get("sub_item") or []
            accepted.append({
                "title": str(question.get("title") or wrapper.get("title") or ""),
                "url": str(link_info.get("url") or link_info.get("share_url") or ""),
                "published_at": iso(stamp), "query": "热问频道公开榜单",
                "source_channel": "腾讯新闻热问", "channel": "tencent_news_qa",
                "summary": " ".join(str(row.get("title") or "") for row in answers[:2]),
                "author": str(user_info.get("nick") or "问答课代表"),
                "requested_source": "腾讯新闻热问",
                "retrieval_method": "tencent-news-public-qa-rank",
                "qa_hot_score": wrapper.get("hot_score"),
                "qa_answer_count": (question.get("qa_info") or {}).get("answer_num"),
            })
        if info.get("is_end") or not page:
            break
        qa_page = int(info.get("page") or qa_page) + 1
        qa_id_hash = str(info.get("id_hash") or qa_id_hash)
    result.items = deduplicate(accepted)
    result.query_stats = {
        query: {"raw_window_count": sum(query in (item.get("queries") or []) for item in result.items)}
        for query in result.queries
    }
    result.oldest_fetched_at = iso(min(stamps)) if stamps else None
    result.boundary_crossed = bool(stamps and min(stamps).date() < window_start(search_day))
    result.coverage_complete = False
    result.coverage_note = (
        "官方CLI每个主题最多返回50条且不提供分页；财经为算法信息流，"
        "已固定设备标识抓取30页；热问为有限实时榜单，已分页至榜单结束；均无法证明三天全量覆盖"
    )
    return result


def render_html(payload: dict[str, Any]) -> str:
    rows: list[str] = []
    details: list[str] = []
    for result in payload["results"]:
        window_label = f"{result['window_days']}天"
        badge = {"complete": "完整", "limited": "受限", "incomplete": "未完成"}[result["coverage_status"]]
        badge_class = "ok" if result["coverage_status"] == "complete" else "warn"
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
            f" · {html.escape(', '.join(item.get('queries') or [item.get('query') or '']))}"
            f"{' · 虎嗅接口标记：原创' if item.get('is_original') else ''}</small></li>"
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
<h1>原始新闻池</h1><p class="meta">搜索日 {payload['search_date']}（上海时区）。十二个来源均使用当天及此前两天的三天窗口。采集阶段不做关键词筛选，不做模型或子 agent 评价。巨潮资讯网不在本池堆量，待候选形成后按公司与事件定向补证。</p>
<p class="summary">十二个来源按三天窗口进行 URL 去重，共 {payload['total_raw_window']} 条；{complete_count}/12 个来源已验证翻页边界或接口耗尽。首页、算法流和榜单等受限入口不会标成全量完成。</p>
<table><thead><tr><th>来源</th><th>状态</th><th>覆盖</th><th>抓取批次</th><th>页面返回</th><th>窗口</th><th>窗口内条目</th><th>最早抓取时间</th><th>覆盖说明</th></tr></thead><tbody>{''.join(rows)}</tbody></table>
{''.join(details)}</body></html>"""


async def run(search_day: date) -> dict[str, Any]:
    tests = (
        ("界面新闻", collect_jiemian), ("澎湃新闻", collect_thepaper),
        ("虎嗅", collect_huxiu), ("36氪", collect_36kr),
        ("腾讯新闻 CLI", collect_tencent), ("同花顺财经", collect_10jqka),
        ("新京报财经", collect_bjnews), ("第一财经", collect_yicai),
        ("每日经济新闻", collect_nbd), ("凤凰财经", collect_ifeng),
        ("央视财经", collect_cctv_finance), ("新浪财经", collect_sina_finance),
    )
    results = await asyncio.gather(*(
        asyncio.to_thread(collect_timed, source, function, search_day) for source, function in tests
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
