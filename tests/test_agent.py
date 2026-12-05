"""Agent loop tests with a scripted fake LLM (no network): code guardrails must hold
whatever the model does."""
from datetime import date
from pathlib import Path

import pytest

from agent.llm import ModelTurn
from agent.session import ANY, STANDARD, Session
from agent.tamara import Tamara
from gateway.catalog import import_csv
from gateway.live_search import SearchResult
from shared.schemas import Category, Product

FIX = Path(__file__).parent / "fixtures"


class FakeLLM:
    """Plays a script: a list of turns; each turn is a list of (tool, args) calls or a text."""
    def __init__(self, script):
        self.script, self.seen = list(script), []

    def user_content(self, text):
        return {"role": "user", "text": text}

    def tool_content(self, results):
        self.seen.append(results)
        return {"role": "tool", "results": results}

    def step(self, history, system, tools):
        turn = self.script.pop(0)
        if isinstance(turn, str):
            return ModelTurn(text=turn), {"role": "model", "text": turn}
        return ModelTurn(calls=turn), {"role": "model", "calls": turn}


@pytest.fixture()
def db(tmp_path):
    p = tmp_path / "t.db"
    import_csv(FIX / "suppliers.csv", FIX / "catalog.csv", db_path=p)
    return p


def prod(pid, sid, price, title, cat=Category.household, img=None):
    return Product(id=pid, supplier_id=sid, title_ka=title, category=cat, unit="ცალი", price_gel=price,
                   url=f"https://shop/{pid}", snapshot_date=date.today(),
                   characteristics={"image_url": img} if img else {})


def fake_search(query, category, qty, unit, db_path=None):
    if "ცოცხი" in query or "აქანდაზ" in query:
        return SearchResult([prod("b1", "S02", 4.17, "ცოცხი აქანდაზით", img="https://shop/b1.jpg"),
                             prod("b2", "S02", 39.0, "ელექტრო ცოცხი")], coverage={"Shop": "✅ 2 შეთავაზება"})
    return SearchResult([], coverage={"Shop": "— ამ მაღაზიაში ვერ მოიძებნა"})


BROOM_NO_QTY = {"original_text": "ასაღები", "search_term": "ცოცხი აქანდაზით", "category": "household",
                "qty": None, "unit": None, "variant": None, "name_confirmed": False}


def test_search_is_blocked_until_clarified_and_questions_cover_every_gap(db):
    llm = FakeLLM([
        [("set_items", {"items": [BROOM_NO_QTY]}), ("search_offers", {})],   # model tries to skip clarification
        [("ask_clarification", {"intro_ka": "დამიზუსტეთ", "questions": [   # and forgets the qty question
            {"item_index": 0, "field": "name", "question_ka": "აქანდაზს გულისხმობთ?", "options": ["კი"]}]})],
    ])
    searched = []
    t = Tamara(llm=llm, search_fn=lambda *a, **k: searched.append(a) or fake_search(*a, **k),
               candidates_fn=None, variant_filter=lambda v, p: p, db_path=db)
    s = Session()
    replies = t.handle_text(s, "მომიძებნე ასაღები")
    assert searched == []                                             # code refused the search
    assert "blocked" in llm.seen[0][1][1]["error"]
    fields = {q.field for q in s.questions}
    assert {"name", "qty", "variant", "brand"} <= fields                        # code added the missing questions
    var_q = next(q for q in s.questions if q.field == "variant")
    assert ANY in var_q.options and STANDARD in var_q.options
    assert len(replies) == 1 and replies[0].kind == "question" and replies[0].buttons


def test_buttons_collected_then_one_llm_turn_then_search_and_present(db):
    llm = FakeLLM([
        [("set_items", {"items": [BROOM_NO_QTY]})],
        [("ask_clarification", {"intro_ka": "", "questions": [
            {"item_index": 0, "field": "name", "question_ka": "აქანდაზს გულისხმობთ?", "options": []},
            {"item_index": 0, "field": "qty", "question_ka": "რამდენი?", "options": ["1 ცალი", "2 ცალი"]},
            {"item_index": 0, "field": "variant", "question_ka": "როგორი?", "options": ["აქანდაზით", "ელექტრო"]}]})],
        # after all answers: one LLM turn does the rest
        [("set_items", {"items": [dict(BROOM_NO_QTY, qty=1, unit="ცალი", variant="აქანდაზით", brand=ANY, name_confirmed=True)]}),
         ("search_offers", {})],
        [("build_alternatives", {})],
        [("present_alternatives", {"justification_ka": "#1 ყველაზე იაფია."})],
    ])
    progress = []
    t = Tamara(llm=llm, search_fn=fake_search, candidates_fn=None,
               variant_filter=lambda v, ps: [p for p in ps if "ელექტრო" not in p.title_ka], db_path=db)
    s = Session()
    t.handle_text(s, "მომიძებნე ასაღები")
    qs = list(s.questions)
    assert any(q.field == "brand" and ANY in q.options for q in qs)   # brand asked (added by code)
    for q in qs[:-1]:
        assert t.handle_button(s, f"ans:{q.id}:0") == []                # waits for the other answers
    out = t.handle_button(s, f"ans:{qs[-1].id}:0", notify=progress.append)
    assert progress and "წუთი" in progress[0].text                     # polite time estimate
    alt = out[-1]
    assert alt.kind == "alternatives" and "ვარიანტი #1" in alt.text
    assert "ელექტრო" not in alt.text                                   # variant filter applied
    assert alt.photos and alt.photos[0][0] == "https://shop/b1.jpg"
    assert "https://shop/b1" in alt.text                                # exact product link
    assert alt.buttons[0][0].data.startswith("choose:")
    chosen = t.handle_button(s, alt.buttons[0][0].data)
    assert s.state == "chosen" and "ვარიანტი #1" in chosen[0].text


def test_blocked_categories_and_step_limit(db):
    llm = FakeLLM([[("set_items", {"items": [{"original_text": "სასაჩუქრე ბარათი 100 ₾", "search_term": "სასაჩუქრე ბარათი",
                                              "category": "office", "qty": 1, "unit": "ცალი", "variant": ANY}]})]]
                  + [[("get_standards", {"terms": ["x"]})]] * 40)
    t = Tamara(llm=llm, search_fn=fake_search, candidates_fn=None, db_path=db)
    s = Session()
    replies = t.handle_text(s, "მიყიდე სასაჩუქრე ბარათი")
    assert s.items == [] and "აკრძალული" in llm.seen[0][0][1]["rejected"][0]
    assert "გაგრძელდა" in replies[-1].text and "30" in s.steps[-1]


def test_standards_from_company_config(db):
    llm = FakeLLM([[("get_standards", {"terms": ["ყავა"]})], [("reply", {"text_ka": "ok"})]])
    t = Tamara(llm=llm, search_fn=fake_search, candidates_fn=None, db_path=db)
    t.handle_text(Session(), "სტანდარტით")
    assert "1 კგ" in llm.seen[0][0][1]["ყავა"]["company_standard"]


def test_candidate_add_button_makes_shop_trusted_and_audited(db):
    from gateway.catalog import get_suppliers
    from gateway.live_search import search_candidates
    from gateway.browser_check import PageData
    from shared import audit
    page = PageData(url="https://cheap-shop.ge/a", ok=True, status=200, text="ცოცხი აქანდაზით 2.00 ₾", links=[])
    c = search_candidates("ცოცხი", Category.household, best_trusted_price=4.0, finder=lambda p: [page.url],
                          reader=lambda u: [page], extractor=lambda q, pg: [{"title": "ცოცხი აქანდაზით", "price_gel": 2}],
                          db_path=db)[0]
    t = Tamara(llm=FakeLLM([]), search_fn=fake_search, candidates_fn=None, db_path=db)
    s = Session(requester="ეკო")
    out = t.handle_button(s, f"addcand:{c['id']}")
    assert "დაემატა" in out[0].text and out[0].buttons[0][0].data == "research"
    sup = next(x for x in get_suppliers(db) if x.website == "https://cheap-shop.ge")
    assert sup.trusted and sup.source.value == "open_search" and sup.added_by == "ეკო"
    ev = audit.events(db)[0]
    assert ev["action"] == "supplier.trusted_added" and audit.verify(db)["ok"]


def test_audit_chain_detects_tampering(tmp_path):
    import sqlite3
    from shared import audit
    db = tmp_path / "a.db"
    for i in range(3):
        audit.log("tamara", "step", {"i": i}, db_path=db)
    assert audit.verify(db) == {"ok": True, "count": 3, "head": audit.events(db)[0]["hash"]}
    conn = sqlite3.connect(db)
    conn.execute("UPDATE audit SET payload_json='{\"i\": 99}' WHERE seq=2")
    conn.commit()
    assert audit.verify(db)["broken_at"] == 2
