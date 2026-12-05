from agent.session import Button, Reply
from control.telegram_bot import allowed_chats, chunks, keyboard


def test_chunks_respect_telegram_limit():
    text = "\n".join("ხაზი " + "ა" * 50 for _ in range(300))
    parts = chunks(text, 1000)
    assert all(len(p) <= 1000 for p in parts) and "".join(p.replace("\n", "") for p in parts) == text.replace("\n", "")


def test_keyboard_two_per_row_and_short_data():
    r = Reply("x", buttons=[[Button(str(i), f"ans:q:{i}") for i in range(5)]])
    kb = keyboard(r).inline_keyboard
    assert [len(row) for row in kb] == [2, 2, 1] and kb[0][0].callback_data == "ans:q:0"
    assert keyboard(Reply("x")) is None


def test_allowlist(monkeypatch):
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "111")
    monkeypatch.setenv("TELEGRAM_ALLOWED_CHAT_IDS", "222, 333,")
    assert allowed_chats() == {"111", "222", "333"}


def _three_options():
    from gateway.optimizer import ItemRequest, basket_ka, build_alternatives, summary_ka
    from tests.test_optimizer import prod, sup
    sups = {"A": sup("A", fee=5, days=1), "B": sup("B", fee=0, days=2), "C": sup("C", fee=3, days=3)}
    offers = [prod("a", "A", 8.6, "ქაღალდი A4 Navigator 80გ 500 ფურცელი", unit="შეკვრა", pack=500,
                   old_price_gel=None),
              prod("b", "B", 9.9, "ქაღალდი A4 Double A 80გ 500 ფურცელი", unit="შეკვრა", pack=500),
              prod("c", "C", 9.5, "ქაღალდი A4 IQ Economy 500 ფურცელი", unit="შეკვრა", pack=500)]
    offers[0].characteristics.update(old_price_gel="10.75", discount_pct="20")
    items = [ItemRequest("A4 ქაღალდი", 10, "შეკვრა", offers)]
    baskets, missing = build_alternatives(items, sups)
    cov = {"A4 ქაღალდი": {"ShopA": "✅ 1 შეთავაზება", "ShopB": "✅ 1", "ShopC": "✅ 1",
                          "ShopD": "⚠️ საიტი არ გაიხსნა"}}
    by_id = {p.id: p for p in offers}
    parts = ([summary_ka(items, cov, sups, missing)] + [basket_ka(b, by_id, sups) for b in baskets]
             + ["🧠 #1 ყველაზე იაფია.\n\nრომელი ვარიანტი ვიყიდო?"])
    return baskets, parts


def test_results_are_separate_messages_with_full_details():
    from control.telegram_bot import messages_for
    baskets, parts = _three_options()
    r = Reply("\n\n".join(parts), parts=parts, kind="alternatives",
              buttons=[[Button(f"✅ ვარიანტი #{b.rank}", f"choose:{b.id}")] for b in baskets])
    msgs = messages_for(r)
    assert len(baskets) == 3 and len(msgs) == 5                   # summary + 3 options + decision
    assert "შემოწმდა 4 სანდო მაღაზია" in msgs[0] and "ShopD" not in msgs[0]      # no skipped-shop noise
    one = msgs[1]
    assert one.startswith("🛒 ვარიანტი #1") and "მიტანის ჩათვლით" in one
    assert "🏪 ShopA — მიტანა: 5.00 ₾, 1 დღე" in one
    assert "• ქაღალდი A4 Navigator 80გ 500 ფურცელი — 10 × 8.60 = 86.00 ₾ 🔥 ფასდაკლება -20%" in one
    assert "🔗 https://a.ge/a" in one
    assert all(m.startswith("🛒 ვარიანტი #") for m in msgs[1:4])


def test_long_option_is_split_never_cut():
    from control.telegram_bot import messages_for
    big = "🛒 ვარიანტი #1\n" + "\n".join(f"   • ნივთი {i}: " + "ა" * 120 + f"\n     🔗 https://x.ge/{i}"
                                          for i in range(80))
    msgs = messages_for(Reply(big, parts=["შეჯამება", big, "ბოლო"], kind="alternatives"))
    assert all(len(m) <= 4096 for m in msgs) and len(msgs) > 3
    joined = "".join(m.replace("\n", "") for m in msgs)
    assert all(f"https://x.ge/{i}" in joined for i in range(80)) and joined.endswith("ბოლო")


def test_platform_button_only_on_alternatives():
    kb = keyboard(Reply("x", kind="alternatives", buttons=[[Button("✅ #1", "choose:B1")]]), "https://t.example")
    assert kb.inline_keyboard[-1][0].url == "https://t.example"
    assert all(b.url is None for row in keyboard(Reply("x", buttons=[[Button("a", "b")]]), "https://t.example")
               .inline_keyboard for b in row)


def test_platform_text_is_full_with_skipped_note_telegram_is_compact():
    from gateway.optimizer import analysis_ka, skipped_note_ka
    baskets, parts = _three_options()
    cov = {"A4 ქაღალდი": {"ShopA": "✅ 1", "ShopD": "⚠️ საიტი არ გაიხსნა"}}
    assert skipped_note_ka(cov) == "📝 შენიშვნა: ვერ შემოწმდა — ShopD (საიტი არ გაიხსნა)"
    assert "₾/ფურცელი" not in parts[1]                                   # Telegram: compact
    from gateway.optimizer import ItemRequest
    from tests.test_optimizer import prod, sup
    items = [ItemRequest("ქაღალდი", 10, "შეკვრა", [prod("a", "A", 8.6, "ქაღალდი A4 500 ფურცელი", unit="შეკვრა")])]
    from gateway.optimizer import build_alternatives
    b, m = build_alternatives(items, {"A": sup("A")})
    text = analysis_ka(items, cov, b, {"A": sup("A")}, m)
    assert "₾/ფურცელი" in text and text.endswith("ShopD (საიტი არ გაიხსნა)")   # platform: full + footnote
