# Superteam Earn submission — Tamara

> Text for the Solana Track form (Superteam Earn).

**Project name:** Tamara (თამარა): an AI procurement agent that buys and pays by herself

**One-liner:** An AI procurement agent for Georgian companies. It finds the cheapest offers in trusted local shops, pays inside a signed company mandate, and anchors proof of every authorised purchase on Solana Devnet.

## Project description
Office procurement in Georgian SMEs is still manual. Someone checks ten shop websites, compares prices and delivery, asks a manager for approval in a chat, pays with a company card and then chases invoices. AI shopping agents can already find products, but they stop at the payment step, because nobody can prove what the agent was allowed to buy.

Tamara closes that last step safely:
- An employee writes the shopping list in Georgian (no budget needed). Tamara asks only the questions that matter, as buttons.
- She searches the company's **trusted Georgian shops live**. Every recommended product is proven on its own page (price and name), and an open-web search suggests cheaper shops as candidates the company can add.
- She presents the **3 cheapest baskets including delivery**. All totals are computed in deterministic code, never by the LLM.
- **Inside the company mandate she pays by herself** in the Flitt sandbox (a TBC Group company), using a card-on-file token she never sees. Above a limit, or for categories that need it, she stops and the company's own approval chain runs on Telegram or the platform.
- Each shop gets its own order, with a VAT invoice and waybill in rs.ge format (mock). Delivery is confirmed, and failed deliveries are refunded in the sandbox. A dispute evidence package is available for human review.
- An agent firewall checks incoming shop text (prompt injection) and the agent's own actions. Every step goes into a hash-chained audit log.

**Stack:** Gemini function calling (agent) plus a light Gemini model (firewall), an MCP Merchant Gateway (official `mcp` SDK), AP2-style Ed25519 Intent and Cart Mandates, Flitt (TBC Group) sandbox with signed callbacks, FastAPI services, Telegram bot, Streamlit platform, SQLite, and Solana Devnet (`solders` plus the memo program).

## How Solana is used in the agent flow
Solana is the **independent, tamper-evident proof layer** of the agent's authority:
1. **Every authorised purchase is anchored.** After all approvals and a fresh price re-check, the independent control service issues an Ed25519-signed Cart Mandate. Its SHA-256 hash is written to Solana Devnet in a memo transaction (`tamara:<purchase_id>:mandate:<hash>`) before payment. The signature is stored with the purchase and shown as an explorer link on the platform, in Telegram and in the dispute package.
2. **The audit log head is anchored.** The hash of the latest audit-chain entry can be anchored on demand (Platform → 📜 ჟურნალი). If anyone later edits the local database, `verify` shows the broken link and the on-chain hash proves the original.
3. **Disputes use it as evidence.** The dispute package for a human reviewer includes the mandate hash and its Solana transaction, so a shop, bank or auditor can check the agent's authority without trusting our database.

Anchoring never blocks a payment: if Devnet is unreachable, the purchase continues and the failure is logged. Only Devnet test SOL is used, from a locally generated keypair that is never committed.

## Links
- **GitHub:** https://github.com/tsirekidzeeko-arch/tamara-gaia-hackathon
- **Devnet transaction (Cart Mandate anchor of a real demo purchase):** https://explorer.solana.com/tx/29pJjhh7ibyf4xrwQMksJdJPEYW3nkunMTMMthSE85BybGsr91VtC392pRyV41DjzQG18e7dNjUM4ga8YoTE61F7?cluster=devnet
- **Demo video:** https://www.youtube.com/watch?v=qICj6MxsL4k

## Real vs mock
Real: live prices from real Georgian shop websites, the Gemini agent and firewall, Flitt sandbox payments (charge, decline, refund, signed callbacks), Ed25519 mandates, the audit chain, Solana Devnet anchoring, and the Telegram approvals. Mock: placing the order inside each shop's own system, and rs.ge VAT invoices and waybills. No real money, no real card data and no production keys are used.

## Team
- **Eko Tsirekidze (ეკო ცირეკიძე):** Project Manager and Agent Builder.
- **Tata Momtselidze (ტატა მომცელიძე):** Pitch Lead. Business model; prepares and delivers the presentation (problem, solution, risks).
- **Konstantine Tedoradze (კონსტანტინე თედორაძე):** Code review and bug testing.
- **Ia Gogotishvili (ია გოგოტიშვილი):** Finance and accounting. Business model and financial entries.

Built for the GAIA National AI Hackathon 2026 (Georgia).
