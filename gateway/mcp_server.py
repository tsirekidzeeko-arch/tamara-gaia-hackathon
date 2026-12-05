"""Agent-ready Georgian Merchant Gateway — MCP server (direction 03, UCP-like).

Wraps the company's TRUSTED Georgian shop catalogs as MCP tools, so any agent (Tamara or another
MCP client) can discover offers, check out and follow the order. Every product that leaves the
gateway has passed the firewall (quarantined items are reported separately and are never buyable).
Payment is never done here: checkout needs a Cart Mandate signed by the independent control service.

Run (stdio):  uv run python -m gateway.mcp_server
"""
from __future__ import annotations

import json

from mcp.server.mcpserver import MCPServer

from gateway import catalog, firewall
from gateway.live_search import list_candidates, search_candidates as _candidates, search_trusted
from shared.schemas import CATEGORY_KA, Category

server = MCPServer(
    name="tamara-merchant-gateway",
    title="Tamara — Agent-ready Georgian Merchant Gateway",
    version="1.0.0",
    instructions=("UCP-like merchant gateway over trusted Georgian shops. search_offers returns firewall-checked "
                  "offers only. Candidates from open search are NEVER buyable until a human adds them. "
                  "Checkout/payment requires a control-signed Cart Mandate (AP2-style)."),
)


def _product(p) -> dict:
    return json.loads(p.model_dump_json())


@server.tool(description="UCP-like merchant profile: trusted shops, categories, delivery terms, payment rails.")
def merchant_profile() -> dict:
    sups = catalog.get_suppliers(trusted_only=True)
    return {"protocol": "UCP-like catalog + AP2-style mandates", "currency": "GEL",
            "payment_rails": ["Flitt sandbox (TBC Checkout format)", "MOCK TBC (offline fallback)"],
            "documents": ["rs.ge VAT invoice (mock)", "rs.ge waybill (mock)"],
            "categories": {c.value: CATEGORY_KA[c] for c in Category},
            "shops": [{"id": s.id, "name": s.name, "website": s.website,
                       "categories": [c.value for c in s.categories], "delivery_fee_gel": s.delivery_fee_gel,
                       "free_delivery_from_gel": s.free_delivery_from_gel, "delivery_days": s.delivery_days,
                       "source": s.source.value} for s in sups]}


@server.tool(description="Search live offers on the company's TRUSTED shops only. Returns firewall-checked "
                         "products (title, price, link, photo, characteristics), firewall-blocked items and "
                         "per-shop coverage. category: office|food|hygiene|household|furniture|electronics.")
def search_offers(query: str, category: str, qty: float = 1, unit: str = "ცალი", fresh: bool = False,
                  deep: bool = False) -> dict:
    res = search_trusted(query, Category(category), qty, unit, use_cache=not fresh, deep=deep)
    return {"products": [_product(p) for p in res.products], "blocked": [_product(p) for p in res.blocked],
            "coverage": res.coverage, "stale": res.stale, "note_ka": res.note_ka, "pages_read": res.pages_read,
            "errors": res.errors[:10]}


@server.tool(description="Open-web search for NON-trusted shops that are notably cheaper. Results are "
                         "candidates only — never buyable until a company user adds them to the trusted list.")
def search_candidates(query: str, category: str, best_trusted_price: float | None = None) -> list[dict]:
    return _candidates(query, Category(category), best_trusted_price)


@server.tool(description="List pending open-search candidates.")
def pending_candidates() -> list[dict]:
    return list_candidates()


@server.tool(description="Human decision: add an open-search candidate shop to the trusted list (audit-logged).")
def add_trusted_supplier(candidate_id: str, approved_by: str) -> dict:
    s = catalog.add_trusted_from_candidate(candidate_id, approved_by=approved_by)
    return {"ok": True, "supplier_id": s.id, "name": s.name, "website": s.website}


@server.tool(description="Re-check current prices/stock of a purchase's lines on the shop pages before payment.")
def revalidate_basket(purchase_id: str) -> dict:
    from control import purchase as control
    p = control.load(purchase_id)
    if p is None:
        return {"ok": False, "error": "purchase not found"}
    problems = control.revalidate(p)
    return {"ok": not problems, "problems": problems}


@server.tool(description="Checkout an APPROVED purchase: one order per shop, each paid in the sandbox with the "
                         "control-signed Cart Mandate, then VAT invoice + waybill (rs.ge mock) per shop.")
def checkout(purchase_id: str) -> dict:
    from control import purchase as control
    p = control.load(purchase_id)
    if p is None:
        return {"ok": False, "error": "purchase not found"}
    if p.status != "APPROVED":
        return {"ok": False, "error": f"purchase status is {p.status}; approvals must be complete first"}
    replies = control.execute(p)
    p = control.load(purchase_id)
    return {"ok": p.status == "PAID", "status": p.status, "messages": [r.text for r in replies]}


@server.tool(description="Order status: per-shop orders, payment status, invoice/waybill numbers, Solana proof.")
def get_order(purchase_id: str) -> dict:
    from control import purchase as control
    p = control.load(purchase_id)
    if p is None:
        return {"ok": False, "error": "purchase not found"}
    return {"id": p.id, "status": p.status, "total_gel": p.total, "solana_signature": p.solana_signature,
            "orders": [{"id": o.id, "shop": o.supplier_name, "status": o.status, "amount_gel": o.amount,
                        "payment": {k: v for k, v in (o.payment or {}).items() if k != "raw"},
                        "invoice_no": o.invoice_no, "waybill_no": o.waybill_no,
                        "links": [l.url for l in o.lines]} for o in p.orders]}


@server.tool(description="Request a sandbox refund (reverse) for one shop order of a purchase.")
def request_refund(purchase_id: str, order_id: str, requested_by: str) -> dict:
    from control import purchase as control
    replies = control.refund(purchase_id, order_id, requested_by)
    return {"messages": [r.text for r in replies]}


@server.tool(description="Firewall statistics: how many offers were quarantined and why.")
def firewall_stats() -> dict:
    s = firewall.stats()
    return {"blocked": s["blocked"], "events": s["events"][:20]}


if __name__ == "__main__":
    server.run("stdio")
