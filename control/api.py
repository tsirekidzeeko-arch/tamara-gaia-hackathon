"""Control service — separate HTTP component (FastAPI, port 8002). Works independently of the agent.

Exposes the trust anchor (public key for Cart Mandates), the company mandate, purchases, approvals
and the tamper-evident audit log. Run: uv run uvicorn control.api:app --port 8002
"""
from __future__ import annotations

import json

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from control import purchase as control
from control.mandates import public_key_b64
from gateway.catalog import load_company
from shared import audit

app = FastAPI(title="Tamara Control Service", version="1.0.0",
              description="Mandates, limits, category approval chains, Ed25519 Cart Mandates, audit log.")


class Decision(BaseModel):
    step: int
    approve: bool
    by: str
    channel: str = "dashboard"


@app.get("/health")
def health() -> dict:
    return {"ok": True, "audit": audit.verify()}


@app.get("/public-key")
def public_key() -> dict:
    return {"alg": "Ed25519", "public_key_b64": public_key_b64()}


@app.get("/company/{company_id}/mandate")
def mandate(company_id: str = "demo") -> dict:
    c = load_company(company_id)
    return {"company": c.name, "categories": [x.value for x in c.categories_enabled],
            "approval_chains": {k.value if hasattr(k, "value") else k: [s.model_dump() for s in v]
                                for k, v in c.approval_chains.items()},
            "limits": c.limits.model_dump() if c.limits else None,
            "auto_buy_limit_gel": {k.value if hasattr(k, "value") else k: v for k, v in c.auto_buy_limit_gel.items()},
            "always_blocked": ["gift cards", "vouchers", "crypto", "money transfers", "gambling"]}


@app.get("/purchases")
def purchases() -> list[dict]:
    return [{"id": p.id, "status": p.status, "total_gel": p.total, "requester": p.requester, "auto": p.auto,
             "created_at": p.created_at.isoformat(), "solana_signature": p.solana_signature}
            for p in control.all_purchases()]


@app.get("/purchases/{pid}")
def purchase(pid: str) -> dict:
    p = control.load(pid)
    if not p:
        raise HTTPException(404, "not found")
    return json.loads(p.model_dump_json())


@app.post("/purchases/{pid}/decide")
def decide(pid: str, d: Decision) -> dict:
    replies = control.decide(pid, d.step, d.approve, d.by, d.channel)
    p = control.load(pid)
    return {"status": p.status if p else None, "messages": [r.text for r in replies]}


@app.get("/audit")
def audit_log(limit: int = 200) -> list[dict]:
    return audit.events(limit=limit)


@app.get("/audit/verify")
def audit_verify() -> dict:
    return audit.verify()
