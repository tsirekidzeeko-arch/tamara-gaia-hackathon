from pathlib import Path

import pytest

from gateway.catalog import ImportError_, get_products, get_suppliers, import_csv, load_company
from shared.schemas import Category


FIX = Path(__file__).parent / "fixtures"


@pytest.fixture()
def db(tmp_path: Path) -> Path:
    path = tmp_path / "t.db"
    import_csv(FIX / "suppliers.csv", FIX / "catalog.csv", db_path=path)
    return path


def test_import_counts(db):
    assert len(get_suppliers(db)) == 6
    assert len(get_products(db)) >= 20


def test_every_category_has_products(db):
    cats = {p.category for p in get_products(db)}
    assert cats == set(Category)


def test_demo_items_have_several_offers(db):
    # optimizer needs a real choice for the happy-path nomenclature
    titles = [p.title_ka for p in get_products(db)]
    for word in ["A4", "ყავა", "ტუალეტის ქაღალდი", "ცოცხი", "მონიტორი", "სკამი"]:
        assert sum(word in t for t in titles) >= 2, word


def test_injection_test_products_present(db):
    ids = {p.id for p in get_products(db)}
    assert {"TEST-INJ-001", "TEST-INJ-002"} <= ids


def test_free_delivery_threshold(db):
    goodwill = next(s for s in get_suppliers(db) if s.id == "S01")
    assert goodwill.delivery_fee_for(50) == 5
    assert goodwill.delivery_fee_for(150) == 0


def test_bad_csv_is_rejected_with_georgian_message(tmp_path):
    bad = tmp_path / "catalog.csv"
    bad.write_text(
        "product_id,supplier_id,title_ka,category,brand,size,unit,pack_qty,price_gel,vat_included,in_stock,url,snapshot_date,notes\n"
        "X1,S99,ტესტი,office,,,ცალი,1,abc,yes,yes,https://x,2026-12-05,\n",
        encoding="utf-8",
    )
    with pytest.raises(ImportError_) as e:
        import_csv(FIX / "suppliers.csv", bad, db_path=tmp_path / "t.db")
    assert "ხაზი 2" in str(e.value)


def test_demo_company_approval_chains():
    c = load_company("demo")
    assert c.chain_for(Category.hygiene) == []
    assert len(c.chain_for(Category.office)) == 1
    assert [s.role for s in c.chain_for(Category.electronics)] == ["manager", "finance"]
    assert c.small_difference_pct == 5


def test_real_trusted_list_imports(tmp_path):
    """data/suppliers.csv = the team's real trusted list (from Excel)."""
    n_s, _ = import_csv(db_path=tmp_path / "real.db")
    sups = get_suppliers(tmp_path / "real.db")
    assert n_s >= 20 and all(s.trusted for s in sups)
    covered = {c for s in sups for c in s.categories}
    assert {Category.food, Category.hygiene, Category.household, Category.office, Category.furniture} <= covered
