"""Purchase reports for analytics: one row per purchased line, a clear status, monthly pivots, Excel.

Status (one simple word per row, for filters and pivots):
  ✅ შესყიდულია · ⏳ მიმდინარე · ❌ გაუქმებულია · 💳 გადახდა ვერ შედგა · ↩️ დაბრუნებულია · ⛔ დაბლოკილია
Demo history: an OPTIONAL, clearly labelled set of past purchases ("🧪 სადემო") kept in its own file
(data/demo_history.json). It never touches the real purchases table, the audit log or Solana.
"""
from __future__ import annotations

import io
import json
import random
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pandas as pd

from shared.config import DATA_DIR
from shared.schemas import CATEGORY_KA, Category
from shared.sustainability import CO2_PER_DELIVERY_KG

DEMO_FILE = DATA_DIR / "demo_history.json"

BOUGHT, PENDING, CANCELLED, PAY_FAILED, REFUNDED, BLOCKED = (
    "✅ შესყიდულია", "⏳ მიმდინარე", "❌ გაუქმებულია", "💳 გადახდა ვერ შედგა", "↩️ დაბრუნებულია", "⛔ დაბლოკილია")
STATUS_ORDER = [BOUGHT, PENDING, CANCELLED, PAY_FAILED, REFUNDED, BLOCKED]
STATUS_COLORS = ["#2e7d4f", "#e8a820", "#9e9e9e", "#c0392b", "#6b2a6e", "#5d4037"]
CATEGORY_COLORS = ["#3a1450", "#e8a820", "#2a9d8f", "#c2577a", "#5c7cb5", "#8a9a5b"]

DETAIL_KA = {
    "CREATED": "შექმნილი", "AWAITING_APPROVAL": "ელოდება დასტურს", "APPROVED": "დადასტურებული",
    "REJECTED": "დამმტკიცებელმა უარყო", "BLOCKED": "კონტროლმა დაბლოკა", "PAYING": "იხდება",
    "PAYMENT_PENDING": "გადახდა მუშავდება", "PAID": "გადახდილი", "DECLINED": "ბანკმა უარყო",
    "FAILED": "შეცდომა", "PARTIALLY_PAID": "ნაწილობრივ გადახდილი", "PRICE_CHANGED": "ფასი შეიცვალა — შეჩერდა",
    "AWAITING_DELIVERY": "მიწოდება მიმდინარეობს", "DELIVERED": "მიღებულია",
    "REFUND_REQUESTED": "დაბრუნება მოთხოვნილია", "REFUNDED": "თანხა დაბრუნდა",
}


def status_group(purchase_status: str, order_status: str) -> str:
    """One clear status for a shop order inside a purchase."""
    if order_status in ("REFUNDED", "REFUND_REQUESTED"):
        return REFUNDED
    if order_status in ("PAID", "AWAITING_DELIVERY", "DELIVERED"):
        return BOUGHT
    if order_status in ("DECLINED", "FAILED"):
        return PAY_FAILED
    if purchase_status == "REJECTED":
        return CANCELLED
    if purchase_status in ("BLOCKED", "PRICE_CHANGED"):
        return BLOCKED
    if purchase_status in ("DECLINED", "FAILED"):
        return PAY_FAILED
    return PENDING


def purchase_rows(purchases) -> list[dict]:
    """Real purchases (control.purchase.Purchase) -> report rows."""
    rows = []
    for p in purchases:
        ts = p.created_at.astimezone()
        for o in p.orders:
            for n, l in enumerate(o.lines):
                rows.append({
                    "თარიღი": ts.strftime("%Y-%m-%d %H:%M"), "თვე": ts.strftime("%Y-%m"),
                    "შესყიდვა": p.id, "შეკვეთა": o.id,
                    "სტატუსი": status_group(p.status, o.status),
                    "დეტალური სტატუსი": DETAIL_KA.get(o.status if o.status != "CREATED" else p.status, p.status),
                    "კატეგორია": CATEGORY_KA.get(l.category, str(l.category)),
                    "პროდუქტი": l.title, "მოთხოვნა": l.item, "მაღაზია": o.supplier_name,
                    "რაოდენობა": l.qty, "ერთეულის ფასი ₾": l.unit_price, "ჯამი ₾": l.line_total,
                    "მიტანა ₾": o.delivery_fee if n == 0 else 0.0,
                    "🌱 ეკო-ნიშანი": l.eco or "",
                    "მიტანის CO₂ ≈ კგ": CO2_PER_DELIVERY_KG if n == 0 else 0.0,
                    "მომთხოვნი": p.requester, "ანგარიშ-ფაქტურა": o.invoice_no or "",
                    "გადახდა": (o.payment or {}).get("provider", ""), "ბმული": l.url, "წყარო": "ნამდვილი",
                })
    return rows


# ------------------------------------------------------------------ demo history (labelled, optional)
_DEMO_ITEMS = [  # (category, product, unit price range) — generic names, shop homepages as links
    (Category.office, "A4 საბეჭდი ქაღალდი 80გ, 500 ფურცელი", (8.5, 11.9)),
    (Category.office, "ბურთულიანი კალამი ლურჯი, 10 ცალი", (4.0, 7.5)),
    (Category.office, "საქაღალდე A4, ფაილი 100 ცალი", (6.0, 9.0)),
    (Category.food, "ყავა დაფქული 250 გ", (18.0, 34.0)),
    (Category.food, "ჩაი შავი 100 პაკეტი", (7.0, 14.0)),
    (Category.food, "მინერალური წყალი 0.5 ლ, 12 ცალი", (9.0, 13.0)),
    (Category.hygiene, "ტუალეტის ქაღალდი 3-შრიანი, 8 რულონი", (8.0, 15.0)),
    (Category.hygiene, "ხელის საპონი თხევადი 500 მლ", (3.5, 7.0)),
    (Category.household, "სანაგვე პარკი 60 ლ, 20 ცალი", (3.0, 6.0)),
    (Category.household, "ჭურჭლის სარეცხი საშუალება 1 ლ", (4.5, 8.0)),
    (Category.furniture, "საოფისე სავარძელი", (250.0, 520.0)),
    (Category.electronics, "მონიტორი 24\"", (320.0, 480.0)),
]
_DEMO_SHOPS = {Category.office: ["ორგსერვისი (Orgservice)", "ბიბლუსი (Biblus)", "Office1"],
               Category.food: ["Goodwill (გუდვილი)", "Carrefour (კარფური)", "ნიკორა", "ევროპროდუქტი"],
               Category.hygiene: ["ორი ნაბიჯი", "სუფთა სახლი (Clean House)", "Carrefour (კარფური)"],
               Category.household: ["ორი ნაბიჯი", "Super (სუპერი)"],
               Category.furniture: ["Comforter (კომფორტერი)", "JYSK (იუსკი)"],
               Category.electronics: ["Zoommer (ზუმერი)", "Alta (ალტა)"]}
_DEMO_STATUS = [(BOUGHT, "მიღებულია", 0.80), (CANCELLED, "დამმტკიცებელმა უარყო", 0.07),
                (PAY_FAILED, "ბანკმა უარყო", 0.04), (REFUNDED, "თანხა დაბრუნდა", 0.05),
                (BLOCKED, "კონტროლმა დაბლოკა", 0.04)]


def generate_demo(months: int = 6, today: date | None = None, seed: int = 42) -> list[dict]:
    """Deterministic, clearly labelled demo rows for the last `months` months (current month excluded)."""
    rnd = random.Random(seed)
    today = today or date.today()
    first = today.replace(day=1)
    rows, n = [], 0
    for m in range(months, 0, -1):
        y, mo = divmod(first.year * 12 + first.month - 1 - m, 12)
        start = date(y, mo + 1, 1)
        for _ in range(rnd.randint(6, 10)):                         # purchases per month
            n += 1
            day = start + timedelta(days=rnd.randint(0, 26))
            hour = rnd.randint(9, 18)
            k = rnd.choice([1, 1, 2, 2, 3])
            picks = rnd.sample([x for x in _DEMO_ITEMS if x[0] not in (Category.furniture, Category.electronics)]
                               if rnd.random() > 0.12 else _DEMO_ITEMS, k)
            status, detail = rnd.choices([(s, d) for s, d, _ in _DEMO_STATUS],
                                         weights=[w for *_, w in _DEMO_STATUS])[0]
            for j, (cat, title, (lo, hi)) in enumerate(picks):
                qty = 1 if cat in (Category.furniture, Category.electronics) else rnd.choice([2, 3, 5, 10])
                price = round(rnd.uniform(lo, hi), 2)
                shop = rnd.choice(_DEMO_SHOPS[cat])
                rows.append({
                    "თარიღი": f"{day:%Y-%m-%d} {hour:02d}:00", "თვე": f"{day:%Y-%m}",
                    "შესყიდვა": f"DEMO-{n:03d}", "შეკვეთა": f"DEMO-{n:03d}-{j + 1}",
                    "სტატუსი": status, "დეტალური სტატუსი": detail,
                    "კატეგორია": CATEGORY_KA[cat], "პროდუქტი": title, "მოთხოვნა": title.split(" ")[0],
                    "მაღაზია": shop, "რაოდენობა": qty, "ერთეულის ფასი ₾": price,
                    "ჯამი ₾": round(qty * price, 2), "მიტანა ₾": rnd.choice([0.0, 0.0, 5.0]),
                    "🌱 ეკო-ნიშანი": "გადამუშავებული" if "ქაღალდ" in title and rnd.random() < 0.3 else "",
                    "მიტანის CO₂ ≈ კგ": CO2_PER_DELIVERY_KG, "მომთხოვნი": rnd.choice(["ნინო", "გიორგი", "ეკო"]),
                    "ანგარიშ-ფაქტურა": "", "გადახდა": "🧪 სადემო", "ბმული": "", "წყარო": "🧪 სადემო",
                })
    return rows


def demo_rows() -> list[dict]:
    if not DEMO_FILE.exists():
        DEMO_FILE.write_text(json.dumps(generate_demo(), ensure_ascii=False), encoding="utf-8")
    return json.loads(DEMO_FILE.read_text(encoding="utf-8"))


def report(purchases, start: date, end: date, include_demo: bool) -> pd.DataFrame:
    rows = purchase_rows(purchases) + (demo_rows() if include_demo else [])
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    d = pd.to_datetime(df["თარიღი"]).dt.date
    df = df[(d >= start) & (d <= end)].sort_values("თარიღი", ascending=False).reset_index(drop=True)
    return df


# ------------------------------------------------------------------ analytics
def spent(df: pd.DataFrame) -> pd.DataFrame:
    """Only what was actually bought (status ✅) counts as spend."""
    return df[df["სტატუსი"] == BOUGHT] if not df.empty else df


def monthly_by_category(df: pd.DataFrame) -> pd.DataFrame:
    b = spent(df)
    if b.empty:
        return pd.DataFrame()
    b = b.assign(სულ=b["ჯამი ₾"] + b["მიტანა ₾"])
    pv = b.pivot_table(index="თვე", columns="კატეგორია", values="სულ", aggfunc="sum", fill_value=0).round(2)
    return pv.sort_index()


def kpis(df: pd.DataFrame) -> dict:
    b = spent(df)
    total = float((b["ჯამი ₾"] + b["მიტანა ₾"]).sum()) if not b.empty else 0.0
    n = int(b["შესყიდვა"].nunique()) if not b.empty else 0
    return {"spent": round(total, 2), "purchases": n, "avg": round(total / n, 2) if n else 0.0,
            "shops": int(b["მაღაზია"].nunique()) if not b.empty else 0,
            "all_requests": int(df["შესყიდვა"].nunique()) if not df.empty else 0,
            "eco_share": round(100 * (b["🌱 ეკო-ნიშანი"] != "").mean(), 1) if not b.empty else 0.0}


# ------------------------------------------------------------------ Excel
def to_excel(df: pd.DataFrame) -> bytes:
    """3 sheets: all lines (with statuses), monthly analytics (month x category), shops."""
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    buf = io.BytesIO()
    monthly = monthly_by_category(df)
    if not monthly.empty:
        monthly["სულ ₾"] = monthly.sum(axis=1)
        cnt = spent(df).groupby("თვე")["შესყიდვა"].nunique()
        monthly["შესყიდვები"] = cnt.reindex(monthly.index).fillna(0).astype(int)
        monthly = monthly.rename(columns={c: f"{c} ₾" for c in monthly.columns
                                          if c not in ("სულ ₾", "შესყიდვები")}).reset_index()
    status = (df.pivot_table(index="თვე", columns="სტატუსი", values="შესყიდვა", aggfunc="nunique", fill_value=0)
              .reset_index() if not df.empty else pd.DataFrame())
    b = spent(df)
    shops = (b.assign(სულ=b["ჯამი ₾"] + b["მიტანა ₾"]).groupby("მაღაზია")
             .agg(**{"შესყიდვები": ("შესყიდვა", "nunique"), "დახარჯული ₾": ("სულ", "sum")})
             .sort_values("დახარჯული ₾", ascending=False).reset_index() if not b.empty else pd.DataFrame())
    if not shops.empty:
        shops["წილი %"] = (100 * shops["დახარჯული ₾"] / shops["დახარჯული ₾"].sum()).round(1)
    head_fill, head_font = PatternFill("solid", fgColor="3A1450"), Font(color="FFFFFF", bold=True)
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        sheets = [("შესყიდვები", df), ("თვეების ანალიტიკა", monthly), ("სტატუსები თვეებით", status),
                  ("მაღაზიები", shops)]
        for name, frame in sheets:
            (frame if not frame.empty else pd.DataFrame({"ინფორმაცია": ["ამ პერიოდში მონაცემი არ არის"]})) \
                .to_excel(xw, index=False, sheet_name=name)
            ws = xw.sheets[name]
            for c in ws[1]:
                c.fill, c.font = head_fill, head_font
                c.alignment = Alignment(vertical="center", wrap_text=True)
            ws.row_dimensions[1].height = 30
            for i, col in enumerate(ws.columns, 1):
                head = str(col[0].value or "")
                ws.column_dimensions[get_column_letter(i)].width = min(
                    55, max(11, max(len(str(c.value or "")) for c in col) + 2))
                if "₾" in head:
                    for c in col[1:]:
                        c.number_format = '#,##0.00 "₾"'
            ws.freeze_panes = "A2"
            ws.auto_filter.ref = ws.dimensions
    return buf.getvalue()


def generated_at() -> str:
    return datetime.now(UTC).astimezone().strftime("%Y-%m-%d %H:%M")
