"""How the control service reaches the payment service.

PAYMENTS_URL set (./run.sh does this) -> HTTP calls to the separate payment service (port 8004).
Not set (tests, single-process demo) -> the same functions in-process.
"""
from __future__ import annotations

from pathlib import Path

import httpx

from payments import service
from shared import config
from shared.config import DB_PATH
from shared.schemas import CartMandate


def _url() -> str | None:
    return config.get("PAYMENTS_URL")


def pay(order_id: str, supplier_id: str, amount_gel: float, basket_hash: str, mandate: CartMandate,
        idempotency_key: str, desc: str, decline: bool = False, db_path: Path = DB_PATH) -> dict:
    if not _url() or db_path != DB_PATH:
        return service.pay(order_id, supplier_id, amount_gel, basket_hash, mandate, idempotency_key, desc,
                           decline=decline, db_path=db_path)
    body = {"order_id": order_id, "supplier_id": supplier_id, "amount_gel": amount_gel, "basket_hash": basket_hash,
            "mandate": mandate.model_dump(mode="json"), "idempotency_key": idempotency_key, "desc": desc,
            "decline": decline}
    try:
        r = httpx.post(_url().rstrip("/") + "/payments", json=body, timeout=90)
        r.raise_for_status()
        return r.json()
    except httpx.HTTPError as e:
        return {"status": "FAILED", "provider": "payment service", "provider_status": "unreachable",
                "message": f"გადახდის სერვისი მიუწვდომელია ({type(e).__name__})"}


def refund(order_id: str, amount_gel: float, reason: str, db_path: Path = DB_PATH) -> dict:
    if not _url() or db_path != DB_PATH:
        return service.refund(order_id, amount_gel, reason, db_path=db_path)
    try:
        r = httpx.post(_url().rstrip("/") + "/refunds", json={"order_id": order_id, "amount_gel": amount_gel,
                                                              "reason": reason}, timeout=60)
        r.raise_for_status()
        return r.json()
    except httpx.HTTPError as e:
        return {"ok": False, "message": f"გადახდის სერვისი მიუწვდომელია ({type(e).__name__})"}
