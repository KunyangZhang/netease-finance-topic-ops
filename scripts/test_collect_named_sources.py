#!/usr/bin/env python3
"""Offline tests for source parsing and pagination behavior."""

from __future__ import annotations

import types
import unittest
from datetime import date, datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

import collect_named_sources as sources
import requests


SHANGHAI = ZoneInfo("Asia/Shanghai")


class FakeResponse:
    def __init__(
        self, payload: dict | None = None, text: str = "",
        encoding: str | None = None, content: bytes = b"",
    ) -> None:
        self.payload = payload
        self.text = text
        self.encoding = encoding
        self.content = content

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict:
        return self.payload or {}


def flow_page(stamps: list[datetime], callback: str, has_next: bool = True) -> FakeResponse:
    rows = [
        {
            "itemId": index,
            "templateMaterial": {
                "publishTime": int(stamp.timestamp() * 1000),
                "widgetTitle": f"item {index}",
            },
        }
        for index, stamp in enumerate(stamps, start=1)
    ]
    return FakeResponse({
        "code": 0,
        "data": {"itemList": rows, "pageCallback": callback, "hasNextPage": has_next},
    })


class SourceCollectorTests(unittest.TestCase):
    def test_transient_timeout_is_retried(self) -> None:
        response = FakeResponse({"ok": True})
        with patch.object(sources.requests, "get", side_effect=[requests.Timeout("slow"), response]) as get, \
             patch.object(sources.time, "sleep"):
            actual = sources.request_with_retry("get", "https://example.com")
        self.assertIs(actual, response)
        self.assertEqual(get.call_count, 2)

    def test_utf8_html_without_charset_is_not_misdecoded_as_latin1(self) -> None:
        body = "新浪财经：7月份居民消费价格同比上涨0.5%".encode("utf-8")
        response = types.SimpleNamespace(content=body, encoding="ISO-8859-1")
        sources._normalize_response_encoding(response)
        self.assertEqual(response.encoding, "utf-8")
        self.assertEqual(response.content.decode(response.encoding), "新浪财经：7月份居民消费价格同比上涨0.5%")

    def test_encoding_normalizer_keeps_non_utf8_content(self) -> None:
        response = types.SimpleNamespace(content=b"\x93not utf-8", encoding="ISO-8859-1")
        sources._normalize_response_encoding(response)
        self.assertEqual(response.encoding, "ISO-8859-1")

    def test_failed_source_is_marked_incomplete(self) -> None:
        def fail(_search_day):
            raise RuntimeError("offline")

        result = sources.collect_timed("界面新闻", fail, date(2026, 7, 31))
        self.assertEqual(result.status, "error")
        self.assertEqual(result.coverage_status, "incomplete")

    def test_deduplicate_preserves_all_query_provenance(self) -> None:
        rows = sources.deduplicate([
            {"title": "same", "url": "https://example.com/a?from=one", "query": "最新"},
            {"title": "same", "url": "https://example.com/a?from=two", "query": "财经"},
        ])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["queries"], ["最新", "财经"])

    def test_thepaper_keeps_completed_pages_after_later_timeout(self) -> None:
        stamp = datetime(2026, 8, 1, 10, tzinfo=SHANGHAI)
        first_page = FakeResponse({
            "data": {
                "list": [{
                    "pubTimeLong": int(stamp.timestamp() * 1000),
                    "name": "已抓到的新闻", "contId": "123", "link": "",
                }],
                "hasNext": True,
                "startTime": int(stamp.timestamp() * 1000) - 1,
            }
        })
        with patch.object(
            sources,
            "post",
            side_effect=[first_page, requests.Timeout("slow"), requests.Timeout("slow"), requests.Timeout("slow")],
        ):
            result = sources.collect_thepaper(date(2026, 8, 2))
        self.assertEqual(result.status, "incomplete")
        self.assertEqual(len(result.items), 1)
        self.assertEqual(result.items[0]["title"], "已抓到的新闻")
        self.assertIn("财经频道分页API第2页", result.error)

    def test_jiemian_keeps_completed_channels_after_later_timeout(self) -> None:
        markup = """
        <div class="card-list">
          <a href="/article/1.html"></a><div class="card-list__title">窗口内新闻</div>
          <div class="news-footer__date">08/01 10:00</div>
        </div>
        <div class="card-list">
          <a href="/article/2.html"></a><div class="card-list__title">窗口外新闻</div>
          <div class="news-footer__date">07/29 10:00</div>
        </div>
        """
        calls = 0

        def fetch_once_then_timeout(*_args, **_kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                return FakeResponse(text=markup)
            raise requests.Timeout("slow")

        with patch.object(sources, "fetch", side_effect=fetch_once_then_timeout):
            result = sources.collect_jiemian(date(2026, 8, 2))
        self.assertEqual(result.status, "incomplete")
        self.assertEqual(len(result.items), 1)
        self.assertEqual(result.items[0]["title"], "窗口内新闻")
        self.assertIn("金融第1页", result.error)

    def test_old_pinned_story_does_not_end_36kr_stream_early(self) -> None:
        pages = [
            flow_page([
                datetime(2023, 1, 1, tzinfo=SHANGHAI),
                datetime(2026, 7, 29, 12, tzinfo=SHANGHAI),
            ], "next-1"),
            flow_page([datetime(2026, 7, 28, 12, tzinfo=SHANGHAI)], "next-2"),
            flow_page([datetime(2026, 7, 26, 12, tzinfo=SHANGHAI)], "next-3"),
        ]
        with patch.object(sources.requests, "post", side_effect=pages):
            result = sources.fetch_36kr_stream(
                date(2026, 7, 29), "财经", "https://example.com/flow", {}, False
            )
        self.assertEqual(result["pages_fetched"], 3)
        self.assertEqual(len(result["items"]), 2)
        self.assertTrue(result["crossed"])

    def test_route_url_decodes_webview_source(self) -> None:
        self.assertEqual(
            sources.route_url("webview?url=https%3A%2F%2Fexample.com%2Fnotice.pdf"),
            "https://example.com/notice.pdf",
        )


if __name__ == "__main__":
    unittest.main()
