"""Sustainability (UN Global Compact principles 7-9: environment) — deterministic, in code.

1. Eco labels: found only in the product's OWN name/characteristics (no guessing, no site-wide text):
   recycled, FSC / PEFC (responsible forestry), EU Ecolabel, Blue Angel, Nordic Swan, organic/bio,
   biodegradable / compostable, refill. Keyword "ეკონომ" (economy) is NOT an eco label.
2. Delivery CO2: an ESTIMATE per shop delivery (fewer shops = fewer van trips).
   Assumption: ~10 km urban van trip x ~0.25 kg CO2/km ≈ 2.5 kg per delivery. Shown as "~", never as fact.
Price stays decisive (CLAUDE.md): eco only wins on equal price if the company turns that on,
otherwise it is a note ("🌱 X% more expensive but recycled").
"""
from __future__ import annotations

import re

from shared.schemas import Product

CO2_PER_DELIVERY_KG = 2.5

ECO_LABELS: list[tuple[str, str]] = [
    (r"recycl|გადამუშავებ|რეციკლ", "გადამუშავებული"),
    (r"\bFSC\b", "FSC (პასუხისმგებლიანი ტყე)"),
    (r"\bPEFC\b", "PEFC (პასუხისმგებლიანი ტყე)"),
    (r"eu\s*eco\s*-?label|ეკოლეიბლ|ეკო-?ნიშან", "EU Ecolabel"),
    (r"blue\s*angel|blauer\s*engel", "Blue Angel"),
    (r"nordic\s*swan", "Nordic Swan"),
    (r"\borganic\b|ორგანულ|\bbio\b|ბიო(?!ლოგ)", "ორგანული / ბიო"),
    (r"biodegrad|ბიოდეგრად|compostab|კომპოსტ", "ბიოდეგრადირებადი"),
    (r"ეკოლოგიურად\s+სუფთა|eco-?friendly", "ეკოლოგიური"),
    (r"\brefill\b|შესავსები", "შესავსები (ნაკლები შეფუთვა)"),
]
_SKIP_KEYS = {"image_url", "url", "page_verified", "old_price", "firewall_note"}


def eco_labels(p: Product) -> list[str]:
    text = " ".join([p.title_ka] + [str(v) for k, v in p.characteristics.items() if k not in _SKIP_KEYS])
    return list(dict.fromkeys(label for rx, label in ECO_LABELS if re.search(rx, text, re.I)))


def delivery_co2_kg(deliveries: int) -> float:
    return round(deliveries * CO2_PER_DELIVERY_KG, 1)
