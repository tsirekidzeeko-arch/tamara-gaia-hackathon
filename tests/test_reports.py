"""Reports: clear statuses, only bought lines count as spend, monthly pivot, Excel with 4 sheets."""
import io
from datetime import date

import openpyxl

from control import reports as R


def test_status_groups():
    assert R.status_group("PAID", "DELIVERED") == R.BOUGHT
    assert R.status_group("REJECTED", "CREATED") == R.CANCELLED
    assert R.status_group("DECLINED", "DECLINED") == R.PAY_FAILED
    assert R.status_group("REFUNDED", "REFUNDED") == R.REFUNDED
    assert R.status_group("BLOCKED", "CREATED") == R.BLOCKED
    assert R.status_group("AWAITING_APPROVAL", "CREATED") == R.PENDING


def test_demo_is_labelled_deterministic_and_past_months_only():
    rows = R.generate_demo(months=6, today=date(2026, 12, 6))
    assert rows == R.generate_demo(months=6, today=date(2026, 12, 6))
    assert all(r["წყარო"] == "🧪 სადემო" and r["შესყიდვა"].startswith("DEMO-") for r in rows)
    months = {r["თვე"] for r in rows}
    assert "2026-12" not in months and len(months) == 6


def test_monthly_pivot_counts_only_bought_and_excel_sheets(monkeypatch):
    import pandas as pd
    rows = R.generate_demo(months=3, today=date(2026, 12, 6))
    df = pd.DataFrame(rows)
    pv = R.monthly_by_category(df)
    bought = df[df["სტატუსი"] == R.BOUGHT]
    assert abs(pv.values.sum() - (bought["ჯამი ₾"] + bought["მიტანა ₾"]).sum()) < 0.05
    k = R.kpis(df)
    assert k["purchases"] == bought["შესყიდვა"].nunique() and k["spent"] > 0
    wb = openpyxl.load_workbook(io.BytesIO(R.to_excel(df)))
    assert wb.sheetnames == ["შესყიდვები", "თვეების ანალიტიკა", "სტატუსები თვეებით", "მაღაზიები"]
    ws = wb["შესყიდვები"]
    heads = [c.value for c in ws[1]]
    assert "სტატუსი" in heads and "თვე" in heads and ws.auto_filter.ref and ws.freeze_panes == "A2"
    assert "სულ ₾" in [c.value for c in wb["თვეების ანალიტიკა"][1]]


def test_option_table_rows_have_link_delivery_and_unit_price():
    from gateway.optimizer import basket_rows
    from tests.test_optimizer import prod, sup
    from tests.test_telegram import _three_options
    baskets, _ = _three_options()
    p = prod("a", "A", 8.6, "ქაღალდი A4 Navigator 80გ 500 ფურცელი", unit="შეკვრა", pack=500)
    rows = basket_rows(baskets[0], {"a": p}, {"A": sup("A", fee=5, days=1)})
    assert rows[0]["ბმული"] == "https://a.ge/a" and rows[0]["მიტანა"] == "5.00 ₾ · 1 დღე"
    assert rows[0]["₾ / ერთეული"].endswith("შეკვრაში 500") and rows[0]["ჯამი ₾"] == 86.0
