"""Live product search on the company's trusted shop websites (+ open-web candidates).

How it works
1. Gemini with Google Search grounding is asked to find the product ONLY on the trusted
   domains of the right category and to answer as JSON.
2. Every result whose domain is not trusted is dropped (never trust the model blindly).
3. Each price is checked on the real product page (price_verified = yes/no).
4. Results are cached in SQLite with a snapshot date (few LLM calls, free-tier friendly).
5. If search fails (network, quota), we fall back to the last cached results, then to
   products already in the DB — and say so (stale=True).

Candidates: the same search on the open web, excluding trusted domains. They are stored
in `candidates` and are NEVER buyable until a company user adds the shop to the trusted list.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime, UTC
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse

from gateway.catalog import connect, get_products, get_suppliers
from shared import config
from shared.config import DB_PATH
from shared.schemas import Category, Product, Supplier

CACHE_TTL_S = 6 * 3600
CANDIDATE_MIN_SAVING_PCT = 10.0

EXTRA_SCHEMA = """
CREATE TABLE IF NOT EXISTS search_cache (
    key TEXT PRIMARY KEY, ts REAL NOT NULL, product_ids TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS candidates (
    id TEXT PRIMARY KEY, domain TEXT NOT NULL, title TEXT NOT NULL, price_gel REAL NOT NULL,
    url TEXT NOT NULL, query TEXT NOT NULL, category TEXT NOT NULL,
    saving_pct REAL, found_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending'
);
"""

# A searcher takes a prompt and returns the model's raw text answer. Injected in tests.
Searcher = Callable[[str], str]


@dataclass
class SearchResult:
    products: list[Product]
    stale: bool = False          # True = fallback data, not a fresh search
    note_ka: str = ""
    errors: list[str] = field(default_factory=list)


# ------------------------------------------------------------------ helpers
def domain_of(url: str) -> str:
    host = urlparse(url if "://" in url else "https://" + url).netloc.lower()
    return host[4:] if host.startswith("www.") else host


def _db(db_path: Path) -> sqlite3.Connection:
    conn = connect(db_path)
    conn.executescript(EXTRA_SCHEMA)
    return conn


def parse_json_items(text: str) -> list[dict]:
    """Pull the first JSON array out of the model's answer (it may wrap it in prose/```)."""
    if not text:
        return []
    m = re.search(r"\[.*\]", text, re.S)
    if not m:
        return []
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError:
        return []
    return [d for d in data if isinstance(d, dict)]


def _price(v) -> float | None:
    try:
        p = float(str(v).replace(",", ".").replace("₾", "").replace("GEL", "").strip())
        return p if p > 0 else None
    except (TypeError, ValueError):
        return None


def gemini_searcher(model: str | None = None) -> Searcher:
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=config.get("GEMINI_API_KEY"),
                          http_options=types.HttpOptions(timeout=90_000))
    cfg = types.GenerateContentConfig(
        tools=[types.Tool(google_search=types.GoogleSearch())],
        thinking_config=types.ThinkingConfig(thinking_budget=0),
        temperature=0,
    )

    def run(prompt: str) -> str:
        delay = 2.0
        for attempt in range(3):  # retry with backoff (rate limits)
            try:
                r = client.models.generate_content(model=model or config.AGENT_MODEL,
                                                   contents=prompt, config=cfg)
                return r.text or ""
            except Exception:
                if attempt == 2:
                    raise
                time.sleep(delay)
                delay *= 2
        return ""

    return run


def _prompt(query: str, qty: float, unit: str, domains: list[str] | None, exclude: list[str] | None) -> str:
    where = (f"ONLY on these Georgian online shops: {', '.join(domains)}."
             if domains else
             "on Georgian online shops (.ge). Do NOT use these shops: " + ", ".join(exclude or []) + ".")
    return (
        f"Search the web for the product \"{query}\" (needed: {qty} {unit}) {where}\n"
        "Return ONLY a JSON array (max 8 items) of objects with keys: "
        "title (as written on the shop page), price_gel (number, price for one selling unit), "
        "unit (selling unit, e.g. შეკვრა/ცალი/კგ), pack_qty (number of pieces per selling unit or 1), "
        "url (exact product page URL), shop_domain, in_stock (true/false). "
        "Use only prices you actually found on the page. No prose."
    )


# ------------------------------------------------------------------ price check
def _fetch(url: str) -> str:
    import httpx
    r = httpx.get(url, timeout=8, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0 TamaraBot"})
    return r.text if r.status_code == 200 else ""


def price_on_page(html: str, price: float) -> bool:
    if not html:
        return False
    variants = {f"{price:.2f}", f"{price:.2f}".replace(".", ","), f"{price:g}"}
    if price == int(price):
        variants.add(str(int(price)))
    return any(re.search(r"(?<![\d.,])" + re.escape(v) + r"(?![\d])", html) for v in variants)


def verify_prices(products: list[Product], fetch: Callable[[str], str] = _fetch,
                  browser_check: Callable[[list[tuple[str, float]]], list[bool]] | None = None) -> None:
    """Two-stage check: quick HTML fetch first; pages that fail it are opened in a real
    (headless) browser that waits for the JS-rendered price. Sets characteristics
    price_verified = yes/no and verified_by = html/browser."""
    def quick(p: Product) -> bool:
        try:
            return price_on_page(fetch(p.url), p.price_gel)
        except Exception:
            return False

    with ThreadPoolExecutor(max_workers=6) as pool:
        quick_ok = list(pool.map(quick, products))
    pending = [p for p, ok in zip(products, quick_ok) if not ok]
    for p, ok in zip(products, quick_ok):
        if ok:
            p.characteristics.update(price_verified="yes", verified_by="html")
    if not pending:
        return
    if browser_check is None:
        from gateway.browser_check import check_prices_in_browser as browser_check
    results = browser_check([(p.url, p.price_gel) for p in pending])
    for p, ok in zip(pending, results):
        p.characteristics.update(price_verified="yes" if ok else "no",
                                 verified_by="browser" if ok else "none")


# ------------------------------------------------------------------ main search
def _to_product(d: dict, sup: Supplier, category: Category) -> Product | None:
    price, url, title = _price(d.get("price_gel")), str(d.get("url") or ""), str(d.get("title") or "").strip()
    if not (price and url.startswith("http") and title):
        return None
    chars = {"source": "live_search"}
    if d.get("pack_qty"):
        chars["pack_qty"] = str(d["pack_qty"])
    return Product(
        id="L-" + hashlib.sha1(url.encode()).hexdigest()[:12],
        supplier_id=sup.id, title_ka=title, characteristics=chars, category=category,
        unit=str(d.get("unit") or "ცალი"), price_gel=price, vat_included=True,
        in_stock=bool(d.get("in_stock", True)), url=url, snapshot_date=date.today(),
    )


def _save_products(conn: sqlite3.Connection, products: list[Product]) -> None:
    with conn:
        conn.executemany(
            "INSERT OR REPLACE INTO products (id, supplier_id, category, quarantined, data) VALUES (?,?,?,?,?)",
            [(p.id, p.supplier_id, p.category.value, int(p.quarantined), p.model_dump_json()) for p in products])


def _load_products(conn: sqlite3.Connection, ids: list[str]) -> list[Product]:
    out = []
    for pid in ids:
        row = conn.execute("SELECT data FROM products WHERE id=?", (pid,)).fetchone()
        if row:
            out.append(Product.model_validate_json(row[0]))
    return out


def _local_match(products: list[Product], query: str) -> list[Product]:
    words = [w for w in re.split(r"\W+", query.lower()) if len(w) > 1]
    return [p for p in products if words and sum(w in p.title_ka.lower() for w in words) >= max(1, len(words) // 2)]


def search_trusted(query: str, category: Category, qty: float = 1, unit: str = "ცალი",
                   searcher: Searcher | None = None, fetch: Callable[[str], str] = _fetch,
                   browser_check: Callable | None = None,
                   db_path: Path = DB_PATH, use_cache: bool = True) -> SearchResult:
    conn = _db(db_path)
    key = f"{category.value}|{query.strip().lower()}"
    sups = [s for s in get_suppliers(db_path) if category in s.categories]
    by_domain = {domain_of(s.website): s for s in sups}

    if use_cache:
        row = conn.execute("SELECT ts, product_ids FROM search_cache WHERE key=?", (key,)).fetchone()
        if row and time.time() - row[0] < CACHE_TTL_S:
            prods = _load_products(conn, json.loads(row[1]))
            conn.close()
            return SearchResult(prods, note_ka="ქეშიდან (ბოლო 6 საათის ძებნა)")

    errors: list[str] = []
    try:
        if not by_domain:
            raise RuntimeError("ამ კატეგორიაში სანდო მაღაზია არ არის")
        raw = (searcher or gemini_searcher())(_prompt(query, qty, unit, sorted(by_domain), None))
        products = []
        for d in parse_json_items(raw):
            dom = domain_of(str(d.get("url") or d.get("shop_domain") or ""))
            sup = by_domain.get(dom)
            if sup is None:  # not a trusted shop -> drop, never trust the model blindly
                continue
            p = _to_product(d, sup, category)
            if p:
                products.append(p)
        if not products:
            raise RuntimeError("სანდო მაღაზიებში შედეგი ვერ მოიძებნა")
        verify_prices(products, fetch, browser_check)
        _save_products(conn, products)
        with conn:
            conn.execute("INSERT OR REPLACE INTO search_cache VALUES (?,?,?)",
                         (key, time.time(), json.dumps([p.id for p in products])))
        conn.close()
        return SearchResult(products, note_ka=f"ცოცხალი ძებნა, {date.today().isoformat()}")
    except Exception as e:
        errors.append(str(e)[:200])

    # ---- fallback 1: last cached results, any age
    row = conn.execute("SELECT ts, product_ids FROM search_cache WHERE key=?", (key,)).fetchone()
    if row:
        prods = _load_products(conn, json.loads(row[1]))
        conn.close()
        when = datetime.fromtimestamp(row[0], UTC).strftime("%Y-%m-%d %H:%M")
        return SearchResult(prods, stale=True, errors=errors,
                            note_ka=f"ცოცხალი ძებნა ვერ მოხერხდა — ვიყენებ {when}-ის ფასებს")
    conn.close()
    # ---- fallback 2: products already in the DB for trusted shops
    local = [p for p in _local_match(get_products(db_path, category), query) if p.supplier_id in {s.id for s in sups}]
    return SearchResult(local, stale=True, errors=errors,
                        note_ka="ცოცხალი ძებნა ვერ მოხერხდა — ვიყენებ ბაზაში შენახულ ფასებს")


# ------------------------------------------------------------------ candidates
def search_candidates(query: str, category: Category, best_trusted_price: float | None,
                      qty: float = 1, unit: str = "ცალი", searcher: Searcher | None = None,
                      db_path: Path = DB_PATH) -> list[dict]:
    """Open-web search outside the trusted list. Returns only notably cheaper shops."""
    trusted = sorted({domain_of(s.website) for s in get_suppliers(db_path, trusted_only=False)})
    try:
        raw = (searcher or gemini_searcher())(_prompt(query, qty, unit, None, trusted))
    except Exception:
        return []
    found = []
    for d in parse_json_items(raw):
        url = str(d.get("url") or "")
        dom, price = domain_of(url), _price(d.get("price_gel"))
        if not (url.startswith("http") and price) or dom in trusted:
            continue
        saving = None if not best_trusted_price else round(100 * (best_trusted_price - price) / best_trusted_price, 1)
        if best_trusted_price and (saving is None or saving < CANDIDATE_MIN_SAVING_PCT):
            continue
        found.append({"id": "C-" + hashlib.sha1(url.encode()).hexdigest()[:12], "domain": dom,
                      "title": str(d.get("title") or "")[:200], "price_gel": price, "url": url,
                      "query": query, "category": category.value, "saving_pct": saving,
                      "found_at": datetime.now(UTC).isoformat(), "status": "pending"})
    conn = _db(db_path)
    with conn:
        conn.executemany("""INSERT OR IGNORE INTO candidates
            (id, domain, title, price_gel, url, query, category, saving_pct, found_at, status)
            VALUES (:id,:domain,:title,:price_gel,:url,:query,:category,:saving_pct,:found_at,:status)""", found)
    conn.close()
    return found


def list_candidates(db_path: Path = DB_PATH, status: str = "pending") -> list[dict]:
    conn = _db(db_path)
    conn.row_factory = sqlite3.Row
    rows = [dict(r) for r in conn.execute("SELECT * FROM candidates WHERE status=? ORDER BY saving_pct DESC", (status,))]
    conn.close()
    return rows
