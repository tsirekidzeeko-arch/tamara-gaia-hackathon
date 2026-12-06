"""Catalog: import suppliers/products from CSV into SQLite and query them.

Run:  uv run python -m gateway.catalog          (imports data/*.csv into data/tamara.db)
"""
from __future__ import annotations

import csv
import json
import sqlite3
from datetime import date
from pathlib import Path

import yaml

from shared.config import DATA_DIR, DB_PATH
from shared.schemas import Category, Company, Product, Supplier, parse_category

SCHEMA = """
CREATE TABLE IF NOT EXISTS suppliers (
    id TEXT PRIMARY KEY, data TEXT NOT NULL, trusted INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS products (
    id TEXT PRIMARY KEY, supplier_id TEXT NOT NULL, category TEXT NOT NULL,
    quarantined INTEGER NOT NULL DEFAULT 0, data TEXT NOT NULL
);
"""


# Used when the trusted list does not state delivery terms yet.
DEFAULT_DELIVERY_FEE_GEL = 5.0
DEFAULT_DELIVERY_DAYS = 2


class ImportError_(Exception):
    """Raised with a Georgian, human-readable list of problems in the CSV."""


def _yes(v: str) -> bool:
    return (v or "").strip().lower() in {"yes", "y", "true", "1", "კი", "დიახ"}


def _num(v: str, field: str, row: int) -> float:
    try:
        return float((v or "").strip().replace(",", "."))
    except ValueError:
        raise ValueError(f"ხაზი {row}: '{field}' უნდა იყოს რიცხვი, მივიღე '{v}'")


def read_suppliers(path: Path) -> list[Supplier]:
    out, errors = [], []
    with open(path, encoding="utf-8-sig", newline="") as f:
        for i, r in enumerate(csv.DictReader(f), start=2):
            try:
                free = (r.get("free_delivery_from_gel") or "").strip()
                fee = (r.get("delivery_fee_gel") or "").strip()
                days = (r.get("delivery_days") or "").strip()
                out.append(Supplier(
                    id=r["supplier_id"].strip(),
                    name=r["name"].strip(),
                    website=r["website"].strip(),
                    categories=[parse_category(c) for c in r["categories"].split(";") if c.strip()],
                    # blank = not yet known -> conservative default, shown as such in the UI
                    delivery_fee_gel=_num(fee, "delivery_fee_gel", i) if fee else DEFAULT_DELIVERY_FEE_GEL,
                    free_delivery_from_gel=_num(free, "free_delivery_from_gel", i) if free else None,
                    delivery_days=int(_num(days, "delivery_days", i)) if days else DEFAULT_DELIVERY_DAYS,
                    trusted=_yes(r.get("trusted", "yes")),
                ))
            except Exception as e:  # collect all problems, report at once
                errors.append(f"suppliers.csv ხაზი {i}: {e}")
    if errors:
        raise ImportError_("\n".join(errors))
    return out


def read_products(path: Path, supplier_ids: set[str]) -> list[Product]:
    out, errors, seen = [], [], set()
    with open(path, encoding="utf-8-sig", newline="") as f:
        for i, r in enumerate(csv.DictReader(f), start=2):
            try:
                pid = r["product_id"].strip()
                if pid in seen:
                    raise ValueError(f"product_id '{pid}' მეორდება")
                seen.add(pid)
                sid = r["supplier_id"].strip()
                if sid not in supplier_ids:
                    raise ValueError(f"supplier_id '{sid}' არ არის suppliers.csv-ში")
                price = _num(r["price_gel"], "price_gel", i)
                if price <= 0:
                    raise ValueError("ფასი უნდა იყოს 0-ზე მეტი")
                chars = {k: r[k].strip() for k in ("brand", "size", "pack_qty") if (r.get(k) or "").strip()}
                out.append(Product(
                    id=pid, supplier_id=sid, title_ka=r["title_ka"].strip(),
                    characteristics=chars, category=parse_category(r["category"]),
                    unit=r["unit"].strip(), price_gel=price,
                    vat_included=_yes(r.get("vat_included", "yes")),
                    in_stock=_yes(r.get("in_stock", "yes")),
                    url=r["url"].strip(),
                    snapshot_date=date.fromisoformat(r["snapshot_date"].strip()),
                ))
            except Exception as e:
                errors.append(f"catalog.csv ხაზი {i}: {e}")
    if errors:
        raise ImportError_("\n".join(errors))
    return out


def connect(db_path: Path = DB_PATH) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.executescript(SCHEMA)
    return conn


def import_csv(suppliers_csv: Path = DATA_DIR / "suppliers.csv",
               catalog_csv: Path = DATA_DIR / "catalog.csv",
               db_path: Path = DB_PATH) -> tuple[int, int]:
    """Validate both files fully first; only then replace the catalog in the DB."""
    suppliers = read_suppliers(suppliers_csv)
    products = read_products(catalog_csv, {s.id for s in suppliers}) if catalog_csv.exists() else []
    conn = connect(db_path)
    ids = {s.id for s in suppliers}
    kept = [x for x in (Supplier.model_validate_json(r[0]) for r in conn.execute("SELECT data FROM suppliers"))
            if x.source.value == "open_search" and x.id not in ids]   # shops a human added from open search stay
    with conn:
        conn.execute("DELETE FROM products")
        conn.execute("DELETE FROM suppliers")
        conn.executemany("INSERT INTO suppliers VALUES (?,?,?)",
                         [(s.id, s.model_dump_json(), int(s.trusted)) for s in suppliers + kept])
        conn.executemany("INSERT INTO products VALUES (?,?,?,?,?)",
                         [(p.id, p.supplier_id, p.category.value, int(p.quarantined), p.model_dump_json())
                          for p in products])
    conn.close()
    return len(suppliers), len(products)


def get_suppliers(db_path: Path = DB_PATH, trusted_only: bool = True) -> list[Supplier]:
    conn = connect(db_path)
    q = "SELECT data FROM suppliers" + (" WHERE trusted=1" if trusted_only else "")
    rows = conn.execute(q).fetchall()
    conn.close()
    return [Supplier.model_validate_json(r[0]) for r in rows]


def get_products(db_path: Path = DB_PATH, category: Category | None = None) -> list[Product]:
    conn = connect(db_path)
    if category:
        rows = conn.execute("SELECT data FROM products WHERE category=?", (category.value,)).fetchall()
    else:
        rows = conn.execute("SELECT data FROM products").fetchall()
    conn.close()
    return [Product.model_validate_json(r[0]) for r in rows]


def remove_trusted(supplier_id: str, removed_by: str, db_path: Path = DB_PATH) -> Supplier:
    """Company user removes a shop from the trusted list (audit-logged). Tamara stops reading prices there
    from the next search; past purchases from it stay in the history."""
    from gateway.live_search import _db as search_db
    from shared import audit
    conn = search_db(db_path)
    row = conn.execute("SELECT data FROM suppliers WHERE id=?", (supplier_id,)).fetchone()
    if not row:
        conn.close()
        raise KeyError("მაღაზია ვერ მოიძებნა")
    sup = Supplier.model_validate_json(row[0]).model_copy(update={"trusted": False})
    with conn:
        conn.execute("UPDATE suppliers SET data=?, trusted=0 WHERE id=?", (sup.model_dump_json(), supplier_id))
        conn.execute("DELETE FROM search_cache")          # cached results may still contain this shop
    conn.close()
    audit.log(removed_by, "supplier.trusted_removed", {"supplier_id": sup.id, "name": sup.name}, db_path=db_path)
    return sup


def add_trusted_from_candidate(candidate_id: str, approved_by: str, db_path: Path = DB_PATH) -> Supplier:
    """Company user confirmed an open-search candidate -> its shop becomes trusted (audit-logged).
    From the next search Tamara reads prices there too."""
    from gateway.live_search import _db as search_db, domain_of
    from shared import audit
    from shared.schemas import SupplierSource
    conn = search_db(db_path)
    row = conn.execute("SELECT domain, category, url FROM candidates WHERE id=?", (candidate_id,)).fetchone()
    if not row:
        conn.close()
        raise KeyError("კანდიდატი ვერ მოიძებნა")
    domain, category, _ = row
    existing = [s for s in get_suppliers(db_path, trusted_only=False) if domain_of(s.website) == domain]
    if existing:
        sup = existing[0].model_copy(update={"trusted": True})
        if Category(category) not in sup.categories:
            sup.categories.append(Category(category))
    else:
        sup = Supplier(id="O-" + domain.replace(".", "-"), name=domain, website=f"https://{domain}",
                       categories=[Category(category)], trusted=True, source=SupplierSource.open_search,
                       delivery_fee_gel=DEFAULT_DELIVERY_FEE_GEL, delivery_days=DEFAULT_DELIVERY_DAYS,
                       added_by=approved_by)
    with conn:
        conn.execute("INSERT OR REPLACE INTO suppliers VALUES (?,?,?)", (sup.id, sup.model_dump_json(), 1))
        conn.execute("UPDATE candidates SET status='approved' WHERE domain=?", (domain,))
        conn.execute("DELETE FROM search_cache WHERE key LIKE ?", (f"{category}|%",))  # next search includes it
    conn.close()
    audit.log(approved_by, "supplier.trusted_added",
              {"supplier_id": sup.id, "domain": domain, "category": category, "candidate_id": candidate_id},
              db_path=db_path)
    return sup


def load_company(company_id: str = "demo") -> Company:
    path = DATA_DIR / "companies" / f"{company_id}.yaml"
    return Company.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


if __name__ == "__main__":
    try:
        n_s, n_p = import_csv()
        print(f"✅ ჩაიტვირთა: {n_s} მაღაზია, {n_p} პროდუქტი → {DB_PATH.name}")
    except ImportError_ as e:
        print("❌ ფაილებში შეცდომებია, არაფერი შეცვლილა:\n" + str(e))
        raise SystemExit(1)
