from datetime import date

from gateway.optimizer import ItemRequest, analysis_ka, build_alternatives, pack_size, units_to_buy
from shared.schemas import Category, Product, Supplier


def sup(sid, fee=5.0, free=None, days=1):
    return Supplier(id=sid, name=f"Shop{sid}", website=f"https://{sid.lower()}.ge", categories=[Category.office],
                    delivery_fee_gel=fee, free_delivery_from_gel=free, delivery_days=days)


def prod(pid, sid, price, title="x", unit="ცალი", pack=None, **kw):
    chars = {"pack_qty": str(pack)} if pack else {}
    return Product(id=pid, supplier_id=sid, title_ka=title, characteristics=chars, category=Category.office,
                   unit=unit, price_gel=price, url=f"https://{sid.lower()}.ge/{pid}", snapshot_date=date.today(), **kw)


def test_pack_math():
    tp = prod("t", "A", 5.5, title="ტუალეტის ქაღალდი 4ც", unit="შეკვრა", pack=4)
    assert pack_size(tp) == 4 and units_to_buy(10, "რულონი", tp) == 3        # 10 rolls -> 3 packs of 4
    assert pack_size(prod("b", "A", 1.75, title="ქაღალდი 1*48ც")) == 48
    assert units_to_buy(10, "შეკვრა", prod("p", "A", 8.6, unit="შეკვრა", pack=500)) == 10  # 10 packs of paper
    assert units_to_buy(10, "შეკვრა", prod("p", "A", 8.6, unit="ცალი", pack=500)) == 10   # shop calls it "piece"
    assert units_to_buy(1, "ცალი", prod("c", "A", 4.17)) == 1


def test_delivery_makes_split_not_worth_it():
    sups = {"A": sup("A", fee=5), "B": sup("B", fee=5)}
    items = [ItemRequest("ქაღალდი", 1, "ცალი", [prod("a1", "A", 10), prod("b1", "B", 9)]),
             ItemRequest("ცოცხი", 1, "ცალი", [prod("a2", "A", 5), prod("b2", "B", 6)])]
    baskets, missing = build_alternatives(items, sups)
    # split A+B = 9+5+10 delivery = 24 ; all A = 15+5 = 20 ; all B = 15+5 = 20 -> one shop wins
    assert baskets[0].total_gel == 20 and baskets[0].suppliers_count == 1
    assert [b.rank for b in baskets] == [1, 2, 3] and baskets[2].total_gel == 24 and not missing
    assert baskets[0].total_gel <= baskets[1].total_gel <= baskets[2].total_gel


def test_free_delivery_threshold_applies():
    sups = {"A": sup("A", fee=5, free=50), "B": sup("B", fee=0)}
    items = [ItemRequest("მაგიდა", 1, "ცალი", [prod("a", "A", 52), prod("b", "B", 55)])]
    baskets, _ = build_alternatives(items, sups)
    assert baskets[0].lines[0].product_id == "a" and baskets[0].total_gel == 52  # free delivery above 50


def test_quarantined_and_out_of_stock_never_used():
    sups = {"A": sup("A")}
    items = [ItemRequest("ქაღალდი", 1, "ცალი", [prod("q", "A", 1, quarantined=True),
                                               prod("o", "A", 2, in_stock=False), prod("ok", "A", 9)])]
    baskets, _ = build_alternatives(items, sups)
    assert {l.product_id for b in baskets for l in b.lines} == {"ok"}


def test_missing_item_reported():
    baskets, missing = build_alternatives([ItemRequest("ქაღალდი", 1, "ცალი", [prod("a", "A", 9)]),
                                           ItemRequest("ჭიქა", 10, "ცალი", [])], {"A": sup("A")})
    assert missing == ["ჭიქა"] and baskets[0].total_gel == 14


def test_note_single_shop_within_threshold_and_hash():
    sups = {"A": sup("A", fee=0, days=3), "B": sup("B", fee=0, days=1)}
    items = [ItemRequest("ქაღალდი", 1, "ცალი", [prod("a1", "A", 50), prod("b1", "B", 51)]),
             ItemRequest("ცოცხი", 1, "ცალი", [prod("a2", "A", 50), prod("b2", "B", 50)])]
    baskets, _ = build_alternatives(items, sups, small_difference_pct=5)
    assert baskets[0].total_gel == 100 and baskets[0].suppliers_count == 1
    assert "რეკომენდაცია" in baskets[0].note_ka and "1 დღეში" in baskets[0].note_ka  # B is faster, +1%
    assert len(baskets[0].price_snapshot_hash) == 64
    assert len({b.price_snapshot_hash for b in baskets}) == len(baskets)


def test_analysis_text():
    sups = {"A": sup("A")}
    items = [ItemRequest("ქაღალდი", 10, "შეკვრა", [prod("a", "A", 8.6, unit="შეკვრა", pack=500)])]
    baskets, missing = build_alternatives(items, sups)
    text = analysis_ka(items, {"ქაღალდი": {"ShopA": "✅ 1 შეთავაზება"}}, baskets, sups, missing)
    assert "10 × 8.60 ₾ = 86.00 ₾" in text and "ვარიანტი #1 — სულ 91.00 ₾" in text


def test_no_huge_overbuy():
    sups = {"A": sup("A", fee=0)}
    six = prod("six", "A", 83.95, title="ყავა 6*1კგ", unit="შეკვრა", pack=6)
    one = prod("one", "A", 106, title="ყავა 1კგ", unit="კგ")
    baskets, _ = build_alternatives([ItemRequest("ყავა", 2, "კგ", [six, one])], sups)
    assert {l.product_id for b in baskets for l in b.lines} == {"one"} and baskets[0].total_gel == 212


def test_alternatives_use_different_shop_sets():
    sups = {"A": sup("A", fee=0), "B": sup("B", fee=0)}
    items = [ItemRequest("ქაღალდი", 1, "ცალი", [prod("a1", "A", 10), prod("a1b", "A", 10.5), prod("b1", "B", 12)]),
             ItemRequest("ცოცხი", 1, "ცალი", [prod("a2", "A", 5), prod("b2", "B", 6)])]
    baskets, _ = build_alternatives(items, sups)
    assert [frozenset(d.supplier_id for d in b.delivery) for b in baskets] == \
        [frozenset("A"), frozenset("AB"), frozenset("B")]


def test_weight_requests_use_net_weight_from_title():
    sups = {"A": sup("A", fee=0)}
    small = prod("s", "A", 7.78, title="ყავა დაფქვილი/ლებო/100გრ")
    mid = prod("m", "A", 16.95, title="იაკობზ მონარქი 230გრ დაფქული ყავა")
    case = prod("c", "A", 29.95, title="PELLINI ყავა 20x250 გ")          # 5 kg -> too much
    unknown = prod("u", "A", 3.0, title="ყავა უცნობი წონა")               # weight unknown -> excluded
    assert units_to_buy(1, "კგ", small) == 10 and units_to_buy(1, "კგ", mid) == 5
    baskets, _ = build_alternatives([ItemRequest("ყავა", 1, "კგ", [small, mid, case, unknown])], sups)
    assert baskets[0].lines[0].product_id == "s" and baskets[0].total_gel == 77.8
    assert {l.product_id for b in baskets for l in b.lines} <= {"s", "m"}


def test_suspiciously_cheap_per_kg_is_excluded():
    sups = {"A": sup("A", fee=0)}
    offers = [prod("a", "A", 7.78, title="ყავა 100გრ"), prod("b", "A", 20.5, title="ყავა 250გრ"),
              prod("c", "A", 16.95, title="ყავა 230გრ"), prod("p", "A", 29.95, title="PELLINI ყავა 6x185 გ")]
    baskets, _ = build_alternatives([ItemRequest("ყავა", 1, "კგ", offers)], sups)
    assert "p" not in {l.product_id for b in baskets for l in b.lines}


def test_discount_shown_and_wins_ties_but_price_decides():
    sups = {"A": sup("A", fee=0), "B": sup("B", fee=0)}
    sale = prod("s", "A", 10, title="ქაღალდი")
    sale.characteristics.update({"old_price_gel": "14.00", "discount_pct": "29"})
    same = prod("n", "B", 10, title="ქაღალდი")
    cheaper = prod("c", "B", 9, title="ქაღალდი")
    items = [ItemRequest("ქაღალდი", 1, "ცალი", [sale, same])]
    baskets, _ = build_alternatives(items, sups)
    assert baskets[0].lines[0].product_id == "s"                       # equal price -> discounted first
    assert "🔥 ფასდაკლება -29%" in analysis_ka(items, {}, baskets, sups, [])
    baskets, _ = build_alternatives([ItemRequest("ქაღალდი", 1, "ცალი", [sale, cheaper])], sups)
    assert baskets[0].lines[0].product_id == "c"                       # cheaper still wins
