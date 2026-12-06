#!/bin/bash
# One command starts Tamara — every component separately:
#   payment service  :8004 (FastAPI, Flitt sandbox + callbacks)
#   control service  :8002 (FastAPI, mandates, approvals, audit)
#   Telegram bot     (agent Tamara + control, talks to payments over HTTP)
#   platform         :8501 (Streamlit, Georgian)
#   MCP Merchant Gateway runs on demand (stdio) whenever Tamara searches.
set -e
cd "$(dirname "$0")"
command -v uv >/dev/null || { echo "❌ uv არ არის დაყენებული: https://docs.astral.sh/uv/"; exit 1; }
[ -f .env ] || { echo "❌ .env ფაილი არ არის — დააკოპირეთ .env.example → .env და შეავსეთ"; exit 1; }
uv sync -q
[ -f data/tamara.db ] || uv run python -m gateway.catalog   # first run: trusted shop list -> database
mkdir -p logs
# a previous Tamara still running (e.g. another Terminal tab)? stop it first, so ports are free
pkill -f "uvicorn (payments|control).api:app --port 800[24]|-m control.telegram_bot|dashboard/app.py --server.port 8501|cloudflared tunnel --no-autoupdate --url http://localhost:(8004|8501)" 2>/dev/null && \
  { echo "♻️ წინა თამარა გავაჩერე, ვრთავ ახალს…"; sleep 2; }
PIDS=()
trap 'kill ${PIDS[@]} 2>/dev/null' EXIT

uv run uvicorn payments.api:app --port 8004 > logs/payments.log 2>&1 & PIDS+=($!)
uv run uvicorn control.api:app --port 8002 > logs/control.log 2>&1 & PIDS+=($!)
export PAYMENTS_URL=http://localhost:8004

rm -f data/payments_public_url.txt
if command -v cloudflared >/dev/null; then                      # public URL for Flitt server callbacks
  cloudflared tunnel --no-autoupdate --url http://localhost:8004 > logs/tunnel_payments.log 2>&1 & PIDS+=($!)
fi
if grep -q "^DASHBOARD_PASSWORD=." .env && command -v cloudflared >/dev/null; then   # platform link only with a password
  cloudflared tunnel --no-autoupdate --url http://localhost:8501 > logs/tunnel.log 2>&1 & PIDS+=($!)
fi
sleep 8
CB=$(grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' logs/tunnel_payments.log 2>/dev/null | head -1)
[ -n "$CB" ] && echo "$CB" > data/payments_public_url.txt && echo "🔔 Flitt callback: $CB/callbacks/flitt"

uv run python -m control.telegram_bot > logs/telegram.log 2>&1 & PIDS+=($!)
echo "🤖 Telegram ბოტი ჩაირთო (ლოგი: logs/telegram.log)"
echo "💳 გადახდის სერვისი: http://localhost:8004/docs   🧭 კონტროლი: http://localhost:8002/docs"
echo "🖥  პლატფორმა: http://localhost:8501"
PUB=$(grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' logs/tunnel.log 2>/dev/null | head -1)
[ -n "$PUB" ] && echo "🌍 საჯარო ლინკი: $PUB"
uv run streamlit run dashboard/app.py --server.port 8501
