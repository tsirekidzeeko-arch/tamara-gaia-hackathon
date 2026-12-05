"""rs.ge-style VAT invoice (ანგარიშ-ფაქტურა) + waybill (ზედნადები) — MOCK documents.

In production the seller issues them in the rs.ge e-system; here we generate the same fields as HTML
(one pair per shop order), addressed to the buyer company's ID code (ს/კ). VAT 18% (included in prices).
"""
from __future__ import annotations

import html
from datetime import datetime
from pathlib import Path

from shared.config import DATA_DIR

OUT = DATA_DIR / "invoices"
VAT = 0.18


def _rows(lines: list[dict]) -> tuple[str, float, float]:
    out, total = [], 0.0
    for n, l in enumerate(lines, 1):
        total += l["line_total"]
        out.append(f"<tr><td>{n}</td><td>{html.escape(l['title'])}</td><td>{l['qty']:g}</td>"
                   f"<td>{l['unit_price']:.2f}</td><td>{l['line_total']:.2f}</td></tr>")
    vat = total * VAT / (1 + VAT)
    return "\n".join(out), total, vat


def generate(order: dict, buyer: dict, seller: dict) -> dict:
    """order: {id, lines[{title, qty, unit_price, line_total}], delivery_fee, paid_at, payment_id}."""
    OUT.mkdir(parents=True, exist_ok=True)
    lines = list(order["lines"])
    if order.get("delivery_fee"):
        lines.append({"title": "მიტანის მომსახურება", "qty": 1, "unit_price": order["delivery_fee"],
                      "line_total": order["delivery_fee"]})
    rows, total, vat = _rows(lines)
    now = datetime.now().strftime("%d.%m.%Y %H:%M")
    inv_no = "ეა-" + order["id"][-8:].upper()
    wb_no = "ზდ-" + order["id"][-8:].upper()
    style = ("body{font-family:-apple-system,Arial;margin:32px;color:#222}h2{margin:0}"
             "table{border-collapse:collapse;width:100%;margin-top:12px}td,th{border:1px solid #ccc;padding:6px}"
             ".mock{background:#fff3cd;padding:8px;border-radius:6px;margin-bottom:12px}.grid{display:flex;gap:40px}")
    party = lambda p: (f"<b>{html.escape(p.get('legal_name') or p.get('name', ''))}</b><br>ს/კ: "
                       f"{html.escape(p.get('identification_code', '—'))}<br>{html.escape(p.get('legal_address', ''))}")
    doc = f"""<!doctype html><html lang="ka"><meta charset="utf-8"><title>{inv_no}</title><style>{style}</style>
<div class="mock">⚠️ სატესტო (MOCK) დოკუმენტი rs.ge-ს ფორმატით — ჰაკათონის დემო. ნამდვილ სისტემაში გამოიწერება rs.ge-ში.</div>
<h2>საგადასახადო ანგარიშ-ფაქტურა № {inv_no}</h2><p>თარიღი: {now} · შეკვეთა: {order['id']} · გადახდა: {html.escape(str(order.get('payment_id') or '—'))}</p>
<div class="grid"><div>გამყიდველი:<br>{party(seller)}</div><div>მყიდველი:<br>{party(buyer)}</div></div>
<table><tr><th>#</th><th>დასახელება</th><th>რაოდ.</th><th>ფასი ₾</th><th>ჯამი ₾</th></tr>{rows}</table>
<p>სულ (დღგ-ს ჩათვლით): <b>{total:.2f} ₾</b> · მ.შ. დღგ 18%: {vat:.2f} ₾</p>
<hr><h2>სასაქონლო ზედნადები № {wb_no}</h2>
<p>ტრანსპორტირების დაწყება: {now} · მიწოდების მისამართი: {html.escape(buyer.get('delivery_address', ''))}
 · მიმღები: {html.escape(buyer.get('contact_person', ''))}</p>
<table><tr><th>#</th><th>დასახელება</th><th>რაოდ.</th><th>ფასი ₾</th><th>ჯამი ₾</th></tr>{rows}</table>
<p>სტატუსი: მიწოდება მიმდინარეობს — დადასტურდება მყიდველის მიერ „📦 მივიღე“ ღილაკით.</p></html>"""
    path = OUT / f"{inv_no}.html"
    path.write_text(doc, encoding="utf-8")
    return {"invoice_no": inv_no, "waybill_no": wb_no, "path": str(path), "total": round(total, 2),
            "vat": round(vat, 2)}


def path_of(invoice_no: str) -> Path:
    return OUT / f"{invoice_no}.html"
