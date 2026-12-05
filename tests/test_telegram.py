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
