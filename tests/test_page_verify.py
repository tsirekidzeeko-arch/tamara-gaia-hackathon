"""Every recommended product must be proven on its OWN page (price + title), else it is dropped."""
from gateway.browser_check import PageData
from gateway.live_search import verify_product_pages
from shared.schemas import Category, Product
from datetime import date


def prod(pid, url, price, title):
    return Product(id=pid, supplier_id="S1", title_ka=title, category=Category.food, unit="ცალი",
                   price_gel=price, url=url, snapshot_date=date.today())


def test_verify_product_pages():
    good = prod("a", "https://s/a", 12.5, "ყავა Lavazza Oro 250 გრ")
    wrong_price = prod("b", "https://s/b", 9.9, "ყავა Jacobs 250 გრ")
    listing = prod("c", "https://s/c", 5.0, "ჩაი Greenfield 25 ცალი")
    pages = {"https://s/a": PageData(url="https://s/a", ok=True, text="ყავა Lavazza Oro 250 გრ ფასი 12.50 ₾",
                                     og_image="https://s/a.jpg"),
             "https://s/b": PageData(url="https://s/b", ok=True, text="ყავა Jacobs 250 გრ 11.20 ₾"),
             "https://s/c": PageData(url="https://s/c", ok=True, text="კატეგორია: ჩაი · 5.00 ₾ Ahmad")}
    r = verify_product_pages([good, wrong_price, listing], reader=lambda urls: [pages[u] for u in urls])
    assert r["a"] == (True, "https://s/a.jpg") and not r["b"][0] and not r["c"][0]
