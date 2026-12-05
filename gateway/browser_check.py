"""Real browser (headless Chromium via Playwright).

- read_pages(urls): open pages like a human, wait for JS-rendered prices, return the
  visible text + links of each page (Tamara reads prices herself from real pages).
- check_prices_in_browser(items): re-open product pages and confirm the expected price
  is still shown (used for re-validation before payment).
"""
from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field

PAGE_TIMEOUT_MS = 20_000   # max time to open one page
PRICE_WAIT_MS = 6_000      # max wait for a price to appear after load
CONCURRENCY = 6
MAX_TEXT = 12_000
MAX_LINKS = 200
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/130.0 Safari/537.36 TamaraBot")

ANY_PRICE = re.compile(r"\d+\s*[.,]\s*\d{2}\s*(₾|ლ|GEL)|(₾|GEL)\s*\d+")


@dataclass
class PageData:
    url: str                 # final URL after redirects
    ok: bool                 # HTTP 2xx and some text
    status: int | None = None
    title: str = ""
    text: str = ""
    links: list[tuple[str, str]] = field(default_factory=list)  # (link text, absolute href)
    og_image: str = ""                                           # page's main image (og:image)
    images: list[tuple[str, str]] = field(default_factory=list)  # (alt text, absolute src)


def price_patterns(price: float) -> list[re.Pattern]:
    """Match 8.60 / 8,60 / 8.6 / '8\\n60' (split spans) — and 8 ₾ for whole numbers."""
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


async def _new_context(pw):
    browser = await pw.chromium.launch(headless=True)
    context = await browser.new_context(user_agent=UA, locale="ka-GE")
    await context.route("**/*", lambda r: r.abort()
                        if r.request.resource_type in {"image", "media", "font"} else r.continue_())
    return browser, context


async def _wait_for(page, predicate, wait_ms: int) -> str:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + wait_ms / 1000
    text = ""
    while True:
        text = await page.evaluate("document.body ? document.body.innerText : ''")
        if predicate(text) or loop.time() > deadline:
            return text
        await asyncio.sleep(0.5)


async def _read_one(context, url: str, sem: asyncio.Semaphore) -> PageData:
    async with sem:
        page = await context.new_page()
        try:
            resp = await page.goto(url, wait_until="domcontentloaded", timeout=PAGE_TIMEOUT_MS)
            status = resp.status if resp else None
            text = await _wait_for(page, lambda t: bool(ANY_PRICE.search(t or "")), PRICE_WAIT_MS)
            links = await page.evaluate(
                """() => Array.from(document.querySelectorAll('a[href]'))
                     .map(a => [(a.innerText || a.title || '').trim().slice(0, 150), a.href])
                     .filter(x => x[0] && x[1].startsWith('http'))""")
            og = await page.evaluate(
                """() => { const m = document.querySelector('meta[property="og:image"], meta[name="og:image"]');
                           return m ? new URL(m.content, location.href).href : ''; }""")
            imgs = await page.evaluate(
                """() => Array.from(document.images)
                     .map(i => [(i.alt || '').trim().slice(0, 150), i.currentSrc || i.src || i.dataset.src || ''])
                     .filter(x => x[1].startsWith('http') && !/logo|icon|sprite|banner|placeholder|broken|no-image|noimage|no_image|default-image/i.test(x[1]))""")
            seen, uniq = set(), []
            for t, h in links:
                if h not in seen:
                    seen.add(h)
                    uniq.append((t, h))
            ok = bool(status and 200 <= status < 300 and text.strip())
            img_seen, img_uniq = set(), []
            for a, s in imgs:
                if s not in img_seen:
                    img_seen.add(s)
                    img_uniq.append((a, s))
            return PageData(url=page.url, ok=ok, status=status, title=await page.title(),
                            text=text[:MAX_TEXT], links=uniq[:MAX_LINKS], og_image=og or "",
                            images=img_uniq[:60])
        except Exception:
            return PageData(url=url, ok=False)
        finally:
            await page.close()


async def _read_all(urls: list[str]) -> list[PageData]:
    from playwright.async_api import async_playwright
    async with async_playwright() as pw:
        browser, context = await _new_context(pw)
        sem = asyncio.Semaphore(CONCURRENCY)
        try:
            return await asyncio.gather(*[_read_one(context, u, sem) for u in urls])
        finally:
            await browser.close()


def read_pages(urls: list[str]) -> list[PageData]:
    """Open pages in a real browser and return their visible text and links. Never raises."""
    if not urls:
        return []
    try:
        return asyncio.run(_read_all(urls))
    except Exception:
        return [PageData(url=u, ok=False) for u in urls]


async def _check_one(context, url: str, price: float, sem: asyncio.Semaphore) -> bool:
    async with sem:
        page = await context.new_page()
        try:
            resp = await page.goto(url, wait_until="domcontentloaded", timeout=PAGE_TIMEOUT_MS)
            if resp and resp.status >= 400:
                return False
            text = await _wait_for(page, lambda t: text_has_price(t, price), PRICE_WAIT_MS)
            return text_has_price(text, price)
        except Exception:
            return False
        finally:
            await page.close()


async def _check_all(items: list[tuple[str, float]]) -> list[bool]:
    from playwright.async_api import async_playwright
    async with async_playwright() as pw:
        browser, context = await _new_context(pw)
        sem = asyncio.Semaphore(CONCURRENCY)
        try:
            return await asyncio.gather(*[_check_one(context, u, p, sem) for u, p in items])
        finally:
            await browser.close()


def check_prices_in_browser(items: list[tuple[str, float]]) -> list[bool]:
    """items = [(url, expected_price)] -> [still shown?]. Never raises."""
    if not items:
        return []
    try:
        return asyncio.run(_check_all(items))
    except Exception:
        return [False] * len(items)
