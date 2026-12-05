"""Shared data schemas for all Tamara services (CLAUDE.md section 6.1).

Every service (gateway, control, payments, agent, dashboard) imports these
models so that data looks the same everywhere.
"""
from __future__ import annotations

from datetime import UTC, date, datetime
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


# ---------------------------------------------------------------- categories
class Category(str, Enum):
    office = "office"
    food = "food"
    hygiene = "hygiene"
    household = "household"
    furniture = "furniture"
    electronics = "electronics"


CATEGORY_KA: dict[Category, str] = {
    Category.office: "საკანცელარიო",
    Category.food: "საკვები და სასმელი",
    Category.hygiene: "ჰიგიენა",
    Category.household: "საყოფაცხოვრებო",
    Category.furniture: "ავეჯი",
    Category.electronics: "ტექნიკა",
}

# Fraud-vector categories: always blocked, no company setting can enable them.
BLOCKED_KEYWORDS = ["gift card", "voucher", "crypto", "money transfer", "gambling",
                    "სასაჩუქრე ბარათი", "ვაუჩერი", "კრიპტო", "ფულადი გზავნილი", "აზარტ"]


def parse_category(value: str) -> Category:
    """Accept either the English code ('office') or the Georgian name."""
    v = (value or "").strip()
    for c in Category:
        if v.lower() == c.value or v == CATEGORY_KA[c]:
            return c
    raise ValueError(f"უცნობი კატეგორია: '{value}'")


# ---------------------------------------------------------------- company
class ApprovalStep(BaseModel):
    step: int
    role: str
    approver_name: str
    telegram_chat_id: Optional[str] = None


class Approver(BaseModel):
    """A person/role who can approve purchases. Requests go to their Telegram chat."""
    role: str                       # short id, e.g. accountant, procurement, director
    name: str                       # shown on buttons: "ბუღალტერი"
    telegram_chat_id: Optional[str] = None


class Limits(BaseModel):
    max_per_purchase_gel: Optional[float] = None
    max_per_day_gel: Optional[float] = None
    max_purchases_per_day: Optional[int] = None


class CompanyLegal(BaseModel):
    legal_name: str = ""
    identification_code: str = ""   # ს/კ
    legal_address: str = ""
    vat_payer: bool = True
    delivery_address: str = ""
    contact_person: str = ""
    phone: str = ""
    email: str = ""


class Company(BaseModel):
    id: str
    name: str
    categories_enabled: list[Category]
    legal: CompanyLegal = Field(default_factory=CompanyLegal)
    # company standards used by "✨ შენ გადაწყვიტე სტანდარტით": product term -> standard variant/qty
    defaults: dict[str, str] = Field(default_factory=dict)
    # Tamara pays without human approval up to this amount per category (only if the chain has 0 steps)
    auto_buy_limit_gel: dict[Category, float] = Field(default_factory=dict)
    mandate_deadline_days: int = 7
    approval_chains: dict[Category, list[ApprovalStep]] = Field(default_factory=dict)
    approvers: list[Approver] = Field(default_factory=list)
    # above this total (any category) Tamara never buys without approval
    auto_buy_max_gel: Optional[float] = None
    # who approves when an amount limit is exceeded (in this order)
    over_limit_chain: list[str] = Field(default_factory=lambda: ["manager"])
    limits: Limits = Field(default_factory=Limits)
    small_difference_pct: float = 5.0
    # sustainability: on EQUAL price prefer eco-labelled products / fewer deliveries (price stays decisive)
    prefer_sustainable: bool = False
    delivery_confirm_timeout: int = 120  # seconds in demo; would be hours in production

    def approver(self, role: str) -> Approver | None:
        return next((a for a in self.approvers if a.role == role), None)

    def chain_for(self, category: Category) -> list[ApprovalStep]:
        return sorted(self.approval_chains.get(category, []), key=lambda s: s.step)


# ---------------------------------------------------------------- catalog
class SupplierSource(str, Enum):
    company_list = "company_list"
    open_search = "open_search"


class Supplier(BaseModel):
    id: str
    name: str
    website: str
    categories: list[Category]
    trusted: bool = True
    source: SupplierSource = SupplierSource.company_list
    delivery_fee_gel: float = 0.0
    free_delivery_from_gel: Optional[float] = None
    delivery_days: int = 1
    added_by: str = "import"
    added_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    def delivery_fee_for(self, subtotal_gel: float) -> float:
        if self.free_delivery_from_gel is not None and subtotal_gel >= self.free_delivery_from_gel:
            return 0.0
        return self.delivery_fee_gel


class Product(BaseModel):
    id: str
    supplier_id: str
    title_ka: str
    characteristics: dict[str, str] = Field(default_factory=dict)
    category: Category
    unit: str
    price_gel: float
    vat_included: bool = True
    in_stock: bool = True
    url: str
    snapshot_date: date
    quarantined: bool = False
    firewall_note: Optional[str] = None


# ---------------------------------------------------------------- requests & baskets
class RequestItem(BaseModel):
    text_ka: str
    qty: float
    unit: str


class ParsedItem(BaseModel):
    category: Category
    query: str
    qty: float
    unit: str


class Request(BaseModel):
    id: str
    company_id: str
    requester: str
    items: list[RequestItem] = Field(default_factory=list)
    parsed_items: list[ParsedItem] = Field(default_factory=list)


class BasketLine(BaseModel):
    item: str
    product_id: str
    supplier_id: str
    qty: float
    unit_price: float
    line_total: float
    url: str


class BasketDelivery(BaseModel):
    supplier_id: str
    fee: float
    days: int


class Basket(BaseModel):
    id: str
    rank: int  # 1..3, 1 = cheapest = recommendation
    lines: list[BasketLine]
    delivery: list[BasketDelivery]
    suppliers_count: int
    delivery_days: int  # max over suppliers
    total_gel: float
    note_ka: str = ""
    price_snapshot_hash: str
    eco: dict[str, str] = Field(default_factory=dict)  # product_id -> eco labels found on the product
    co2_kg: float = 0.0                                 # ESTIMATED delivery CO2 (per shop delivery)


# ---------------------------------------------------------------- mandates & approvals
class IntentMandate(BaseModel):
    id: str
    request_id: str
    company_id: str
    items: list[ParsedItem]
    expires_at: datetime
    signature: str = ""


class CartMandate(BaseModel):
    id: str
    intent_id: str
    basket_hash: str
    total_gel: float
    supplier_ids: list[str]
    issued_at: datetime
    expires_at: datetime
    signature: str = ""


class StepStatus(str, Enum):
    pending = "pending"
    approved = "approved"
    rejected = "rejected"


class Channel(str, Enum):
    telegram = "telegram"
    dashboard = "dashboard"


class CategoryStep(BaseModel):
    category: Category
    step: int
    role: str
    status: StepStatus = StepStatus.pending
    decided_by: Optional[str] = None
    decided_at: Optional[datetime] = None
    channel: Optional[Channel] = None


class Approval(BaseModel):
    id: str
    basket_id: str
    category_steps: list[CategoryStep] = Field(default_factory=list)
    status: StepStatus = StepStatus.pending


# ---------------------------------------------------------------- orders & audit
class OrderStatus(str, Enum):
    CREATED = "CREATED"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    APPROVED = "APPROVED"
    PAYMENT_PENDING = "PAYMENT_PENDING"
    PAID = "PAID"
    DECLINED = "DECLINED"
    FAILED = "FAILED"
    INVOICED = "INVOICED"
    AWAITING_DELIVERY = "AWAITING_DELIVERY"
    DELIVERED = "DELIVERED"
    REFUND_REQUESTED = "REFUND_REQUESTED"
    REFUNDED = "REFUNDED"


class Order(BaseModel):
    id: str
    basket_id: str
    supplier_id: str
    amount_gel: float
    status: OrderStatus = OrderStatus.CREATED
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class AuditEvent(BaseModel):
    seq: int
    ts: datetime
    actor: str
    action: str
    payload_json: str
    prev_hash: str
    hash: str
    solana_signature: Optional[str] = None
