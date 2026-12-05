"""Payment service — separate HTTP component (FastAPI, port 8004).

The control service (or any caller) sends: order + control-signed Cart Mandate + idempotency key.
This service verifies the mandate with the control service's PUBLIC key, then talks to the provider
(Flitt sandbox = TBC's subsidiary; MOCK TBC as offline fallback). Flitt's server-to-server callbacks
arrive at POST /callbacks/flitt and are accepted only with a valid Flitt signature.

Run: uv run uvicorn payments.api:app --port 8004
"""
from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel

from payments import flitt, service
from shared import audit
from shared.config import DB_PATH
from shared.schemas import CartMandate

app = FastAPI(title="Tamara Payment Service", version="1.0.0",
              description="Pays ONLY with a control-signed Cart Mandate (AP2-style). Flitt (TBC) sandbox.")

CALLBACKS = """CREATE TABLE IF NOT EXISTS payment_callbacks (
    ts TEXT, order_id TEXT, order_status TEXT, valid INTEGER, payload TEXT)"""


class PayIn(BaseModel):
    order_id: str
    supplier_id: str
    amount_gel: float
    basket_hash: str
    mandate: CartMandate
    idempotency_key: str
    desc: str = "Tamara"
    decline: bool = False


class RefundIn(BaseModel):
    order_id: str
    amount_gel: float
    reason: str = ""


@app.get("/health")
def health() -> dict:
    p = flitt.provider()
    return {"ok": True, "provider": p.name, "real_sandbox": getattr(p, "real_sandbox", False),
            "card_linked": bool(flitt.vault().get("rectoken")), "callback_url": flitt.callback_url()}


@app.post("/payments")
def pay(body: PayIn) -> dict:
    res = service.pay(body.order_id, body.supplier_id, body.amount_gel, body.basket_hash, body.mandate,
                      body.idempotency_key, body.desc, decline=body.decline)
    return {k: v for k, v in res.items() if k != "raw"}


@app.post("/refunds")
def refund(body: RefundIn) -> dict:
    r = service.refund(body.order_id, body.amount_gel, body.reason)
    return {k: v for k, v in r.items() if k != "raw"}


@app.get("/payments/{order_id}")
def get_payment(order_id: str) -> dict:
    conn = sqlite3.connect(DB_PATH)
    conn.execute(service.SCHEMA)
    conn.execute(CALLBACKS)
    row = conn.execute("SELECT status, provider, amount_gel, ts FROM payments WHERE order_id=? ORDER BY ts DESC",
                       (order_id,)).fetchone()
    cbs = conn.execute("SELECT ts, order_status, valid FROM payment_callbacks WHERE order_id=? ORDER BY ts",
                       (order_id,)).fetchall()
    conn.close()
    if not row:
        raise HTTPException(404, "payment not found")
    out = {"order_id": order_id, "status": row[0], "provider": row[1], "amount_gel": row[2], "ts": row[3],
           "callbacks": [{"ts": t, "order_status": s, "signature_valid": bool(v)} for t, s, v in cbs]}
    if row[1].startswith("Flitt"):
        try:
            st = flitt.status(order_id)
            out["provider_live_status"] = st.get("order_status")
        except Exception:
            out["provider_live_status"] = "unreachable"
    return out


@app.post("/callbacks/flitt")
async def flitt_callback(request: Request) -> dict:
    """Flitt server_callback_url. Accepted only with a valid signature (sha1 of secret|sorted values)."""
    try:
        data = await request.json()
    except Exception:
        data = dict(await request.form())
    data = data.get("response", data) if isinstance(data, dict) else {}
    _, secret = flitt.merchant()
    fields = {k: v for k, v in data.items() if k not in ("signature", "response_signature_string")}
    valid = bool(data.get("signature")) and flitt.sign(fields, secret) == data.get("signature")
    oid, st = str(data.get("order_id", "")), str(data.get("order_status", ""))
    conn = sqlite3.connect(DB_PATH)
    conn.execute(CALLBACKS)
    with conn:
        conn.execute("INSERT INTO payment_callbacks VALUES (?,?,?,?,?)",
                     (datetime.now(UTC).isoformat(), oid, st, int(valid),
                      json.dumps(flitt._safe(data), ensure_ascii=False)))
    conn.close()
    audit.log("flitt", "payment.callback" if valid else "payment.callback_rejected",
              {"order_id": oid, "order_status": st, "signature_valid": valid})
    if not valid:
        raise HTTPException(400, "invalid signature")
    return {"ok": True}
