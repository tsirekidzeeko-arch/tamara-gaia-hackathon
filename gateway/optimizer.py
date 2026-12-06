"""Deterministic basket optimizer (all numbers computed in code, never by the LLM).

Input : for every requested item, the offers found (Products) and how many the user needs.
Output: the 3 cheapest baskets INCLUDING delivery, sorted by total price.

Rules (CLAUDE.md §1, §6.2):
- different items may come from different shops; delivery fee is added once per shop,
  free above the shop's free-delivery threshold;
- if splitting across shops does not save money after delivery, fewer shops win
  (ties broken by fewer shops, then faster delivery);
- quarantined / out-of-stock offers are never used;
- a slightly more expensive option (<= company small_difference_pct) that is single-shop
  or faster is mentioned as a note on the recommendation.
"""
from __future__ import annotations

import hashlib
import itertools
import json
import math
from urllib.parse import quote, unquote
import re
from dataclasses import dataclass, field
from uuid import uuid4

from shared.schemas import Basket, BasketDelivery, BasketLine, Product, Supplier
from shared.sustainability import delivery_co2_kg, eco_labels

MAX_OFFERS_PER_ITEM = 5        # cheapest N offers per item considered in combinations
MAX_COMBINATIONS = 20_000
MAX_OVERBUY = 1.5              # never buy more than 150% of what was asked (e.g. 6 kg pack for 2 kg)
# selling units that are packs of smaller pieces
PACK_UNITS = {"შეკვრა", "პაკეტი", "ყუთი", "კოლოფი", "ნაკრები", "pack", "box"}
PIECE_UNITS = {"ცალი", "რულონი", "ფურცელი", "ბოთლი", "piece", "roll", "sheet"}


@dataclass
class ItemRequest:
    name: str                 # what the employee asked for, e.g. "ტუალეტის ქაღალდი"
    qty: float                # how many
    unit: str                 # in which unit, e.g. "რულონი"
    offers: list[Product] = field(default_factory=list)
    buy_qty_override: dict[str, int] = field(default_factory=dict)  # product_id -> selling units


@dataclass
class Option:
    """One way to fulfil one item: a product and how many selling units to buy."""
    item: str
    product: Product
    buy_qty: int

    @property
    def line_total(self) -> float:
        return round(self.product.price_gel * self.buy_qty, 2)


def pack_size(p: Product) -> float:
    """Pieces per selling unit, from pack_qty or the title (e.g. '1*48ც', '6*1კგ', 'x12')."""
    try:
        n = float(p.characteristics.get("pack_qty", "") or 0)
        if n > 0:
            return n
    except ValueError:
        pass
    m = re.search(r"(\d+)\s*[*x×]\s*(\d+)", p.title_ka)
    if m:
        return float(m.group(2)) if m.group(1) == "1" else float(m.group(1))
    return 1.0


# weight / volume units -> (factor to base unit, dimension)
MEASURE_UNITS = {"კგ": (1000, "g"), "kg": (1000, "g"), "კილო": (1000, "g"), "კილოგრამი": (1000, "g"),
                 "გრ": (1, "g"), "გ": (1, "g"), "g": (1, "g"), "gr": (1, "g"), "გრამი": (1, "g"),
                 "ლ": (1000, "ml"), "l": (1000, "ml"), "ლიტრი": (1000, "ml"),
                 "მლ": (1, "ml"), "ml": (1, "ml")}
_MEAS_RE = re.compile(r"(?:(\d+)\s*[x×*]\s*)?(\d+(?:[.,]\d+)?)\s*(კგ|kg|გრ|gr|გ|g|მლ|ml|ლ|l)(?![a-zა-ჰ])",
                      re.IGNORECASE)


def request_measure(qty: float, unit: str) -> tuple[float, str] | None:
    """'2', 'კგ' -> (2000, 'g'); None if the request is in pieces/packs."""
    u = MEASURE_UNITS.get((unit or "").strip().lower().rstrip("."))
    return (qty * u[0], u[1]) if u else None


def product_measure(p: Product) -> tuple[float, str] | None:
    """Net weight/volume of ONE selling unit from the title, e.g. '6x185 გ' -> (1110, 'g')."""
    m = _MEAS_RE.search(p.title_ka.lower())
    if not m:
        return None
    count = float(m.group(1)) if m.group(1) else 1.0
    size = float(m.group(2).replace(",", "."))
    factor, dim = MEASURE_UNITS[m.group(3).lower()]
    return count * size * factor, dim


def units_to_buy(req_qty: float, req_unit: str, p: Product) -> int:
    """How many selling units cover the requested quantity (always rounded up)."""
    want = request_measure(req_qty, req_unit)
    if want:                     # "1 კგ ყავა": shop sells 100 გრ packs -> 10 packs
        have = product_measure(p)
        if have and have[1] == want[1] and have[0] > 0:
            return max(1, math.ceil(want[0] / have[0] - 1e-9))
    if req_unit in PACK_UNITS:  # "10 შეკვრა ქაღალდი" -> 10 packs, whatever is inside a pack
        return max(1, math.ceil(req_qty))
    size = pack_size(p)
    if size > 1 and (req_unit in PIECE_UNITS or req_unit != p.unit) and p.unit not in PIECE_UNITS - {"ცალი"}:
        # e.g. need 20 rolls, shop sells packs of 4 -> 5 packs; need 2 kg, shop sells 6*1kg -> 1 pack
        if req_unit in PACK_UNITS and p.unit in PACK_UNITS:
            return max(1, math.ceil(req_qty))
        return max(1, math.ceil(req_qty / size))
    return max(1, math.ceil(req_qty))


def overbuy_ratio(item: ItemRequest, o: "Option") -> float:
    """How much more than requested this option delivers (pieces/kg); 1.0 = exact.
    A weight/volume request with an unknown product weight is not comparable -> infinite."""
    want = request_measure(item.qty, item.unit)
    if want:
        have = product_measure(o.product)
        if not have or have[1] != want[1]:
            return math.inf
        return o.buy_qty * have[0] / max(want[0], 1e-9)
    size = pack_size(o.product)
    if size <= 1 or item.unit in PACK_UNITS:
        return o.buy_qty / max(item.qty, 1e-9) if item.qty >= 1 else 1.0
    return (o.buy_qty * size) / max(item.qty, 1e-9)


SUSPICIOUS_PRICE_RATIO = 0.4   # price per kg/l below 40% of the median -> probably a misread pack size


def _too_cheap(item: ItemRequest, o: "Option", opts: list["Option"]) -> bool:
    """'6x185 გ' sold at the price of one pack would look 3x cheaper per kg than everyone else.
    Such offers are excluded instead of risking a wrong order (too good to be true)."""
    if not request_measure(item.qty, item.unit) or len(opts) < 3:
        return False
    def per_base(x: "Option") -> float:
        m = product_measure(x.product)
        return x.product.price_gel / m[0] if m and m[0] else math.inf
    vals = sorted(per_base(x) for x in opts if per_base(x) < math.inf)
    if len(vals) < 3:
        return False
    median = vals[len(vals) // 2]
    return per_base(o) < SUSPICIOUS_PRICE_RATIO * median


def _fmt_measure(amount: float, dim: str) -> str:
    if dim == "g":
        return f"{amount / 1000:g} კგ" if amount >= 1000 else f"{amount:g} გრ"
    return f"{amount / 1000:g} ლ" if amount >= 1000 else f"{amount:g} მლ"


def pack_note(p: Product | None, qty: float) -> str:
    """'10 შეკვრა × 100 გრ = 1 კგ': how many packs of which size make up the requested amount."""
    m = product_measure(p) if p and p.category.value in ("food", "hygiene", "household") else None  # '80გ' paper
    if not m or qty <= 1:
        return ""
    return f"{qty:g} შეკვრა × {_fmt_measure(m[0], m[1])} = {_fmt_measure(m[0] * qty, m[1])}"


def savings_ka(items: list[ItemRequest], baskets: list[Basket], by_id: dict[str, Product]) -> str:
    """How much the company saves with option #1: vs. the average price of every offer found for the
    same quantity, plus discounts. Numbers in code, never by the LLM."""
    if not baskets:
        return ""
    best = baskets[0]
    avg_total = 0.0
    for it in items:
        costs = [units_to_buy(it.qty, it.unit, p) * p.price_gel for p in it.offers]
        if costs:
            avg_total += sum(costs) / len(costs)
    chosen = sum(l.line_total for l in best.lines)
    out = []
    if avg_total > chosen + 0.005:
        out.append(f"💰 დანაზოგი: ვარიანტი #1 ნაპოვნი შეთავაზებების საშუალო ფასზე {avg_total - chosen:.2f} ₾-ით "
                   f"({100 * (avg_total - chosen) / avg_total:.0f}%) იაფია")
    if len(baskets) > 1 and baskets[-1].total_gel > best.total_gel:
        out.append(f"#{baskets[-1].rank}-ზე {baskets[-1].total_gel - best.total_gel:.2f} ₾-ით იაფია")
    disc = sum((float(by_id[l.product_id].characteristics["old_price_gel"]) - l.unit_price) * l.qty
               for l in best.lines if l.product_id in by_id and is_discounted(by_id[l.product_id]))
    if disc > 0.005:
        out.append(f"🔥 ფასდაკლებით: {disc:.2f} ₾")
    return " · ".join(out)


def is_discounted(p: Product) -> bool:
    return bool(p.characteristics.get("old_price_gel"))


def discount_label(p: Product) -> str:
    note = p.characteristics.get("variant_note")
    warn = f" ⚠️ ზუსტი სახეობა ვერ ვიპოვე: {note}" if note else ""
    if not is_discounted(p):
        return warn
    return warn + f" 🔥 ფასდაკლება -{p.characteristics.get('discount_pct', '?')}% (ძველი ფასი {p.characteristics['old_price_gel']} ₾)"


def _discounts(e) -> int:
    return sum(is_discounted(o.product) for o in e.combo)


def _eco(e) -> int:
    return sum(bool(eco_labels(o.product)) for o in e.combo)


def options_for(item: ItemRequest) -> list[Option]:
    usable = [p for p in item.offers if p.in_stock and not p.quarantined]
    opts = [Option(item.name, p, item.buy_qty_override.get(p.id) or units_to_buy(item.qty, item.unit, p))
            for p in usable]
    opts = [o for o in opts if o.product.id in item.buy_qty_override or overbuy_ratio(item, o) <= MAX_OVERBUY]
    opts = [o for o in opts if not _too_cheap(item, o, opts)]
    opts.sort(key=lambda o: (o.line_total, -is_discounted(o.product)))
    # keep the cheapest few, but make sure every shop's best offer can be combined
    best_per_shop = {}
    for o in opts:
        best_per_shop.setdefault(o.product.supplier_id, o)
    keep = opts[:MAX_OFFERS_PER_ITEM] + [o for o in best_per_shop.values() if o not in opts[:MAX_OFFERS_PER_ITEM]]
    return keep


@dataclass
class _Eval:
    combo: tuple[Option, ...]
    total: float
    subtotal_by_shop: dict[str, float]
    fees: dict[str, float]
    days: int


def _evaluate(combo: tuple[Option, ...], suppliers: dict[str, Supplier]) -> _Eval:
    sub: dict[str, float] = {}
    for o in combo:
        sub[o.product.supplier_id] = round(sub.get(o.product.supplier_id, 0) + o.line_total, 2)
    fees = {sid: suppliers[sid].delivery_fee_for(s) for sid, s in sub.items()}
    days = max(suppliers[sid].delivery_days for sid in sub)
    return _Eval(combo, round(sum(sub.values()) + sum(fees.values()), 2), sub, fees, days)


def basket_hash(lines: list[BasketLine], delivery: list[BasketDelivery], total: float) -> str:
    canon = json.dumps({"lines": [l.model_dump() for l in lines], "delivery": [d.model_dump() for d in delivery],
                        "total": total}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canon.encode()).hexdigest()


def _to_basket(ev: _Eval, rank: int, suppliers: dict[str, Supplier]) -> Basket:
    lines = [BasketLine(item=o.item, product_id=o.product.id, supplier_id=o.product.supplier_id,
                        qty=o.buy_qty, unit_price=o.product.price_gel, line_total=o.line_total,
                        url=o.product.url) for o in ev.combo]
    delivery = [BasketDelivery(supplier_id=sid, fee=ev.fees[sid], days=suppliers[sid].delivery_days)
                for sid in sorted(ev.subtotal_by_shop)]
    return Basket(id=f"B-{uuid4().hex[:10]}", rank=rank, lines=lines, delivery=delivery,
                  suppliers_count=len(ev.subtotal_by_shop), delivery_days=ev.days, total_gel=ev.total,
                  note_ka="", price_snapshot_hash=basket_hash(lines, delivery, ev.total),
                  eco={o.product.id: ", ".join(eco_labels(o.product)) for o in ev.combo if eco_labels(o.product)},
                  co2_kg=delivery_co2_kg(len(ev.subtotal_by_shop)))


def build_alternatives(items: list[ItemRequest], suppliers: dict[str, Supplier],
                       small_difference_pct: float = 5.0, n: int = 3,
                       prefer_sustainable: bool = False) -> tuple[list[Basket], list[str]]:
    """Return up to n cheapest distinct baskets (incl. delivery) and items with no offer."""
    per_item = [(it, options_for(it)) for it in items]
    missing = [it.name for it, opts in per_item if not opts]
    per_item = [(it, opts) for it, opts in per_item if opts]
    if not per_item:
        return [], missing

    # shrink option lists if the search space is too big
    lists = [opts for _, opts in per_item]
    while math.prod(len(l) for l in lists) > MAX_COMBINATIONS:
        longest = max(range(len(lists)), key=lambda i: len(lists[i]))
        lists[longest] = lists[longest][:-1]

    evals = [_evaluate(c, suppliers) for c in itertools.product(*lists)]
    # cheapest first; on (near) equal price fewer shops, then faster delivery win
    # (company option) on EQUAL price: more eco-labelled products first; price is never traded for it
    key = ((lambda e: (e.total, -_eco(e), len(e.subtotal_by_shop), -_discounts(e), e.days)) if prefer_sustainable
           else (lambda e: (e.total, -_discounts(e), len(e.subtotal_by_shop), e.days)))
    evals.sort(key=key)

    # Pick the cheapest basket, then the cheapest baskets with a DIFFERENT set of shops,
    # so the 3 alternatives are real choices (not the same basket +0.49 ₾).
    chosen: list[_Eval] = []
    seen_sigs, seen_shops = set(), set()
    for e in evals:
        sig = tuple(sorted((o.item, o.product.id, o.buy_qty) for o in e.combo))
        shops = frozenset(e.subtotal_by_shop)
        if sig in seen_sigs or shops in seen_shops:
            continue
        seen_sigs.add(sig)
        seen_shops.add(shops)
        chosen.append(e)
        if len(chosen) == n:
            break
    if len(chosen) < n:  # not enough different shop sets -> fill with next cheapest
        for e in evals:
            sig = tuple(sorted((o.item, o.product.id, o.buy_qty) for o in e.combo))
            if sig not in seen_sigs:
                seen_sigs.add(sig)
                chosen.append(e)
            if len(chosen) == n:
                break
        chosen.sort(key=key)

    baskets = [_to_basket(e, i + 1, suppliers) for i, e in enumerate(chosen)]
    _add_notes(baskets, evals, chosen[0], suppliers, small_difference_pct)
    return baskets, missing


def _add_notes(baskets: list[Basket], evals: list[_Eval], best: _Eval,
               suppliers: dict[str, Supplier], pct: float) -> None:
    limit = round(best.total * (1 + pct / 100), 2)
    best_shops = len(best.subtotal_by_shop)
    near = [e for e in evals if e.total <= limit and e is not best]
    single = next((e for e in near if len(e.subtotal_by_shop) == 1 and best_shops > 1), None)
    faster = next((e for e in near if e.days < best.days), None)
    greener = next((e for e in near if _eco(e) > _eco(best)), None)

    notes = [f"რეკომენდაცია: ყველაზე იაფი ვარიანტი, {best.total:.2f} ₾ მიტანის ჩათვლით, "
             f"{best_shops} მაღაზია, მიტანა {best.days} დღეში."]
    if single:
        shop = suppliers[next(iter(single.subtotal_by_shop))].name
        notes.append(f"შენიშვნა: სულ {single.total - best.total:.2f} ₾-ით ძვირად ({_pct(single, best)}%) "
                     f"ყველაფერი ერთი მაღაზიიდან ({shop}) შეიძლება.")
    if faster and faster is not single:
        notes.append(f"შენიშვნა: {faster.total - best.total:.2f} ₾-ით ძვირად ({_pct(faster, best)}%) "
                     f"მიტანა {faster.days} დღეში იქნება {best.days}-ის ნაცვლად.")
    if greener:
        labels = sorted({l for o in greener.combo for l in eco_labels(o.product)})
        notes.append("🌱 მდგრადი არჩევანი: " + (f"{greener.total - best.total:.2f} ₾-ით ძვირად ({_pct(greener, best)}%) "
                     if greener.total > best.total else "იგივე ფასად ") +
                     f"{_eco(greener)} პროდუქტი გარემოსთვის უკეთესია ({', '.join(labels)}).")
    baskets[0].note_ka = " ".join(notes)
    for b in baskets[1:]:
        diff = round(b.total_gel - best.total, 2)
        extra = []
        if b.suppliers_count < best_shops:
            extra.append(f"ნაკლები მაღაზია ({b.suppliers_count})")
        if b.delivery_days < best.days:
            extra.append(f"უფრო სწრაფი მიტანა ({b.delivery_days} დღე)")
        if len(b.eco) > len(baskets[0].eco):
            extra.append(f"🌱 მეტი ეკო-პროდუქტი ({len(b.eco)})")
        b.note_ka = (f"#1-ზე {diff:.2f} ₾-ით ძვირი ({100 * diff / best.total:.1f}%)"
                     + (": " + ", ".join(extra) if extra else "") + ".")


def _pct(e: _Eval, best: _Eval) -> str:
    return f"{100 * (e.total - best.total) / best.total:.1f}"


# ------------------------------------------------------------------ analysis text
def basket_rows(b: Basket, by_id: dict[str, Product], suppliers: dict[str, Supplier],
                pickup: bool = False) -> list[dict]:
    """One option as table rows (platform): shop, product, qty, prices, discount, delivery, link."""
    fee = {d.supplier_id: d for d in b.delivery}
    rows = []
    for l in b.lines:
        p = by_id.get(l.product_id)
        d = fee.get(l.supplier_id)
        rows.append({"მაღაზია": suppliers[l.supplier_id].name, "პროდუქტი": p.title_ka if p else l.item,
                     "რაოდ.": l.qty, "შეფუთვა": pack_note(p, l.qty), "ფასი ₾": l.unit_price, "ჯამი ₾": l.line_total,
                     "₾ / ერთეული": (unit_price_ka(p) if p else "").replace("≈ ", ""),
                     "ფასდაკლება": (f"🔥 -{p.characteristics.get('discount_pct', '?')}% (იყო {p.characteristics['old_price_gel']} ₾)"
                                    if p and is_discounted(p) else ""),
                     "მიტანა": ("🚶 თავად გატანა" if pickup else
                                ("უფასო" if d and d.fee == 0 else f"{d.fee:.2f} ₾") + f" · {d.days} დღე" if d else ""),
                     "🌱": b.eco.get(l.product_id, ""), "ბმული": unquote(l.url)})
    return rows


def unit_price_ka(p: Product) -> str:
    """Comparable unit price, e.g. '≈ 0.017 ₾/ფურცელი' or '≈ 48.00 ₾/კგ' ('' if unknown).
    Packs first (a '80გ' in a paper title is density, not weight); weight/volume only for food & consumables."""
    size = pack_size(p)
    sheets = re.search(r"(\d{2,4})\s*(?:ფურც|ფ\.|ფ\b|sheets?)", p.title_ka, re.I)
    if size <= 1 and sheets:                       # "500ფ." / "500 ფურცელი" in the title
        size = float(sheets.group(1))
    if size > 1:
        piece = ("ფურცელი" if sheets or "ფურცელ" in p.title_ka else
                 "რულონი" if "რულონ" in p.title_ka else "ცალი")
        return f"≈ {p.price_gel / size:.3g} ₾/{piece}, შეკვრაში {size:g}"
    m = product_measure(p) if p.category.value in ("food", "hygiene", "household") else None
    if m and m[0] > 0:
        return f"≈ {p.price_gel / m[0] * 1000:.2f} ₾/{'კგ' if m[1] == 'g' else 'ლ'}"
    return ""


def summary_ka(items: list[ItemRequest], coverage: dict[str, dict[str, str]], suppliers: dict[str, Supplier],
               missing: list[str]) -> str:
    """What was searched, where, and what happened in every shop (skipped shops are named)."""
    shops = {name for cov in coverage.values() for name in cov}
    out = [f"📊 ანალიზი: {len(items)} პოზიცია, შემოწმდა {len(shops) or '?'} სანდო მაღაზია"]
    for it in items:
        cov = coverage.get(it.name, {})
        found = sum(v.startswith("✅") for v in cov.values())
        opts = options_for(it)
        if opts:
            o = opts[0]
            out.append(f"• {it.name} ({it.qty:g} {it.unit}): შემოწმდა {len(cov) or '?'} მაღაზია, "
                       f"შეთავაზება {found or len({x.product.supplier_id for x in opts})}-ში; ყველაზე იაფი: "
                       f"{suppliers[o.product.supplier_id].name}, {o.buy_qty} × {o.product.price_gel:.2f} ₾ "
                       f"= {o.line_total:.2f} ₾" + discount_label(o.product))
        else:
            out.append(f"• {it.name}: სანდო მაღაზიებში ვერ მოიძებნა")
    if missing:
        out.append("❗ ვერ მოიძებნა: " + ", ".join(missing))
    return "\n".join(out)


def branch_map_url(sup: Supplier) -> str:
    """Google Maps search for the shop: on the employee's phone/computer Maps shows the nearest branch."""
    m = re.search(r"\(([^)]+)\)", sup.name)
    return "https://www.google.com/maps/search/?api=1&query=" + quote((m.group(1) if m else sup.name) + " Georgia")


def basket_ka(b: Basket, by_id: dict[str, Product], suppliers: dict[str, Supplier], full: bool = False,
              pickup: bool = False) -> str:
    """One alternative, compact: total, then per shop the delivery and each product line with its link.
    full=True (platform) also shows the comparable unit price. pickup=True: the employee collects it himself."""
    if pickup:
        out = [f"🛒 ვარიანტი #{b.rank}: სულ {b.total_gel:.2f} ₾ (🚶 თავად გატანით, მიტანის გარეშე)"
               f"{' ⭐ რეკომენდაცია' if b.rank == 1 else ''} ({b.suppliers_count} მაღაზია)"]
    else:
        out = [f"🛒 ვარიანტი #{b.rank}: სულ {b.total_gel:.2f} ₾ მიტანის ჩათვლით"
               f"{' ⭐ რეკომენდაცია' if b.rank == 1 else ''} ({b.suppliers_count} მაღაზია, მიტანა {b.delivery_days} დღე, ≈{b.co2_kg:g} კგ CO₂)"
               + (f" · 🌱 {len(b.eco)} ეკო" if b.eco else "")]
    for d in b.delivery:
        if pickup:
            out.append(f"🏪 {suppliers[d.supplier_id].name}: 🚶 თავად გატანა, 0 ₾ · 📍 უახლოესი ფილიალი: "
                       f"{branch_map_url(suppliers[d.supplier_id])}")
        else:
            out.append(f"🏪 {suppliers[d.supplier_id].name} · მიტანა: "
                       + ("უფასო" if d.fee == 0 else f"{d.fee:.2f} ₾") + f", {d.days} დღე")
        for l in (x for x in b.lines if x.supplier_id == d.supplier_id):
            p = by_id.get(l.product_id)
            up = unit_price_ka(p) if (p and full) else ""
            pn = pack_note(p, l.qty)
            out.append(f"   • {p.title_ka if p else l.item}: {l.qty:g} × {l.unit_price:.2f} = {l.line_total:.2f} ₾"
                       + (f" ({pn})" if pn else "")
                       + (f" ({up})" if up else "")
                       + (discount_label(p) if p else "")
                       + (f" 🌱 {b.eco[l.product_id]}" if l.product_id in b.eco else "")
                       + f"\n     🔗 {unquote(l.url)}")
    if b.note_ka:
        out.append("💬 " + b.note_ka)
    return "\n".join(out)


def skipped_note_ka(coverage: dict[str, dict[str, str]]) -> str:
    """Platform-only footnote: shops that could not be checked (site did not open / search error)."""
    skipped = {name: v.replace("⚠️", "").strip() for cov in coverage.values() for name, v in cov.items()
               if v.startswith("⚠️")}
    return ("📝 შენიშვნა: ვერ შემოწმდა " + ", ".join(f"{n} ({why})" for n, why in sorted(skipped.items()))
            if skipped else "")


def analysis_ka(items: list[ItemRequest], coverage: dict[str, dict[str, str]],
                baskets: list[Basket], suppliers: dict[str, Supplier], missing: list[str]) -> str:
    """Human-readable Georgian summary: where what was found, totals, 3 options."""
    by_id = {p.id: p for it in items for p in it.offers}
    note = skipped_note_ka(coverage)
    return "\n\n".join([summary_ka(items, coverage, suppliers, missing)]
                       + [basket_ka(b, by_id, suppliers, full=True) for b in baskets] + ([note] if note else []))
