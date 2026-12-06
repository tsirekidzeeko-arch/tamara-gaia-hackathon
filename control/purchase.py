"""Control service: from a chosen alternative to a paid, documented, delivered purchase.

Independent of the agent: the LLM cannot skip any of these checks.
1. Policy: fraud categories, quarantined items, optional limits (per purchase / per day / count per day).
2. Authority: category approval chain (sequential steps); inside the auto-buy limit and with 0 steps
   Tamara buys by herself; over the auto-buy limit a manager must approve.
3. Re-validation of every price on the real product page right before payment; any change breaks
   the chain -> no payment, re-search and re-approve.
4. Ed25519-signed Cart Mandate (AP2-style) -> anchored on Solana Devnet -> payment service
   (Flitt sandbox) per shop order -> rs.ge-style VAT invoice + waybill per shop.
5. Delivery confirmation per shop; timeout -> "wait or refund?" -> refund.
Every step goes to the hash-chained audit log.
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import unquote

from pydantic import BaseModel, Field

from agent.session import Button, Reply
from control.mandates import issue_cart_mandate, mandate_hash
from gateway.catalog import get_suppliers, load_company
from payments import invoice as invoices
from payments import client as payments
from shared.sustainability import eco_labels
from shared import audit, config
from shared.config import DATA_DIR, DB_PATH
from shared.schemas import BLOCKED_KEYWORDS, CATEGORY_KA, Basket, CartMandate, Category, Product

DEMO_MODES = DATA_DIR / "demo_modes.json"


class Step(BaseModel):
    step: int
    role: str
    approver_name: str
    telegram_chat_id: str | None = None
    reason: str = ""
    status: str = "pending"          # pending | approved | rejected
    decided_by: str | None = None
    decided_at: datetime | None = None
    channel: str | None = None


class Line(BaseModel):
    item: str
    title: str
    product_id: str
    category: Category
    qty: float
    unit_price: float
    line_total: float
    url: str
    image_url: str = ""
    eco: str = ""          # eco labels found on the product (sustainability report)


class ShopOrder(BaseModel):
    id: str
    supplier_id: str
    supplier_name: str
    lines: list[Line]
    subtotal: float
    delivery_fee: float
    delivery_days: int
    amount: float
    status: str = "CREATED"
    payment: dict = Field(default_factory=dict)
    invoice_no: str | None = None
    waybill_no: str | None = None
    paid_at: datetime | None = None
    delivered_at: datetime | None = None
    asked_wait_or_refund: bool = False


class Purchase(BaseModel):
    id: str = Field(default_factory=lambda: "P-" + uuid.uuid4().hex[:8].upper())
    session_id: str
    chat: str = ""
    company_id: str = "demo"
    requester: str
    basket: Basket
    steps: list[Step] = Field(default_factory=list)
    status: str = "CREATED"
    auto: bool = False
    orders: list[ShopOrder] = Field(default_factory=list)
    mandate: CartMandate | None = None
    mandate_hash: str | None = None
    solana_signature: str | None = None
    note: str = ""
    alternatives_ka: str = ""          # the other options Tamara found (for the approver's context)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @property
    def total(self) -> float:
        return self.basket.total_gel

    def current_step(self) -> Step | None:
        return next((s for s in self.steps if s.status == "pending"), None)


# ------------------------------------------------------------------ storage
def _db(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE IF NOT EXISTS purchases (id TEXT PRIMARY KEY, created_at TEXT, status TEXT, data TEXT)")
    return conn


def save(p: Purchase, db_path: Path = DB_PATH) -> None:
    conn = _db(db_path)
    with conn:
        conn.execute("INSERT OR REPLACE INTO purchases VALUES (?,?,?,?)",
                     (p.id, p.created_at.isoformat(), p.status, p.model_dump_json()))
    conn.close()


def load(pid: str, db_path: Path = DB_PATH) -> Purchase | None:
    conn = _db(db_path)
    row = conn.execute("SELECT data FROM purchases WHERE id=?", (pid,)).fetchone()
    conn.close()
    return Purchase.model_validate_json(row[0]) if row else None


def all_purchases(db_path: Path = DB_PATH) -> list[Purchase]:
    conn = _db(db_path)
    rows = conn.execute("SELECT data FROM purchases ORDER BY created_at DESC").fetchall()
    conn.close()
    return [Purchase.model_validate_json(r[0]) for r in rows]


# ------------------------------------------------------------------ demo switches (failure scenarios)
def demo_modes() -> dict:
    return json.loads(DEMO_MODES.read_text()) if DEMO_MODES.exists() else {}


def set_demo_mode(name: str, on: bool) -> None:
    d = demo_modes()
    d[name] = on
    DEMO_MODES.write_text(json.dumps(d))


def _take_demo(name: str) -> bool:
    d = demo_modes()
    if d.get(name):
        d[name] = False
        DEMO_MODES.write_text(json.dumps(d))
        return True
    return False


# ------------------------------------------------------------------ 1-2. policy + authority
STATUS_KA = {"AWAITING_APPROVAL": "ელოდება დასტურს", "APPROVED": "დადასტურებულია", "REJECTED": "უარყოფილია",
             "PAID": "გადახდილია", "DECLINED": "გადახდა უარყოფილია", "BLOCKED": "დაბლოკილია",
             "PRICE_CHANGED": "ფასი შეიცვალა", "REFUNDED": "თანხა დაბრუნდა"}


def _approver_chat() -> str | None:
    return config.get("TELEGRAM_APPROVER_CHAT_ID") or None   # None = same chat (demo: all roles in one chat)


def _spent_today(company_id: str, db_path: Path) -> tuple[float, int]:
    today = datetime.now(UTC).date()
    paid = [p for p in all_purchases(db_path) if p.company_id == company_id and p.created_at.date() == today
            and p.status in ("PAID", "PARTIALLY_PAID", "DELIVERED")]
    return sum(p.total for p in paid), len(paid)


def build_purchase(session_id: str, chat: str, company_id: str, requester: str, basket: Basket,
                   products: dict[str, Product], db_path: Path = DB_PATH) -> tuple[Purchase, list[str]]:
    """Return the purchase with its approval steps, and blocking problems (Georgian)."""
    company = load_company(company_id)
    sups = {s.id: s for s in get_suppliers(db_path, trusted_only=False)}
    problems: list[str] = []
    lines_by_shop: dict[str, list[Line]] = {}
    for l in basket.lines:
        p = products.get(l.product_id)
        if p is None:
            problems.append(f"{l.item}: პროდუქტი ვეღარ მოიძებნა")
            continue
        if p.quarantined:
            problems.append(f"{l.item}: პროდუქტი კარანტინშია (უსაფრთხოების ფილტრი)")
        if any(k in p.title_ka.lower() for k in BLOCKED_KEYWORDS):
            problems.append(f"{l.item}: აკრძალული კატეგორია (თაღლითობის რისკი)")
        if not sups.get(l.supplier_id) or not sups[l.supplier_id].trusted:
            problems.append(f"{l.item}: მაღაზია სანდო სიაში არ არის")
        lines_by_shop.setdefault(l.supplier_id, []).append(Line(
            item=l.item, title=p.title_ka, product_id=p.id, category=p.category, qty=l.qty,
            unit_price=l.unit_price, line_total=l.line_total, url=l.url,
            image_url=p.characteristics.get("image_url") or "", eco=", ".join(eco_labels(p))))
    lim = company.limits
    if lim.max_per_purchase_gel and basket.total_gel > lim.max_per_purchase_gel:
        problems.append(f"თანხა {basket.total_gel:.2f} ₾ აღემატება ერთი შესყიდვის ლიმიტს ({lim.max_per_purchase_gel:.0f} ₾)")
    spent, count = _spent_today(company_id, db_path)
    if lim.max_per_day_gel and spent + basket.total_gel > lim.max_per_day_gel:
        problems.append(f"დღიური ლიმიტი ({lim.max_per_day_gel:.0f} ₾) გადაჭარბდება — დღეს უკვე {spent:.2f} ₾")
    if lim.max_purchases_per_day and count >= lim.max_purchases_per_day:
        problems.append(f"დღეში შესყიდვების რაოდენობის ლიმიტი ({lim.max_purchases_per_day}) ამოწურულია")

    # approval chain: the company's own sequence. Category chains in their configured order (union, no
    # duplicates), then — if an amount limit is exceeded — the "over limit" approvers, in their order.
    cats = sorted({ln.category for ls in lines_by_shop.values() for ln in ls}, key=lambda c: c.value)
    steps: dict[str, Step] = {}

    def add(role: str, fallback_name: str, reason: str, chat: str | None = None) -> None:
        a = company.approver(role)
        if role in steps:
            if reason not in steps[role].reason:
                steps[role].reason += f"; {reason}"
            return
        steps[role] = Step(step=len(steps) + 1, role=role, approver_name=a.name if a else fallback_name,
                           telegram_chat_id=(a.telegram_chat_id if a else None) or chat or None, reason=reason)

    for c in cats:
        for st in company.chain_for(c):
            add(st.role, st.approver_name, f"კატეგორია „{CATEGORY_KA[c]}“", st.telegram_chat_id)
    auto_limits = [company.auto_buy_limit_gel.get(c) for c in cats]
    auto_limit = min((x for x in auto_limits if x is not None), default=None)
    over = None
    if company.auto_buy_max_gel is not None and basket.total_gel > company.auto_buy_max_gel:
        over = (f"თანხა {basket.total_gel:.2f} ₾ აღემატება ზღვარს — {company.auto_buy_max_gel:.0f} ₾-ზე მეტს "
                f"დასტურის გარეშე არ ვყიდულობ")
    elif not steps and auto_limit is not None and basket.total_gel > auto_limit and None not in auto_limits:
        over = f"თანხა {basket.total_gel:.2f} ₾ აღემატება ავტომატური შესყიდვის ლიმიტს ({auto_limit:.0f} ₾)"
    elif not steps and (auto_limit is None or None in auto_limits):
        over = "ამ კატეგორიაზე ავტომატური შესყიდვის ლიმიტი არ არის დაწესებული"
    if over:
        for role in (company.over_limit_chain or ["manager"]):
            add(role, "მენეჯერი" if role == "manager" else role, over)
    orders = []
    for d in basket.delivery:
        ls = lines_by_shop.get(d.supplier_id, [])
        sub = round(sum(l.line_total for l in ls), 2)
        orders.append(ShopOrder(id=f"TAM-{uuid.uuid4().hex[:10]}", supplier_id=d.supplier_id,
                                supplier_name=sups[d.supplier_id].name if d.supplier_id in sups else d.supplier_id,
                                lines=ls, subtotal=sub, delivery_fee=d.fee, delivery_days=d.days,
                                amount=round(sub + d.fee, 2)))
    p = Purchase(session_id=session_id, chat=chat, company_id=company_id, requester=requester, basket=basket,
                 steps=list(steps.values()), orders=orders, auto=not steps)
    return p, problems


def _basket_text(p: Purchase) -> str:
    out = [f"🧾 შესყიდვა {p.id} — სულ {p.total:.2f} ₾ (მიტანის ჩათვლით), {len(p.orders)} მაღაზია"]
    for o in p.orders:
        out.append(f"🏪 {o.supplier_name}: {o.amount:.2f} ₾ (მიტანა {o.delivery_fee:.2f} ₾)")
        for l in o.lines:
            out.append(f"   • {l.title} — {l.qty:g} × {l.unit_price:.2f} = {l.line_total:.2f} ₾\n     🔗 {unquote(l.url)}")
    return "\n".join(out)


def _alternatives_text(chosen: Basket, alternatives: list[Basket], products: dict[str, Product]) -> str:
    out = []
    for b in alternatives:
        if b.id == chosen.id:
            continue
        diff = b.total_gel - chosen.total_gel
        out.append(f"#{b.rank} — {b.total_gel:.2f} ₾ ({'+' if diff >= 0 else ''}{diff:.2f} ₾), "
                   f"{b.suppliers_count} მაღაზია, მიტანა {b.delivery_days} დღე")
        for l in b.lines:
            title = products[l.product_id].title_ka if l.product_id in products else l.item
            out.append(f"   • {title[:70]} — {l.unit_price:.2f} ₾\n     🔗 {unquote(l.url)}")
    return "\n".join(out)


def _approval_request(p: Purchase, st: Step) -> Reply:
    idx = p.steps.index(st)
    chain = " → ".join(f"{'✅' if s.status == 'approved' else '⏳'} {s.approver_name}" for s in p.steps)
    text = (f"🔐 დასამტკიცებელია ({st.approver_name}) · ნაბიჯი {idx + 1}/{len(p.steps)}\n"
            f"მიზეზი: {st.reason}\nმომთხოვნი: {p.requester}\n\n{_basket_text(p)}\n\n"
            f"ჯაჭვი: {chain}\n{p.basket.note_ka}"
            + (f"\n\n📋 თამარას სხვა ვარიანტები:\n{p.alternatives_ka}" if p.alternatives_ka else ""))
    return Reply(text, kind="approval", to=st.telegram_chat_id or _approver_chat(), buttons=[[
        Button(f"✅ ვამტკიცებ ({st.approver_name})"[:40], f"appr:{p.id}:{idx}:y"),
        Button("❌ უარი", f"appr:{p.id}:{idx}:n")]])


def start(session_id: str, chat: str, company_id: str, requester: str, basket: Basket,
          products: dict[str, Product], notify=lambda r: None, db_path: Path = DB_PATH,
          alternatives: list[Basket] | None = None) -> tuple[Purchase, list[Reply]]:
    p, problems = build_purchase(session_id, chat, company_id, requester, basket, products, db_path)
    p.alternatives_ka = _alternatives_text(basket, alternatives or [], products)
    audit.log(requester, "basket.chosen", {"purchase_id": p.id, "basket_id": basket.id, "total": p.total,
                                           "hash": basket.price_snapshot_hash}, db_path=db_path)
    if problems:
        p.status, p.note = "BLOCKED", "; ".join(problems)
        save(p, db_path)
        audit.log("control", "purchase.blocked", {"purchase_id": p.id, "problems": problems}, db_path=db_path)
        return p, [Reply("⛔ შესყიდვა შეჩერდა — კონტროლის სერვისმა არ დაუშვა:\n• " + "\n• ".join(problems))]
    if p.steps:
        p.status = "AWAITING_APPROVAL"
        save(p, db_path)
        audit.log("control", "approval.requested", {"purchase_id": p.id, "steps": [s.role for s in p.steps]},
                  db_path=db_path)
        chain = " → ".join(s.approver_name for s in p.steps)
        return p, [Reply(f"📨 ვარიანტი დასამტკიცებლად გადაიგზავნა: {chain}.\n"
                         f"დამტკიცებისთანავე შესყიდვას და გადახდას თვითონ დავასრულებ და მოგწერთ 🙏"),
                   _approval_request(p, p.steps[0])]
    p.status = "APPROVED"
    save(p, db_path)
    audit.log("control", "purchase.auto_approved", {"purchase_id": p.id, "total": p.total}, db_path=db_path)
    notify(Reply(f"✅ თანხა ავტომატური შესყიდვის ლიმიტშია და დამატებითი დასტური არ სჭირდება — "
                 f"ვყიდულობ თვითონ: ვამოწმებ ფასებს, ვიღებ ხელმოწერილ მანდატს და ვიხდი…", kind="progress"))
    return p, execute(p, notify, db_path)


def decide(pid: str, idx: int, approve: bool, by: str, channel: str, notify=lambda r: None,
           db_path: Path = DB_PATH) -> list[Reply]:
    p = load(pid, db_path)
    def already() -> list[Reply]:                       # decided elsewhere (Telegram <-> platform): say who and where
        done = p.steps[idx] if p and 0 <= idx < len(p.steps) else None
        if done and done.status in ("approved", "rejected"):
            where = {"telegram": "Telegram-იდან", "dashboard": "პლატფორმიდან"}.get(done.channel or "", "")
            verb = "დაადასტურა" if done.status == "approved" else "უარყო"
            return [Reply(f"ℹ️ ეს ნაბიჯი უკვე გადაწყვეტილია: {done.approver_name} {verb}"
                          f"{' (' + (done.decided_by or '') + ', ' + where + ')' if where else ''}. "
                          f"შესყიდვა {p.id}: {STATUS_KA.get(p.status, p.status)}.")]
        if p is None or p.status != "AWAITING_APPROVAL":
            return [Reply("ეს დასტური აღარ არის აქტუალური.")]
        return [Reply("ეს ნაბიჯი ჯერ ვერ დადასტურდება: უკვე მოლოდინშია წინა ნაბიჯის დასტური.")]
    if p is None or p.status != "AWAITING_APPROVAL":
        return already()
    st = p.current_step()
    if st is None or p.steps.index(st) != idx:          # first valid answer per step wins; steps are sequential
        return already()
    st.status, st.decided_by, st.decided_at, st.channel = ("approved" if approve else "rejected"), by, \
        datetime.now(UTC), channel
    audit.log(by, "approval." + st.status, {"purchase_id": p.id, "role": st.role, "channel": channel}, db_path=db_path)
    if not approve:
        p.status = "REJECTED"
        save(p, db_path)
        return [Reply(f"❌ უარყოფილია ({st.approver_name}): შესყიდვა {p.id}. არაფერი გადახდილა. "
                      f"შეგიძლიათ აირჩიოთ სხვა ვარიანტი ან შეცვალოთ მოთხოვნა (/new).", to=p.chat or None)]
    nxt = p.current_step()
    save(p, db_path)
    if nxt:
        return [Reply(f"✅ დაამტკიცა: {st.approver_name}. შემდეგი: {nxt.approver_name}."), _approval_request(p, nxt)]
    p.status = "APPROVED"
    save(p, db_path)
    notify(Reply(f"✅ ყველა დასტური მიღებულია ({', '.join(s.approver_name for s in p.steps)}). "
                 f"ვასრულებ შესყიდვას: ვამოწმებ ფასებს, ვიღებ მანდატს და ვიხდი…", kind="progress", to=p.chat or None))
    return execute(p, notify, db_path)


# ------------------------------------------------------------------ 3-4. revalidate, mandate, pay, invoice
def revalidate(p: Purchase) -> list[str]:
    """Re-open every product page in a real browser; the price must still be there."""
    if _take_demo("price_change_next"):
        l = p.orders[0].lines[0]
        return [f"{l.title}: ფასი შეიცვალა ({l.unit_price:.2f} → {l.unit_price * 1.12:.2f} ₾) [დემო სცენარი]"]
    from gateway.browser_check import check_prices_in_browser
    lines = [l for o in p.orders for l in o.lines]
    live = [l for l in lines if l.url.startswith("http") and not l.product_id.startswith("TEST")]
    ok = check_prices_in_browser([(l.url, l.unit_price) for l in live])
    return [f"{l.title}: ფასი {l.unit_price:.2f} ₾ გვერდზე ვეღარ დადასტურდა" for l, good in zip(live, ok) if not good]


def execute(p: Purchase, notify=lambda r: None, db_path: Path = DB_PATH) -> list[Reply]:
    to = p.chat or None
    changed = revalidate(p)
    if changed:
        p.status, p.note = "PRICE_CHANGED", "; ".join(changed)
        save(p, db_path)
        audit.log("control", "revalidation.failed", {"purchase_id": p.id, "changes": changed}, db_path=db_path)
        return [Reply("⚠️ გადახდამდე ფასები ხელახლა შევამოწმე და ცვლილება ვიპოვე:\n• " + "\n• ".join(changed) +
                      "\n\nჯაჭვი გაწყდა: გადახდა არ შესრულდა. ხელახლა მოვძებნი და ახალ ვარიანტებს ისევ "
                      "დასამტკიცებლად წარვადგენ.", to=to,
                      buttons=[[Button("🔄 ხელახლა ძებნა", "research")]])]
    audit.log("control", "revalidation.ok", {"purchase_id": p.id}, db_path=db_path)
    m = issue_cart_mandate(intent_id=p.session_id, basket_hash=p.basket.price_snapshot_hash, total_gel=p.total,
                           supplier_ids=[o.supplier_id for o in p.orders])
    p.mandate, p.mandate_hash = m, mandate_hash(m)
    audit.log("control", "cart_mandate.issued", {"purchase_id": p.id, "mandate_id": m.id, "hash": p.mandate_hash,
                                                 "total": m.total_gel}, db_path=db_path)
    try:
        from control.solana_anchor import anchor
        p.solana_signature = anchor(f"tamara:{p.id}:mandate:{p.mandate_hash}")
        if p.solana_signature:
            audit.log("control", "solana.anchored", {"purchase_id": p.id, "signature": p.solana_signature},
                      db_path=db_path)
    except Exception as e:                               # anchoring must never block a purchase
        audit.log("control", "solana.failed", {"purchase_id": p.id, "error": type(e).__name__}, db_path=db_path)
    p.status = "PAYING"
    save(p, db_path)
    company = load_company(p.company_id)
    replies: list[Reply] = []
    decline = _take_demo("decline_next")
    for o in p.orders:
        o.status = "PAYMENT_PENDING"
        res = payments.pay(order_id=o.id, supplier_id=o.supplier_id, amount_gel=o.amount,
                           basket_hash=p.basket.price_snapshot_hash, mandate=m, idempotency_key=f"{p.id}:{o.id}",
                           desc=f"Tamara {p.id} — {o.supplier_name}", decline=decline, db_path=db_path)
        o.payment = {k: v for k, v in res.items() if k != "raw"}
        if res["status"] != "PAID":
            o.status = "DECLINED" if res["status"] in ("DECLINED", "REJECTED") else "FAILED"
            p.status = "PARTIALLY_PAID" if any(x.status in ("PAID", "AWAITING_DELIVERY") for x in p.orders) else "DECLINED"
            save(p, db_path)
            replies.append(Reply(
                f"❌ გადახდა ვერ შესრულდა — {o.supplier_name}, {o.amount:.2f} ₾.\n"
                f"მიზეზი: {res.get('message') or res.get('provider_status')} ({res.get('provider')}).\n"
                f"უსასრულოდ არ ვცდი: შესყიდვა შევაჩერე, დანარჩენი შეკვეთები არ გადაიხდება. "
                f"ბუღალტერს შევატყობინე 🙏", to=to))
            replies.append(Reply(f"👩‍💼 ბუღალტერს: შესყიდვა {p.id} ({p.requester}) — გადახდა უარყოფილია "
                                 f"({o.supplier_name}, {o.amount:.2f} ₾). გთხოვთ, შეამოწმოთ კომპანიის ბარათი.",
                                 to=config.get("TELEGRAM_ACCOUNTANT_CHAT_ID") or to))
            audit.log("tamara", "accountant.notified", {"purchase_id": p.id, "order_id": o.id}, db_path=db_path)
            break
        o.status, o.paid_at = "PAID", datetime.now(UTC)
        seller = {"legal_name": o.supplier_name, "identification_code": "—", "legal_address": ""}
        inv = invoices.generate({"id": o.id, "lines": [l.model_dump() for l in o.lines], "delivery_fee": o.delivery_fee,
                                 "payment_id": res.get("payment_id")}, company.legal.model_dump(), seller)
        o.invoice_no, o.waybill_no, o.status = inv["invoice_no"], inv["waybill_no"], "AWAITING_DELIVERY"
        audit.log("payments", "invoice.issued", {"order_id": o.id, "invoice": inv["invoice_no"],
                                                 "waybill": inv["waybill_no"]}, db_path=db_path)
        save(p, db_path)
        links = "\n".join(f"   🔗 {l.title}: {unquote(l.url)}" for l in o.lines)
        replies.append(Reply(
            f"✅ გადახდილია — {o.supplier_name}: {o.amount:.2f} ₾\n"
            f"შეკვეთა № {o.id} · გადახდა: {res.get('provider')} ({res.get('provider_status')}"
            f"{', ' + res['masked_card'] if res.get('masked_card') else ''})\n"
            f"ანგარიშ-ფაქტურა {o.invoice_no} და ზედნადები {o.waybill_no} — ს/კ {company.legal.identification_code}\n"
            f"შესყიდვის ბმულები:\n{links}\n"
            f"მიტანა: {o.delivery_days} დღეში. ნივთს რომ მიიღებთ, დააჭირეთ „📦 მივიღე“.",
            to=to, document=inv["path"],
            buttons=[[Button(f"📦 მივიღე — {o.supplier_name}"[:40], f"dlv:{p.id}:{o.id}")]]))
    if p.status == "PAYING":
        p.status = "PAID"
        save(p, db_path)
        proof = (f"\n⛓ Solana Devnet მტკიცებულება: https://explorer.solana.com/tx/{p.solana_signature}?cluster=devnet"
                 if p.solana_signature else "")
        replies.append(Reply(f"🎉 შესყიდვა {p.id} დასრულდა: {len(p.orders)} მაღაზია, სულ {p.total:.2f} ₾.\n"
                             f"მანდატი {m.id} ხელმოწერილია კონტროლის სერვისის მიერ (Ed25519).{proof}", to=to))
    return replies


# ------------------------------------------------------------------ 5. delivery, timeout, refund
def confirm_delivery(pid: str, order_id: str, by: str, db_path: Path = DB_PATH) -> list[Reply]:
    p = load(pid, db_path)
    o = next((o for o in p.orders if o.id == order_id), None) if p else None
    if not o or o.status not in ("AWAITING_DELIVERY",):
        return [Reply("ეს შეკვეთა უკვე დახურულია.")]
    o.status, o.delivered_at = "DELIVERED", datetime.now(UTC)
    if all(x.status in ("DELIVERED", "REFUNDED") for x in p.orders):
        p.status = "DELIVERED"
    save(p, db_path)
    audit.log(by, "delivery.confirmed", {"purchase_id": p.id, "order_id": o.id, "waybill": o.waybill_no}, db_path=db_path)
    return [Reply(f"📦 მადლობა! {o.supplier_name}-ის შეკვეთა მიღებულია, ზედნადები {o.waybill_no} დადასტურდა.")]


def overdue(db_path: Path = DB_PATH) -> list[Reply]:
    """Orders not confirmed in time -> ask 'wait or refund?' once."""
    out = []
    for p in all_purchases(db_path):
        timeout = load_company(p.company_id).delivery_confirm_timeout
        for o in p.orders:
            if o.status == "AWAITING_DELIVERY" and not o.asked_wait_or_refund and o.paid_at and \
                    datetime.now(UTC) - o.paid_at > timedelta(seconds=timeout):
                o.asked_wait_or_refund = True
                save(p, db_path)
                audit.log("tamara", "delivery.overdue", {"purchase_id": p.id, "order_id": o.id}, db_path=db_path)
                out.append(Reply(f"⏰ {o.supplier_name}-ის შეკვეთა ({o.amount:.2f} ₾) ჯერ არ დადასტურებულა "
                                 f"მიღებულად. დაველოდოთ თუ თანხა დავაბრუნო?", to=p.chat or None, buttons=[[
                                     Button("⏳ დაველოდოთ", f"wait:{p.id}:{o.id}"),
                                     Button("↩️ დაბრუნება / თანხის მოთხოვნა", f"refund:{p.id}:{o.id}")],
                                     [Button("📦 მივიღე", f"dlv:{p.id}:{o.id}")]]))
    return out


def wait_more(pid: str, order_id: str, by: str, db_path: Path = DB_PATH) -> list[Reply]:
    p = load(pid, db_path)
    o = next((o for o in p.orders if o.id == order_id), None) if p else None
    if not o or o.status != "AWAITING_DELIVERY":
        return [Reply("ეს შეკვეთა უკვე დახურულია.")]
    o.paid_at, o.asked_wait_or_refund = datetime.now(UTC), False
    save(p, db_path)
    audit.log(by, "delivery.wait", {"purchase_id": p.id, "order_id": o.id}, db_path=db_path)
    return [Reply("კარგი, კიდევ დაველოდები და მერე ისევ გკითხავთ ⏳")]


def refund(pid: str, order_id: str, by: str, db_path: Path = DB_PATH) -> list[Reply]:
    p = load(pid, db_path)
    o = next((o for o in p.orders if o.id == order_id), None) if p else None
    if not o or o.status not in ("AWAITING_DELIVERY", "PAID", "DELIVERED"):
        return [Reply("ამ შეკვეთაზე თანხის დაბრუნება შეუძლებელია (უკვე დაბრუნებულია ან გადახდილი არ არის).")]
    before = o.status                                    # DELIVERED -> refund after a return (e.g. defective item)
    o.status = "REFUND_REQUESTED"
    save(p, db_path)
    r = payments.refund(o.id, o.amount, db_path=db_path,
                        reason="returned after delivery" if before == "DELIVERED" else "delivery not confirmed")
    if r.get("ok"):
        o.status = "REFUNDED"
        if all(x.status in ("DELIVERED", "REFUNDED") for x in p.orders):
            p.status = "REFUNDED" if all(x.status == "REFUNDED" for x in p.orders) else "DELIVERED"
        save(p, db_path)
        return [Reply(f"💸 თანხა დაბრუნდა: {o.amount:.2f} ₾ ({o.supplier_name}, შეკვეთა {o.id}). სტატუსი: REFUNDED.")]
    o.status = before
    save(p, db_path)
    return [Reply(f"⚠️ თანხის დაბრუნება ვერ მოხერხდა: {r.get('message')}. ბუღალტერს შევატყობინე.")]
