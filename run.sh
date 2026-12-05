#!/bin/bash
# One command starts Tamara: Telegram bot (agent + control + payments) and the Georgian platform.
# MCP Merchant Gateway runs on demand (stdio) whenever Tamara searches.
set -e
cd "$(dirname "$0")"
command -v uv >/dev/null || { echo "❌ uv არ არის დაყენებული: https://docs.astral.sh/uv/"; exit 1; }
[ -f .env ] || { echo "❌ .env ფაილი არ არის — დააკოპირეთ .env.example → .env და შეავსეთ"; exit 1; }
uv sync -q
[ -f data/tamara.db ] || uv run python -m gateway.catalog   # first run: trusted shop list -> database
mkdir -p logs
uv run python -m control.telegram_bot > logs/telegram.log 2>&1 &
BOT=$!
trap 'kill $BOT 2>/dev/null' EXIT
echo "🤖 Telegram ბოტი ჩაირთო (ლოგი: logs/telegram.log)"
echo "🖥  პლატფორმა: http://localhost:8501"
uv run streamlit run dashboard/app.py --server.port 8501
