"""Conversation state of one procurement request (one per chat/request).

The clarification rule is enforced HERE, in code: an item is searchable only when it has a
quantity, a unit, a variant (or explicitly "doesn't matter") and a confirmed product name.
"""
from __future__ import annotations

import re
import json
import sqlite3
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import BaseModel, Field

from shared.config import DB_PATH
from shared.schemas import Basket, Category, Product

ANY = "არ აქვს მნიშვნელობა"
STANDARD = "✨ შენ გადაწყვიტე სტანდარტით"
MANUAL = "✍️ ჩავწერ ხელით"
# short, clear button labels for the special answers
LABELS = {ANY: "🤷 არ აქვს მნიშვნელობა", STANDARD: "✨ სტანდარტით", MANUAL: MANUAL, "კი": "✅ კი", "არა": "❌ არა"}


class DraftItem(BaseModel):
    original_text: str                 # what the employee wrote ("ასაღები")
    search_term: str                   # correct product name used for search ("აქანდაზი")
    category: Category
    qty: float | None = None
    unit: str | None = None
    variant: str | None = None         # concrete variant, or ANY
    brand: str | None = None           # concrete brand, or ANY
    brand_matters: bool = False        # asked only where brand usually matters (coffee, electronics…)
    name_confirmed: bool = True        # False while "აქანდაზს გულისხმობთ?" is unanswered
    assumption_ka: str = ""            # stated in the analysis ("ავიღე კომპანიის სტანდარტი: …")

    def missing(self) -> list[str]:
        out = []
        if self.qty is None or self.qty <= 0:
            out.append("qty")
        if not (self.unit or "").strip():
            out.append("unit")
        if not (self.variant or "").strip():
            out.append("variant")
        if self.brand_matters and not (self.brand or "").strip():
            out.append("brand")
        if not self.name_confirmed:
            out.append("name")
        return out

    @property
    def label(self) -> str:
        parts = [x for x in (self.variant, self.brand) if x and x != ANY]
        return self.search_term + (f" ({', '.join(parts)})" if parts else "")

    @property
    def query(self) -> str:
        # broad shop query: no duplicated words, no exact size in brackets ("(250 გრ)").
        # The exact size/variant is checked later by the variant filter and per-kg price,
        # so other pack sizes of the same product are still found and compared.
        parts = [self.search_term] + [x for x in (self.brand, self.variant) if x and x != ANY]
        words, seen = [], set()
        for w in re.sub(r"\([^)]*\)", " ", " ".join(parts)).split():
            k = w.lower().strip(",.;:")
            if k and k not in seen:
                seen.add(k)
                words.append(w)
        return " ".join(words)


class Question(BaseModel):
    id: str
    item_index: int
    field: str                         # qty | unit | variant | name
    text: str
    options: list[str] = Field(default_factory=list)
    answer: str | None = None


class Session(BaseModel):
    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:12])
    company_id: str = "demo"
    channel: str = "dashboard"         # telegram | dashboard
    requester: str = "თანამშრომელი"
    chat: str = ""                     # channel address (Telegram chat id) for later notifications
    purchase_id: str | None = None
    fresh_search: bool = False         # bypass the 6h cache (after a price change)
    deep_search: bool = False          # "🔎 განაგრძე ძებნა": wider fresh search, offers are merged
    pickup: bool = False               # "🚶 თავად წავიღებ": no delivery fee, nearest branch link
    state: str = "new"                 # new | clarifying | searching | presented | chosen
    items: list[DraftItem] = Field(default_factory=list)
    questions: list[Question] = Field(default_factory=list)
    offers: dict[int, list[Product]] = Field(default_factory=dict)        # item index -> offers
    coverage: dict[int, dict[str, str]] = Field(default_factory=dict)     # item index -> shop -> status
    candidates: dict[int, list[dict]] = Field(default_factory=dict)
    blocked: dict[int, list[dict]] = Field(default_factory=dict)          # firewall: {title, note, shop}
    baskets: list[Basket] = Field(default_factory=list)
    missing_items: list[str] = Field(default_factory=list)
    chosen_basket_id: str | None = None
    awaiting_answer: str | None = None                                    # question id answered by typing
    history: list[dict] = Field(default_factory=list)                     # LLM conversation (serialized)
    steps: list[str] = Field(default_factory=list)                        # human-readable agent log

    def ready(self) -> bool:
        return bool(self.items) and all(not it.missing() for it in self.items)

    def open_questions(self) -> list[Question]:
        return [q for q in self.questions if q.answer is None]

    def log(self, text: str) -> None:
        self.steps.append(text)


# ------------------------------------------------------------------ replies to a channel
@dataclass
class Button:
    label: str
    data: str            # sent back to the agent when pressed (<= 64 bytes for Telegram)


@dataclass
class Reply:
    text: str
    buttons: list[list[Button]] = field(default_factory=list)
    photos: list[tuple[str, str]] = field(default_factory=list)   # (image url, caption)
    kind: str = "message"                                          # message | progress | question | alternatives
    to: str | None = None                                          # another chat (approver/accountant); None = same chat
    document: str | None = None                                    # local file to attach (invoice)
    parts: list[str] = field(default_factory=list)                 # separate messages (Telegram); text = all


# ------------------------------------------------------------------ storage
SCHEMA = "CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, chat TEXT, data TEXT NOT NULL);" \
         "CREATE TABLE IF NOT EXISTS remembered_choices (company_id TEXT, term TEXT, value TEXT, " \
         "PRIMARY KEY (company_id, term));"


def _db(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.executescript(SCHEMA)
    return conn


def save(session: Session, chat: str = "", db_path: Path = DB_PATH) -> None:
    conn = _db(db_path)
    with conn:
        conn.execute("INSERT OR REPLACE INTO sessions VALUES (?,?,?)",
                     (session.id, chat, session.model_dump_json()))
    conn.close()


def load(session_id: str, db_path: Path = DB_PATH) -> Session | None:
    conn = _db(db_path)
    row = conn.execute("SELECT data FROM sessions WHERE id=?", (session_id,)).fetchone()
    conn.close()
    return Session.model_validate_json(row[0]) if row else None


def remember_choice(company_id: str, term: str, value: str, db_path: Path = DB_PATH) -> None:
    conn = _db(db_path)
    with conn:
        conn.execute("INSERT OR REPLACE INTO remembered_choices VALUES (?,?,?)",
                     (company_id, term.strip().lower(), value))
    conn.close()


def remembered(company_id: str, db_path: Path = DB_PATH) -> dict[str, str]:
    conn = _db(db_path)
    rows = conn.execute("SELECT term, value FROM remembered_choices WHERE company_id=?", (company_id,)).fetchall()
    conn.close()
    return dict(rows)


def dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False)
