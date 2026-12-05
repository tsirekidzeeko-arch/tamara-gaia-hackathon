"""Pre-demo warm-up: run the exact demo requests from docs/demo.md through Tamara up to the
3 alternatives (never chooses, never pays), so live search results are cached for 6 hours.

Every clarifying question is answered with "✨ სტანდარტით" (company standard), else "არ აქვს მნიშვნელობა".
On stage, answer the same way and Tamara reads from the cache (seconds instead of minutes).
Run:  ./warmup.sh      (about 2-5 minutes; needs internet and GEMINI_API_KEY)
"""
from __future__ import annotations

import logging
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent import session as store  # noqa: E402
from agent.session import ANY, MANUAL, STANDARD, Session  # noqa: E402
from agent.tamara import Tamara  # noqa: E402


def demo_requests() -> list[str]:
    text = (ROOT / "docs" / "demo.md").read_text(encoding="utf-8")
    return list(dict.fromkeys(re.findall(r"მოთხოვნა\)?:\s*`([^`]+)`", text)))


def pick(options: list[str]) -> int:
    for want in (STANDARD, ANY):
        if want in options:
            return options.index(want)
    return next((i for i, o in enumerate(options) if o != MANUAL), 0)


def warm(t: Tamara, request: str) -> None:
    start = time.time()
    s = Session(channel="dashboard", requester="warm-up")
    replies = t.handle_text(s, request)
    for _ in range(4):                                   # answer clarification rounds
        if s.state != "clarifying" or not s.open_questions():
            break
        for q in list(s.open_questions()):
            replies = t.handle_button(s, f"ans:{q.id}:{pick(q.options)}") or replies
    store.save(s, db_path=t.db_path)
    took = time.time() - start
    if s.baskets:
        tops = ", ".join(f"#{b.rank} {b.total_gel:.2f} ₾" for b in s.baskets)
        print(f"✅ {request}  →  {tops}  ({took:.0f} წმ)")
    else:
        last = replies[-1].text[:160].replace("\n", " ") if replies else "—"
        print(f"⚠️ {request}  →  ვარიანტები ვერ შედგა ({took:.0f} წმ): {last}")


if __name__ == "__main__":
    for name in ("httpx", "google_genai", "google_genai.models", "google_genai._api_client"):
        logging.getLogger(name).setLevel(logging.ERROR)
    reqs = demo_requests()
    print(f"🔥 დემოს გათბობა: {len(reqs)} მოთხოვნა docs/demo.md-დან (ყიდვა და გადახდა არ ხდება)")
    t = Tamara()
    for r in reqs:
        try:
            warm(t, r)
        except Exception as e:                       # one failure must not stop the others
            print(f"❌ {r}: {type(e).__name__}: {e}")
    print("მზადაა. შედეგები ქეშშია 6 საათი. სცენაზე კითხვებს უპასუხეთ „✨ სტანდარტით“.")
