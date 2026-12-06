"""Control + payment rules (offline: MOCK provider, no browser, no Solana)."""
from datetime import date
from pathlib import Path

import pytest

from control import mandates
from gateway.catalog import import_csv
from payments import service
from payments.flitt import MockTBCProvider
from shared import audit
from shared.schemas import Basket, BasketDelivery, BasketLine, Category, Product

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture()
def env(tmp_path, monkeypatch):
    import control.purchase as cp
    import control.solana_anchor as sa
    import payments.flitt as fl
    db = tmp_path / "c.db"
    import_csv(FIX / "suppliers.csv", FIX / "catalog.csv", db_path=db)
    monkeypatch.setattr(cp, "revalidate", lambda p: [])
    monkeypatch.setattr(sa, "anchor", lambda memo: None)
    monkeypatch.setattr(fl, "vault", lambda: {})
    monkeypatch.setattr(cp, "DEMO_MODES", tmp_path / "demo.json")
    # pinned company rules: the user may change data/companies/demo.yaml in ⚙️ Settings at any time
    import yaml
    from shared.schemas import Company
    pinned = Company.model_validate(yaml.safe_load((FIX / "company_demo.yaml").read_text(encoding="utf-8")))
    monkeypatch.setattr(cp, "load_company", lambda cid="demo": pinned.model_copy(deep=True))
    return cp, db


def basket(cat=Category.household, price=10.0, sid="S02"):
    p = Product(id="p1", supplier_id=sid, title_ka="ცოცხი", category=cat, unit="ცალი", price_gel=price,
                url="https://shop/p1", snapshot_date=date.today())
    b = Basket(id="B1", rank=1, lines=[BasketLine(item="ცოცხი", product_id="p1", supplier_id=sid, qty=1,
                                                  unit_price=price, line_total=price, url=p.url)],
               delivery=[BasketDelivery(supplier_id=sid, fee=5, days=1)], suppliers_count=1, delivery_days=1,
               total_gel=price + 5, price_snapshot_hash="h" * 64)
    return b, {"p1": p}


def test_auto_buy_inside_limit(env):
    cp, db = env
    b, prods = basket(price=10)
    p, replies = cp.start("s", "", "demo", "ეკო", b, prods, db_path=db)
    assert p.auto and cp.load(p.id, db).status == "PAID"
    assert any("გადახდილია" in r.text and r.document for r in replies)


def test_two_step_approval_then_reject_path(env):
    cp, db = env
    b, prods = basket(cat=Category.electronics, price=500)
    p, replies = cp.start("s", "", "demo", "ეკო", b, prods, db_path=db)
    assert p.status == "AWAITING_APPROVAL" and [s.role for s in p.steps] == ["manager", "finance"]
    assert replies[-1].buttons[0][0].data == f"appr:{p.id}:0:y"
    assert "უკვე" in cp.decide(p.id, 1, True, "x", "telegram", db_path=db)[0].text   # finance can't go first
    nxt = cp.decide(p.id, 0, True, "მენეჯერი", "telegram", db_path=db)
    assert nxt[-1].buttons[0][0].data == f"appr:{p.id}:1:y"
    done = cp.decide(p.id, 1, True, "ფინანსისტი", "telegram", db_path=db)
    assert cp.load(p.id, db).status == "PAID" and any("გადახდილია" in r.text for r in done)
    p2, _ = cp.start("s2", "", "demo", "ეკო", b, prods, db_path=db)
    cp.decide(p2.id, 0, False, "მენეჯერი", "telegram", db_path=db)
    assert cp.load(p2.id, db).status == "REJECTED"


def test_over_auto_limit_needs_manager_and_hard_limit_blocks(env):
    cp, db = env
    b, prods = basket(price=400)                   # household auto-buy limit 300
    p, _ = cp.start("s", "", "demo", "ეკო", b, prods, db_path=db)
    assert [s.role for s in p.steps] == ["manager"]
    b, prods = basket(price=3500)                  # max_per_purchase 3000
    p, r = cp.start("s", "", "demo", "ეკო", b, prods, db_path=db)
    assert p.status == "BLOCKED" and "ლიმიტ" in r[0].text


def test_price_change_breaks_chain_and_decline_notifies_accountant(env, monkeypatch):
    cp, db = env
    monkeypatch.setattr(cp, "revalidate", lambda p: ["ფასი შეიცვალა"])
    b, prods = basket(price=10)
    p, r = cp.start("s", "", "demo", "ეკო", b, prods, db_path=db)
    assert cp.load(p.id, db).status == "PRICE_CHANGED" and "გადახდა არ შესრულდა" in r[-1].text
    monkeypatch.setattr(cp, "revalidate", lambda p: [])
    cp.set_demo_mode("decline_next", True)
    p, r = cp.start("s", "", "demo", "ეკო", b, prods, db_path=db)
    assert cp.load(p.id, db).status == "DECLINED" and any("ბუღალტერს" in x.text for x in r)


def test_refund_after_delivery_timeout(env):
    cp, db = env
    b, prods = basket(price=10)
    p, _ = cp.start("s", "", "demo", "ეკო", b, prods, db_path=db)
    o = cp.load(p.id, db).orders[0]
    r = cp.refund(p.id, o.id, "ეკო", db_path=db)
    assert "დაბრუნდა" in r[0].text and cp.load(p.id, db).orders[0].status == "REFUNDED"
    assert audit.verify(db)["ok"]


def test_payment_service_rejects_forged_or_mismatched_mandate(tmp_path):
    db = tmp_path / "p.db"
    m = mandates.issue_cart_mandate("i", "h" * 64, 20.0, ["S1"])
    ok = service.pay("o1", "S1", 20.0, "h" * 64, m, "k1", "d", provider=MockTBCProvider(), db_path=db)
    again = service.pay("o1", "S1", 20.0, "h" * 64, m, "k1", "d", provider=MockTBCProvider(), db_path=db)
    assert ok["status"] == "PAID" and again.get("idempotent_replay")          # no double charge
    forged = m.model_copy(update={"total_gel": 2000.0})
    assert service.pay("o2", "S1", 1999, "h" * 64, forged, "k2", "d", provider=MockTBCProvider(),
                       db_path=db)["status"] == "REJECTED"
    assert service.pay("o3", "S9", 20, "h" * 64, m, "k3", "d", provider=MockTBCProvider(),
                       db_path=db)["status"] == "REJECTED"                   # shop not in mandate


def test_control_and_payment_apis():
    from fastapi.testclient import TestClient
    from control.api import app as control_app
    from payments.api import app as pay_app
    c = TestClient(control_app)
    assert c.get("/public-key").json()["alg"] == "Ed25519"
    assert "approval_chains" in c.get("/company/demo/mandate").json()
    assert "ok" in c.get("/audit/verify").json()
    p = TestClient(pay_app)
    assert p.post("/callbacks/flitt", json={"order_id": "x", "order_status": "approved",
                                            "signature": "forged"}).status_code == 400


def test_dispute_package_collects_evidence(env):
    from control import dispute
    cp, db = env
    b, prods = basket(price=10)
    p, _ = cp.start("s", "", "demo", "tester", b, prods, db_path=db)
    o = cp.load(p.id, db).orders[0]
    d = dispute.build(p.id, o.id, "დაზიანებული შეფუთვა", "tester", [("a.png", b"\x89PNG")], db_path=db)
    doc = Path(d["path"]).read_text(encoding="utf-8")
    assert o.id in doc and "დაზიანებული" in doc and "Cart Mandate" in doc and d["events"] >= 3
    assert audit.events(db)[0]["action"] == "dispute.package_created"
    msg = dispute.send(p.id, o.id, d["id"], "tester", db_path=db)            # sent to the shop (mock), logged
    assert d["id"] in msg and audit.events(db)[0]["action"] == "dispute.sent"


def test_custom_approval_sequence_and_amount_rule(env, monkeypatch):
    """Company-defined chain: procurement -> accountant -> director, routed to each person's chat."""
    cp, db = env
    from gateway import catalog
    from shared.schemas import Approver, ApprovalStep
    c = catalog.load_company()
    c.approvers = [Approver(role="procurement", name="შესყიდვები", telegram_chat_id="111"),
                   Approver(role="accountant", name="ბუღალტერი", telegram_chat_id="222"),
                   Approver(role="director", name="დირექტორი", telegram_chat_id="333")]
    c.approval_chains[Category.household] = [ApprovalStep(step=1, role="procurement", approver_name="x"),
                                             ApprovalStep(step=2, role="accountant", approver_name="y")]
    c.auto_buy_max_gel, c.over_limit_chain = 100, ["director"]
    monkeypatch.setattr(cp, "load_company", lambda cid="demo": c)
    b, prods = basket(price=200)
    p, replies = cp.start("s", "", "demo", "tester", b, prods, db_path=db)
    assert [s.role for s in p.steps] == ["procurement", "accountant", "director"]
    assert replies[-1].to == "111"
    r = cp.decide(p.id, 0, True, "a", "telegram", db_path=db)
    assert r[-1].to == "222"
    assert cp.decide(p.id, 2, True, "c", "telegram", db_path=db)[0].text.startswith("ეს ნაბიჯი")   # order enforced
    r = cp.decide(p.id, 1, True, "b", "telegram", db_path=db)
    assert r[-1].to == "333"
    cp.decide(p.id, 2, True, "c", "telegram", db_path=db)
    assert cp.load(p.id, db).status == "PAID"


def test_approval_card_has_links_and_other_alternatives(env):
    cp, db = env
    b, prods = basket(cat=Category.electronics, price=500)
    b2 = b.model_copy(update={"id": "B2", "rank": 2, "total_gel": 530.0})
    p, replies = cp.start("s", "", "demo", "ეკო", b, prods, db_path=db, alternatives=[b, b2])
    card = replies[-1].text
    assert "🔗 https://shop/p1" in card and "სხვა ვარიანტები" in card and "#2 — 530.00 ₾ (+25.00 ₾)" in card


def test_step_decided_on_one_channel_is_explained_on_the_other(env):
    cp, db = env
    b, prods = basket(cat=Category.electronics, price=500)
    p, _ = cp.start("s", "", "demo", "ეკო", b, prods, db_path=db)
    cp.decide(p.id, 0, True, "ეკო", "dashboard", db_path=db)            # manager approves on the platform
    again = cp.decide(p.id, 0, True, "ნინო", "telegram", db_path=db)[0].text   # old Telegram card pressed
    assert "უკვე გადაწყვეტილია" in again and "ეკო" in again and "პლატფორმიდან" in again


def test_remove_shop_from_trusted_list(tmp_path):
    from gateway import catalog
    db = tmp_path / "t.db"
    import_csv(FIX / "suppliers.csv", FIX / "catalog.csv", db_path=db)
    before = catalog.get_suppliers(db)
    gone = catalog.remove_trusted(before[0].id, "ეკო", db_path=db)
    after = catalog.get_suppliers(db)
    assert gone.trusted is False and len(after) == len(before) - 1 and gone.id not in {s.id for s in after}
    assert any(e["action"] == "supplier.trusted_removed" for e in audit.events(db_path=db))
