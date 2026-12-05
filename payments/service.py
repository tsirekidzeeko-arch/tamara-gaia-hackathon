"""Payment service: executes a payment ONLY with a valid control-signed Cart Mandate.

Checks before touching the provider: Ed25519 signature (control's PUBLIC key), expiry, basket hash,
supplier and amount. Idempotent: the same idempotency key never charges twice. Max one retry on a
network failure; a decline is final (no endless retries).
"""
from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from control.mandates import public_key_b64, verify_cart_mandate
from payments.flitt import provider as default_provider
from shared import audit
from shared.config import DB_PATH
from shared.schemas import CartMandate

SCHEMA = """CREATE TABLE IF NOT EXISTS payments (
    idempotency_key TEXT PRIMARY KEY, order_id TEXT, supplier_id TEXT, amount_gel REAL,
    status TEXT, provider TEXT, result TEXT, ts TEXT)"""


def _db(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.execute(SCHEMA)
    return conn


def pay(order_id: str, supplier_id: str, amount_gel: float, basket_hash: str, mandate: CartMandate,
        idempotency_key: str, desc: str, decline: bool = False, provider=None,
        public_key: str | None = None, db_path: Path = DB_PATH) -> dict:
    conn = _db(db_path)
    row = conn.execute("SELECT result FROM payments WHERE idempotency_key=?", (idempotency_key,)).fetchone()
    if row:                                            # idempotency: same request -> same answer, no new charge
        conn.close()
        return {**json.loads(row[0]), "idempotent_replay": True}

    ok, why = verify_cart_mandate(mandate, public_key or public_key_b64())
    problems = [] if ok else [why]
    if mandate.basket_hash != basket_hash:
        problems.append("კალათის ჰეში არ ემთხვევა მანდატს")
    if supplier_id not in mandate.supplier_ids:
        problems.append("მაღაზია მანდატში არ არის")
    if amount_gel - mandate.total_gel > 0.005:
        problems.append("თანხა აღემატება მანდატს")
    if problems:
        result = {"status": "REJECTED", "message": "; ".join(problems), "provider": "-"}
        audit.log("payments", "payment.rejected", {"order_id": order_id, "reasons": problems}, db_path=db_path)
        conn.close()
        return result

    prov = provider or default_provider()
    result = prov.pay(order_id, amount_gel, desc, decline=decline)
    if result["status"] == "FAILED":                   # network/provider error: exactly one retry
        result = prov.pay(order_id + "-r1", amount_gel, desc, decline=decline)
        result["retried"] = True
    result["provider"] = prov.name
    result["real_sandbox"] = getattr(prov, "real_sandbox", False)
    with conn:
        conn.execute("INSERT INTO payments VALUES (?,?,?,?,?,?,?,?)",
                     (idempotency_key, order_id, supplier_id, amount_gel, result["status"], prov.name,
                      json.dumps({k: v for k, v in result.items()}, ensure_ascii=False, default=str),
                      datetime.now(UTC).isoformat()))
    conn.close()
    audit.log("payments", f"payment.{result['status'].lower()}",
              {"order_id": order_id, "supplier_id": supplier_id, "amount_gel": amount_gel, "provider": prov.name,
               "mandate_id": mandate.id, "provider_status": result.get("provider_status")}, db_path=db_path)
    return result


def refund(order_id: str, amount_gel: float, reason: str, provider=None, db_path: Path = DB_PATH) -> dict:
    prov = provider or default_provider()
    r = prov.refund(order_id, amount_gel)
    audit.log("payments", "refund." + ("ok" if r.get("ok") else "failed"),
              {"order_id": order_id, "amount_gel": amount_gel, "reason": reason, "provider": prov.name},
              db_path=db_path)
    return r
