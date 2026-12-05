"""Flitt payment provider (TBC's subsidiary) — REAL SANDBOX with Flitt's public test merchant.

Docs: https://docs.flitt.com (test merchant 1549901 / secret "test" are published there).
- One-time onboarding: the company admin saves a test card on Flitt's hosted checkout
  (`required_rectoken=Y`). The returned `rectoken` is kept ONLY by the payment service (vault file).
- Then each shop order is charged host-to-host via /api/recurring (no redirect, no human click).
- Status: /api/status/order_id ; refund: /api/reverse/order_id.
`MockTBCProvider` (offline fallback, clearly marked MOCK) mirrors the same statuses.
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

import httpx

from shared import config
from shared.config import DATA_DIR

BASE = "https://pay.flitt.com"
VAULT = DATA_DIR / "payment_vault.json"      # gitignored: card token lives only here
INVALID_TOKEN = "abc"                        # demo: an invalid/revoked card token -> Flitt answers failure 1007 at once


def merchant() -> tuple[int, str]:
    return int(config.get("FLITT_MERCHANT_ID", "1549901")), config.get("FLITT_SECRET_KEY", "test") or "test"


def sign(params: dict, secret: str) -> str:
    vals = [str(params[k]) for k in sorted(params) if k != "signature" and params[k] not in ("", None)]
    return hashlib.sha1("|".join([secret] + vals).encode()).hexdigest()


def _post(path: str, req: dict, timeout: float = 30) -> dict:
    mid, secret = merchant()
    req = {**req, "merchant_id": mid}
    req["signature"] = sign(req, secret)
    r = httpx.post(BASE + path, json={"request": req}, timeout=timeout)
    r.raise_for_status()
    return r.json().get("response", {})


# ------------------------------------------------------------------ vault (card token)
def vault() -> dict:
    return json.loads(VAULT.read_text()) if VAULT.exists() else {}


def save_vault(d: dict, path: Path = VAULT) -> None:
    path.write_text(json.dumps(d, indent=2))
    path.chmod(0o600)


def start_card_onboarding(company_id: str = "demo") -> str:
    """Return a Flitt checkout URL where the admin saves the company's test card once (1 ₾ verification)."""
    oid = f"tamara-card-{company_id}-{int(time.time())}"
    res = _post("/api/checkout/url", {"order_id": oid, "order_desc": "Tamara: კომპანიის ბარათის შენახვა",
                                      "amount": 100, "currency": "GEL", "required_rectoken": "Y", "lang": "ka"})
    if res.get("response_status") != "success":
        raise RuntimeError(res.get("error_message") or "Flitt error")
    v = vault()
    v["pending_onboarding"] = oid
    save_vault(v)
    return res["checkout_url"]


def finish_card_onboarding() -> dict:
    """Poll the onboarding order; keep the rectoken (never shown) and the masked card."""
    v = vault()
    oid = v.get("pending_onboarding")
    if not oid:
        return {"ok": bool(v.get("rectoken")), "masked_card": v.get("masked_card")}
    st = status(oid)
    if st.get("order_status") == "approved" and st.get("rectoken"):
        v.update(rectoken=st["rectoken"], masked_card=st.get("masked_card"), card_order=oid)
        v.pop("pending_onboarding", None)
        save_vault(v)
        return {"ok": True, "masked_card": v["masked_card"]}
    return {"ok": False, "order_status": st.get("order_status"), "error": st.get("error_message")}


# ------------------------------------------------------------------ operations
PUBLIC_URL_FILE = DATA_DIR / "payments_public_url.txt"   # written by run.sh when a public tunnel is up


def callback_url() -> str | None:
    base = config.get("PAYMENTS_PUBLIC_URL") or (PUBLIC_URL_FILE.read_text().strip() if PUBLIC_URL_FILE.exists() else "")
    return base.rstrip("/") + "/callbacks/flitt" if base else None


def charge(order_id: str, amount_gel: float, desc: str, rectoken: str) -> dict:
    """Host-to-host payment with the saved card token. Returns Flitt's response."""
    req = {"order_id": order_id, "order_desc": desc[:1024], "amount": int(round(amount_gel * 100)),
           "currency": "GEL", "rectoken": rectoken}
    if callback_url():                                  # Flitt will also POST the final status to us
        req["server_callback_url"] = callback_url()
    return _post("/api/recurring", req)


def status(order_id: str) -> dict:
    return _post("/api/status/order_id", {"order_id": order_id})


def reverse(order_id: str, amount_gel: float) -> dict:
    return _post("/api/reverse/order_id", {"order_id": order_id, "amount": int(round(amount_gel * 100)),
                                           "currency": "GEL"})


class FlittProvider:
    name = "Flitt sandbox (TBC)"
    real_sandbox = True

    def pay(self, order_id: str, amount_gel: float, desc: str, decline: bool = False) -> dict:
        token = INVALID_TOKEN if decline else vault().get("rectoken")
        if not token:
            raise RuntimeError("კომპანიის სატესტო ბარათი ჯერ არ არის შენახული (Flitt onboarding)")
        try:
            r = charge(order_id, amount_gel, desc, token)
        except httpx.HTTPError as e:
            return {"status": "FAILED", "provider_status": "network_error", "message": str(e)[:200]}
        st = r.get("order_status")
        if r.get("response_status") == "success" and st == "approved":
            return {"status": "PAID", "provider_status": st, "payment_id": r.get("payment_id"),
                    "masked_card": r.get("masked_card"), "raw": _safe(r)}
        if st in ("processing", "created"):
            return {"status": "PAYMENT_PENDING", "provider_status": st, "raw": _safe(r)}
        return {"status": "DECLINED", "provider_status": st or r.get("response_status"),
                "message": r.get("error_message") or r.get("response_description") or "უარყოფილია", "raw": _safe(r)}

    def refund(self, order_id: str, amount_gel: float) -> dict:
        r = reverse(order_id, amount_gel)
        ok = r.get("response_status") == "success" and r.get("reverse_status") in ("approved", None)
        return {"ok": ok, "message": r.get("error_message") or r.get("reverse_status"), "raw": _safe(r)}


class MockTBCProvider:
    """MOCK (offline fallback / deterministic tests). Mirrors TBC/Flitt statuses; moves no money."""
    name = "MOCK TBC Checkout"
    real_sandbox = False

    def pay(self, order_id: str, amount_gel: float, desc: str, decline: bool = False) -> dict:
        if decline:
            return {"status": "DECLINED", "provider_status": "declined", "message": "ბარათი უარყოფილია (mock)"}
        return {"status": "PAID", "provider_status": "approved", "payment_id": "mock-" + order_id}

    def refund(self, order_id: str, amount_gel: float) -> dict:
        return {"ok": True, "message": "reversed (mock)"}


def _safe(r: dict) -> dict:
    """Keep only non-sensitive fields of a provider response for logs/audit."""
    keep = ("order_id", "order_status", "response_status", "payment_id", "amount", "currency", "masked_card",
            "response_code", "response_description", "error_code", "error_message", "reverse_status", "tran_type")
    return {k: r.get(k) for k in keep if r.get(k) is not None}


def provider():
    if vault().get("rectoken") and config.get("PAYMENT_PROVIDER", "flitt") != "mock":
        return FlittProvider()
    return MockTBCProvider()
