#!/usr/bin/env python3
"""Offline tests for source parsing and pagination behavior."""

from __future__ import annotations

import unittest
from datetime import date, datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

import collect_named_sources as sources


SHANGHAI = ZoneInfo("Asia/Shanghai")


class FakeResponse:
    def __init__(self, payload: dict) -> None:
        self.payload = payload

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict:
        return self.payload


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
