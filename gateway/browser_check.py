"""Real-browser price check: open the product page like a human (headless Chromium),
wait until the page has rendered its price, and look for the expected price in the
visible text. Used when the quick HTML check fails (shops that load prices via JS).
"""
from __future__ import annotations

import asyncio
import re

PAGE_TIMEOUT_MS = 15_000   # max time to open one page
PRICE_WAIT_MS = 6_000      # max time to wait for the price to appear after load
CONCURRENCY = 4


def price_patterns(price: float) -> list[re.Pattern]:
    """Match 8.60 / 8,60 / 8.6 / '8\n60' (split spans) — and 8 for whole numbers."""
    whole, cents = f"{price:.2f}".split(".")
    pats = [rf"(?<![\d.,]){whole}\s*[.,]\s*{cents}(?!\d)",
            rf"(?<![\d.,]){whole}\s*\n\s*{cents}(?!\d)"]
    if cents.endswith("0"):
        pats.append(rf"(?<![\d.,]){whole}[.,]{cents[0]}(?!\d)")
    if cents == "00":
        pats.append(rf"(?<![\d.,]){whole}(?![\d.,])\s*(₾|ლ|GEL|ლარი)")
    return [re.compile(p) for p in pats]


def text_has_price(text: str, price: float) -> bool:
    return any(p.search(text or "") for p in price_patterns(price))


async def _check_one(context, url: str, price: float, sem: asyncio.Semaphore) -> bool:
    async with sem:
        page = await context.new_page()
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=PAGE_TIMEOUT_MS)
            # poll the visible text until the price shows up (or give up)
            deadline = asyncio.get_running_loop().time() + PRICE_WAIT_MS / 1000
            while True:
                text = await page.evaluate("document.body ? document.body.innerText : ''")
                if text_has_price(text, price):
                    return True
                if asyncio.get_running_loop().time() > deadline:
                    return False
                await asyncio.sleep(0.5)
        except Exception:
            return False
        finally:
            await page.close()


async def _check_all(items: list[tuple[str, float]]) -> list[bool]:
    from playwright.async_api import async_playwright

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        context = await browser.new_context(
            user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 "
                       "(KHTML, like Gecko) Chrome/130.0 Safari/537.36 TamaraBot",
            locale="ka-GE")
        # skip heavy resources: faster, less load on shop sites
        await context.route("**/*", lambda r: r.abort()
                            if r.request.resource_type in {"image", "media", "font"} else r.continue_())
        sem = asyncio.Semaphore(CONCURRENCY)
        try:
            return await asyncio.gather(*[_check_one(context, u, p, sem) for u, p in items])
        finally:
            await browser.close()


def check_prices_in_browser(items: list[tuple[str, float]]) -> list[bool]:
    """items = [(url, expected_price)] -> [found?]. Never raises."""
    if not items:
        return []
    try:
        return asyncio.run(_check_all(items))
    except Exception:
        return [False] * len(items)
