from __future__ import annotations

import base64
import os
from pathlib import Path

from playwright.sync_api import sync_playwright


BASE_URL = os.environ.get("TOPIC_OPS_BASE_URL", "http://127.0.0.1:3102")
EXTRA_HEADERS = None
if os.environ.get("TOPIC_OPS_USER") and os.environ.get("TOPIC_OPS_PASSWORD"):
    encoded = base64.b64encode(
        f"{os.environ['TOPIC_OPS_USER']}:{os.environ['TOPIC_OPS_PASSWORD']}".encode("utf-8")
    ).decode("ascii")
    EXTRA_HEADERS = {
        "Authorization": f"Basic {encoded}",
    }
CHROMIUM = "/root/.cache/ms-playwright/chromium-1187/chrome-linux/chrome"
ARTIFACTS = Path(__file__).resolve().parents[1] / "test-artifacts"


def assert_no_page_overflow(page) -> None:
    width, scroll = page.evaluate("[window.innerWidth, document.documentElement.scrollWidth]")
    if scroll > width:
        raise AssertionError(f"page overflows horizontally: viewport={width}, scroll={scroll}")


def main() -> None:
    ARTIFACTS.mkdir(exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True, executable_path=CHROMIUM)
        desktop = browser.new_context(
            viewport={"width": 1440, "height": 1000},
            extra_http_headers=EXTRA_HEADERS,
        )
        page = desktop.new_page()
        errors = []
        page.on("console", lambda message: errors.append(f"console:{message.type}:{message.text}") if message.type == "error" else None)
        page.on("pageerror", lambda error: errors.append(f"page:{error}"))

        response = page.goto(f"{BASE_URL}/?date=2026-07-30", wait_until="domcontentloaded")
        assert response and response.ok
        page.locator(".card").first.wait_for()
        assert page.locator(".card").count() == 7
        assert page.locator(".article-tag.brief").count() == 4
        assert page.locator(".article-tag.feature").count() == 1
        assert page.locator("#class-filter button[data-class='information_brief']").inner_text().endswith("(4)")

        page.locator("#class-filter button[data-class='information_feature']").click()
        assert page.locator(".card").count() == 1
        assert "康佳集团" in page.locator(".card h3").inner_text()
        page.locator("#class-filter button[data-class='all']").click()

        page.locator("#cmd-input").fill("核验一条临时公告")
        page.locator("#btn-adhoc").click()
        page.locator("#confirm-card").wait_for()
        assert "T4" in page.locator("#confirm-template").inner_text()
        assert "核验一条临时公告" in page.locator("#confirm-prompt").inner_text()
        page.locator("#btn-cancel-confirm").click()

        page.locator("#cmd-input").fill("重点拆解现金流")
        page.locator("#btn-writing-outline").click()
        page.locator("#confirm-card").wait_for()
        assert "T5" in page.locator("#confirm-template").inner_text()
        outline_prompt = page.locator("#confirm-prompt").inner_text()
        assert "重点拆解现金流" in outline_prompt
        assert "DeepSeek初改" in outline_prompt
        assert "DeepSeek终改" in outline_prompt
        page.locator("#btn-cancel-confirm").click()

        for selector in ("#dl-word", "#dl-excel", "#dl-sqlite"):
            assert page.locator(selector).get_attribute("href")

        page.locator(".card").first.click()
        page.locator("#drawer.open").wait_for()
        drawer_text = page.locator("#drawer-body").inner_text()
        assert "稿件分类" in drawer_text
        assert "[object Object]" not in drawer_text
        page.locator("#drawer-close").click()

        assert_no_page_overflow(page)
        page.screenshot(path=str(ARTIFACTS / "dashboard-desktop.png"), full_page=True)

        for route in ("/jobs", "/ledger", "/settings"):
            response = page.goto(BASE_URL + route, wait_until="domcontentloaded")
            assert response and response.ok, route
            assert page.locator("main").inner_text().strip(), route
            assert_no_page_overflow(page)
            if route == "/ledger":
                page.locator(".source-mix-row").first.wait_for()
                assert page.locator(".source-mix-row").count() == 12
                assert page.locator("#tabs").count() == 0
                assert page.locator("#tbl-body").count() == 0
                page.locator("#ledger-search-query").fill("东鹏饮料")
                page.locator("#ledger-search-form button[type='submit']").click()
                page.locator("#ledger-search-results .search-result").first.wait_for()
                assert "尚未形成" in page.locator("#ledger-search-results").inner_text()
                page.locator("#ledger-search-tabs button[data-view='materials']").click()
                page.locator("#ledger-search-results .search-result").first.wait_for()
                assert "DeepSeek" in page.locator("#ledger-search-results").inner_text()
                page.screenshot(path=str(ARTIFACTS / "ledger-search-desktop.png"), full_page=True)
            if route == "/settings":
                page.wait_for_function("document.querySelector('#cfg-port').value !== ''")
                assert page.locator("#cfg-port").input_value() == "3002"
                assert page.locator("#cfg-repo-path").input_value() == "/root/netease-finance-topic-ops"

        page.goto(f"{BASE_URL}/?date=2026-07-30", wait_until="domcontentloaded")
        with page.expect_navigation(wait_until="domcontentloaded"):
            page.locator("#date-next").click()
        assert "date=2026-07-31" in page.url

        mobile = browser.new_context(
            viewport={"width": 390, "height": 844}, device_scale_factor=1,
            extra_http_headers=EXTRA_HEADERS,
        )
        mobile_page = mobile.new_page()
        mobile_errors = []
        mobile_page.on("console", lambda message: mobile_errors.append(message.text) if message.type == "error" else None)
        mobile_page.on("pageerror", lambda error: mobile_errors.append(str(error)))
        response = mobile_page.goto(f"{BASE_URL}/?date=2026-07-30", wait_until="domcontentloaded")
        assert response and response.ok
        mobile_page.locator(".card").first.wait_for()
        assert mobile_page.locator("#btn-writing-outline").is_visible()
        assert_no_page_overflow(mobile_page)
        mobile_page.screenshot(path=str(ARTIFACTS / "dashboard-mobile.png"), full_page=True)

        response = mobile_page.goto(
            f"{BASE_URL}/ledger?q=东鹏饮料",
            wait_until="domcontentloaded",
        )
        assert response and response.ok
        mobile_page.locator(".source-mix-row").first.wait_for()
        assert mobile_page.locator(".source-mix-row").count() == 12
        mobile_page.locator("#ledger-search-results .search-result").first.wait_for()
        assert "尚未形成" in mobile_page.locator("#ledger-search-results").inner_text()
        assert_no_page_overflow(mobile_page)
        mobile_page.screenshot(path=str(ARTIFACTS / "ledger-search-mobile.png"), full_page=True)

        if errors or mobile_errors:
            raise AssertionError(f"browser errors: {errors + mobile_errors}")
        mobile.close()
        desktop.close()
        browser.close()
    print("ui-smoke-ok")


if __name__ == "__main__":
    main()
