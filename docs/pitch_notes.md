# Pitch notes — MUST be said to the jury (README "Roadmap" + presentation + video)

## "Can Tamara really buy from different shops?" — Yes, with shop connection
Tamara has 3 layers:
1. **Brain** (works for real today): understands Georgian requests, searches real Georgian shop sites live, compares real prices incl. delivery, chooses and justifies.
2. **Safe & control** (the hardest, most valuable part — exactly what the hackathon asks): mandates & limits, category approval chains, Ed25519-signed Cart Mandate, firewall against prompt injection, audit log + Solana anchoring, refunds.
3. **Hands** (connection to each shop: order + payment). Connected per shop.

Three ways to connect a shop in production:
- **a) Partner API (agent-ready merchant, UCP/MCP):** shop exposes an order endpoint. A business deal, not a technical blocker — like Glovo/Wolt onboarding restaurants: shops join because Tamara brings **corporate buyers**. Many Georgian shops already use TBC/Flitt checkout.
- **b) Invoice flow (normal Georgian B2B):** Tamara sends the order with the company ს/კ, the shop issues an invoice, payment by bank. Needs nothing from the shop.
- **c) Browser automation (RPA):** technically possible but fragile (CAPTCHA, ToS, card SMS/3DS needs a human) — fallback only.

## Why the demo is sandbox
- Real money is **forbidden by hackathon rules** — all teams use sandbox.
- The demo proves the whole system works: search → decision → approvals → safe payment in **Flitt sandbox (TBC's subsidiary, real test environment)** → documents (VAT invoice + waybill) → refund.
- Analogy: a flight simulator — pilot, controls and safety are real; going to production = swap test keys for production keys and connect shops via (a) or (b). Core code stays the same.

## Business roadmap
1. Pilot: 3–5 partner shops (office supplies, hygiene) + 2–3 client companies.
2. Shops without an API join via the invoice flow (b).
3. More companies buying via Tamara → more shops have a reason to connect (network effect).

**Line for the jury:** "The brain and the safety layer are ready; connecting shops is a business step, and we have the plan."
