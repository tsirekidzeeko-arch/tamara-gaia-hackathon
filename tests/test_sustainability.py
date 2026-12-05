"""Sustainability: eco labels only from the product itself; price stays decisive; CO2 is an estimate."""
from gateway.optimizer import ItemRequest, analysis_ka, build_alternatives
from shared.sustainability import delivery_co2_kg, eco_labels
from tests.test_optimizer import prod, sup


def test_eco_labels_detected_and_economy_is_not_eco():
    assert "გადამუშავებული" in eco_labels(prod("1", "A", 1, "A4 ქაღალდი 100% გადამუშავებული"))
    assert any("FSC" in l for l in eco_labels(prod("2", "A", 1, "Navigator A4 80g FSC")))
    assert eco_labels(prod("3", "A", 1, "ეკონომ პაკეტი A4 ქაღალდი")) == []
    assert eco_labels(prod("4", "A", 1, "ბიოლოგიის რვეული")) == []
    assert delivery_co2_kg(2) == 5.0


def test_price_decides_eco_wins_only_ties_and_is_noted():
    sups = {"A": sup("A", fee=0), "B": sup("B", fee=0)}
    cheap = prod("a1", "A", 20, "A4 ქაღალდი")
    green = prod("b1", "B", 20.5, "A4 ქაღალდი გადამუშავებული")
    b, _ = build_alternatives([ItemRequest("ქაღალდი", 1, "ცალი", [cheap, green])], sups, 5, prefer_sustainable=True)
    assert b[0].lines[0].product_id == "a1"                        # cheaper wins even with the eco option on
    assert "🌱 მდგრადი არჩევანი" in b[0].note_ka and b[1].eco == {"b1": "გადამუშავებული"}
    assert b[0].co2_kg == 2.5
    tie = prod("b2", "B", 20, "A4 ქაღალდი FSC")
    b, _ = build_alternatives([ItemRequest("ქაღალდი", 1, "ცალი", [cheap, tie])], sups, 5, prefer_sustainable=True)
    assert b[0].lines[0].product_id == "b2"                        # equal price -> eco-labelled first
    text = analysis_ka([ItemRequest("ქაღალდი", 1, "ცალი", [cheap, tie])], {}, b, sups, [])
    assert "🌱" in text and "კგ CO₂" in text
