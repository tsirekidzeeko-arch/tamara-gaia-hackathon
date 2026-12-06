"""Dispute package (Direction 05): all evidence of one shop order in one document for HUMAN review.

Contains: the claim (reason + buyer photos), order and lines (photos, exact product links, prices),
payment (provider, status, payment id), the signed Cart Mandate (id, hash, Ed25519) + Solana proof,
approval chain decisions, VAT invoice / waybill numbers, Tamara's own conversation steps and every
audit-log event for this purchase (hash chain verified). Tamara prepares it; a human decides.
"""
from __future__ import annotations

import base64
import hashlib
import html
import json
from datetime import UTC, datetime
from pathlib import Path

from agent import session as store
from control import purchase as control
from shared import audit
from shared.config import DATA_DIR, DB_PATH

OUT = DATA_DIR / "disputes"


def build(pid: str, order_id: str, reason: str, by: str, photos: list[tuple[str, bytes]] | None = None,
          db_path: Path = DB_PATH) -> dict:
    p = control.load(pid, db_path)
    o = next((x for x in p.orders if x.id == order_id), None) if p else None
    if o is None:
        raise KeyError(order_id)
    e = html.escape
    events = [ev for ev in reversed(audit.events(db_path, limit=5000))
              if pid in ev["payload_json"] or order_id in ev["payload_json"]]
    chain = audit.verify(db_path)
    s = store.load(p.session_id, db_path)
    steps = s.steps[-60:] if s else []
    lines = "".join(
        f"<tr><td>{f'<img src={chr(34)}{e(l.image_url)}{chr(34)}>' if l.image_url else ''}</td><td>{e(l.title)}</td>"
        f"<td>{l.qty:g}</td><td>{l.unit_price:.2f}</td><td>{l.line_total:.2f}</td>"
        f"<td><a href=\"{e(l.url)}\">{e(l.url[:60])}</a></td></tr>" for l in o.lines)
    pics = "".join(f'<figure><img src="data:image/{Path(n).suffix.lstrip(".") or "jpeg"};base64,'
                   f'{base64.b64encode(b).decode()}"><figcaption>{e(n)}</figcaption></figure>'
                   for n, b in (photos or []))
    pay = {k: v for k, v in (o.payment or {}).items() if k != "raw"}
    sol = (f'<a href="https://explorer.solana.com/tx/{p.solana_signature}?cluster=devnet">{p.solana_signature[:24]}…</a>'
           if p.solana_signature else "—")
    appr = "".join(f"<li>{e(st.approver_name)}: {e(st.status)} — {e(st.decided_by or '')} "
                   f"{st.decided_at:%d.%m %H:%M} ({e(st.channel or '')})</li>" if st.decided_at else
                   f"<li>{e(st.approver_name)}: {e(st.status)}</li>" for st in p.steps) or "<li>დამატებითი დასტური არ სჭირდებოდა (მანდატის ფარგლებში, ავტომატური)</li>"
    evrows = "".join(f"<tr><td>{ev['seq']}</td><td>{e(ev['ts'][:19])}</td><td>{e(ev['actor'])}</td>"
                     f"<td>{e(ev['action'])}</td><td><code>{e(ev['payload_json'][:220])}</code></td>"
                     f"<td><code>{ev['hash'][:12]}…</code></td></tr>" for ev in events)
    now = datetime.now(UTC)
    did = "DSP-" + hashlib.sha1(f"{pid}|{order_id}|{now.isoformat()}".encode()).hexdigest()[:8].upper()
    doc = f"""<!doctype html><html lang="ka"><meta charset="utf-8"><title>{did}</title><style>
body{{font-family:-apple-system,'Noto Sans Georgian',Arial;margin:32px;color:#222;max-width:1100px}}
h1{{color:#3a1450}}h2{{color:#3a1450;border-bottom:2px solid #e8a820;padding-bottom:4px;margin-top:28px}}
table{{border-collapse:collapse;width:100%}}td,th{{border:1px solid #ddd;padding:6px;font-size:13px;vertical-align:top}}
img{{max-width:90px;max-height:90px}}figure img{{max-width:260px;max-height:260px}}figure{{display:inline-block;margin:6px}}
.box{{background:#fff7e6;border:1px solid #f0d48a;border-radius:10px;padding:12px}}code{{font-size:11px}}</style>
<h1>⚖️ დავის პაკეტი {did}</h1>
<div class="box"><b>სტატუსი: ადამიანის განსახილველად.</b> თამარამ შეაგროვა მტკიცებულებები; გადაწყვეტილებას იღებს ადამიანი
(მყიდველის პასუხისმგებელი პირი / მაღაზია / ბანკის დავის პროცესი). შექმნა: {e(by)}, {now:%d.%m.%Y %H:%M} UTC.</div>
<h2>1. პრეტენზია</h2><p>{e(reason) or '—'}</p>{pics or '<p>ფოტოები არ დართულა.</p>'}
<h2>2. შეკვეთა</h2><p>შესყიდვა <b>{p.id}</b> · მაღაზია <b>{e(o.supplier_name)}</b> · შეკვეთა <b>{o.id}</b> ·
სტატუსი <b>{e(o.status)}</b> · მომთხოვნი {e(p.requester)} · თანხა <b>{o.amount:.2f} ₾</b>
(ქვეჯამი {o.subtotal:.2f} + მიტანა {o.delivery_fee:.2f}) · მიტანის ვადა ~{o.delivery_days} დღე</p>
<table><tr><th>ფოტო</th><th>ნივთი</th><th>რაოდ.</th><th>ფასი ₾</th><th>ჯამი ₾</th><th>პროდუქტის გვერდი</th></tr>{lines}</table>
<h2>3. გადახდა და დოკუმენტები</h2><p>პროვაიდერი: {e(str(pay.get('provider')))} · სტატუსი: {e(str(pay.get('provider_status')))} ·
payment id: {e(str(pay.get('payment_id', '—')))} · ბარათი: {e(str(pay.get('masked_card', '—')))}<br>
ანგარიშ-ფაქტურა: {e(o.invoice_no or '—')} · ზედნადები: {e(o.waybill_no or '—')} (rs.ge ფორმატი, MOCK)</p>
<h2>4. უფლებამოსილება (მანდატი)</h2><p>Cart Mandate: {e(p.mandate.id if p.mandate else '—')} · Ed25519 ·
ჰეში <code>{e(p.mandate_hash or '—')}</code><br>Solana Devnet: {sol}</p><ul>{appr}</ul>
<h2>5. თამარას ნაბიჯები (აგენტის ქმედებების ხარისხის შესამოწმებლად)</h2><ol>{''.join(f'<li>{e(x)}</li>' for x in steps) or '<li>—</li>'}</ol>
<h2>6. აუდიტის ჟურნალი ამ შესყიდვისთვის</h2>
<p>ჯაჭვის შემოწმება: <b>{'✅ ხელუხლებელია' if chain.get('ok') else '❌ დაზიანებულია ჩანაწერზე ' + str(chain.get('broken_at'))}</b>
({chain.get('count', '?')} ჩანაწერი)</p>
<table><tr><th>№</th><th>დრო</th><th>ვინ</th><th>მოქმედება</th><th>დეტალები</th><th>ჰეში</th></tr>{evrows}</table></html>"""
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"{did}.html"
    path.write_text(doc, encoding="utf-8")
    digest = hashlib.sha256(doc.encode()).hexdigest()
    audit.log(by, "dispute.package_created", {"purchase_id": pid, "order_id": order_id, "dispute_id": did,
                                              "sha256": digest, "photos": len(photos or [])}, db_path=db_path)
    return {"id": did, "path": str(path), "sha256": digest, "events": len(events)}


def send(pid: str, order_id: str, dispute_id: str, by: str, db_path: Path = DB_PATH) -> str:
    """Send the dispute package to the shop (MOCK: in production e-mail / the shop's merchant endpoint,
    and to the bank for a chargeback if the shop does not answer). Audit-logged."""
    p = control.load(pid, db_path)
    o = next((x for x in p.orders if x.id == order_id), None) if p else None
    if o is None:
        raise KeyError(order_id)
    audit.log(by, "dispute.sent", {"dispute_id": dispute_id, "purchase_id": pid, "order_id": order_id,
                                    "name": o.supplier_name, "channel": "mock"}, db_path=db_path)
    return (f"📨 პრეტენზია {dispute_id} გაეგზავნა მაღაზიას „{o.supplier_name}“ (sandbox იმიტაცია; "
            f"ნამდვილ სისტემაში: ელფოსტა / მაღაზიის API, პასუხის გარეშე ბანკში). ჩანაწერი ჟურნალშია.")
