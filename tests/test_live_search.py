import json
from pathlib import Path

import pytest

from gateway.catalog import import_csv
from gateway.live_search import (domain_of, list_candidates, parse_json_items, price_on_page,
                                 search_candidates, search_trusted)
from shared.schemas import Category

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture()
def db(tmp_path: Path) -> Path:
    path = tmp_path / "t.db"
    import_csv(FIX / "suppliers.csv", FIX / "catalog.csv", db_path=path)
    return path


def fake(items):
    return lambda prompt: "Here you go:\n```json\n" + json.dumps(items, ensure_ascii=False) + "\n```"


ITEMS = [
    {"title": "ქაღალდი A4 Double A", "price_gel": 14.5, "unit": "შეკვრა", "url": "https://biblusi.ge/p/1", "shop_domain": "biblusi.ge"},
    {"title": "ქაღალდი A4 Sveto", "price_gel": "12,90", "unit": "შეკვრა", "url": "https://www.goodwill.ge/p/2"},
    {"title": "ქაღალდი A4 cheap", "price_gel": 5, "unit": "შეკვრა", "url": "https://random-shop.ge/p/3"},  # not trusted
]


def test_domain_and_json_parsing():
    assert domain_of("https://www.goodwill.ge/shop/1") == "goodwill.ge"
    assert len(parse_json_items(fake(ITEMS)(""))) == 3
    assert parse_json_items("sorry, nothing found") == []


def test_only_trusted_domains_are_kept(db):
    res = search_trusted("A4 ქაღალდი", Category.office, 10, "შეკვრა",
                         searcher=fake(ITEMS), fetch=lambda u: "<b>14.50 ₾</b>",
                         browser_check=lambda items: [False] * len(items), db_path=db)
    assert {p.url for p in res.products} == {"https://biblusi.ge/p/1", "https://www.goodwill.ge/p/2"}
    assert not res.stale


def test_price_verification_html_then_browser(db):
    seen = []

    def browser(items):  # 12.90 page renders its price only via JS -> browser finds it
        seen.extend(items)
        return [True for _ in items]

    res = search_trusted("A4 ქაღალდი", Category.office, searcher=fake(ITEMS),
                         fetch=lambda u: "price 14,50 GEL", browser_check=browser, db_path=db)
    v = {p.price_gel: (p.characteristics["price_verified"], p.characteristics["verified_by"]) for p in res.products}
    assert v == {14.5: ("yes", "html"), 12.9: ("yes", "browser")}
    assert [pr for _, pr in seen] == [12.9]  # only the failed one went to the browser


def test_price_not_found_anywhere_is_unverified(db):
    res = search_trusted("A4 ქაღალდი", Category.office, searcher=fake(ITEMS),
                         fetch=lambda u: "", browser_check=lambda items: [False] * len(items), db_path=db)
    assert {p.characteristics["price_verified"] for p in res.products} == {"no"}
    assert price_on_page("<span>12.30</span>", 12.3) and not price_on_page("112.30", 12.3)


def test_cache_then_fallback_when_search_breaks(db):
    search_trusted("A4 ქაღალდი", Category.office, searcher=fake(ITEMS), fetch=lambda u: "",
                   browser_check=lambda items: [False] * len(items), db_path=db)

    def broken(prompt):
        raise RuntimeError("429 quota")

    cached = search_trusted("A4 ქაღალდი", Category.office, searcher=broken, db_path=db)
    assert len(cached.products) == 2 and not cached.stale  # fresh cache hit, no call
    stale = search_trusted("A4 ქაღალდი", Category.office, searcher=broken, db_path=db, use_cache=False)
    assert stale.stale and len(stale.products) == 2 and "ვერ მოხერხდა" in stale.note_ka


def test_fallback_to_db_products_when_nothing_cached(db):
    res = search_trusted("ცოცხი", Category.household, searcher=lambda p: "[]", db_path=db)
    assert res.stale and res.products and all("ცოცხი" in p.title_ka for p in res.products)


def test_candidates_only_if_notably_cheaper_and_not_trusted(db):
    cands = [
        {"title": "A4 paper", "price_gel": 10.0, "url": "https://newshop.ge/a4"},      # 31% cheaper -> yes
        {"title": "A4 paper", "price_gel": 14.0, "url": "https://othershop.ge/a4"},    # 3% cheaper -> no
        {"title": "A4 paper", "price_gel": 9.0, "url": "https://biblusi.ge/a4"},       # trusted -> no
    ]
    found = search_candidates("A4 ქაღალდი", Category.office, best_trusted_price=14.5,
                              searcher=fake(cands), db_path=db)
    assert [c["domain"] for c in found] == ["newshop.ge"]
    assert list_candidates(db)[0]["saving_pct"] == pytest.approx(31.0, abs=0.1)


def test_browser_price_patterns():
    from gateway.browser_check import text_has_price
    assert text_has_price("ფასი: 8.60 ₾", 8.6)
    assert text_has_price("8,60", 8.6) and text_has_price("8.6 ₾", 8.6)
    assert text_has_price("69\n95\n₾", 69.95)          # split spans
    assert not text_has_price("18.60", 8.6) and not text_has_price("8.605", 8.6)
