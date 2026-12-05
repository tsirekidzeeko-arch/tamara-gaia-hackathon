#!/bin/bash
# Usage: copy a key to the clipboard, then run: ./scripts/set_key.sh NAME
# Writes NAME=<clipboard> into .env without ever printing the value.
set -e
cd "$(dirname "$0")/.."
NAME="$1"
VAL="$(pbpaste | tr -d '[:space:]')"
[ -z "$NAME" ] && { echo "მიუთითეთ სახელი, მაგ. GEMINI_API_KEY"; exit 1; }
[ -z "$VAL" ] && { echo "ბუფერი ცარიელია — ჯერ დააკოპირეთ გასაღები"; exit 1; }
[ -f .env ] || cp .env.example .env
python3 - "$NAME" "$VAL" <<'PY'
import sys
name, val = sys.argv[1], sys.argv[2]
lines = open(".env").read().splitlines()
done = False
for i, l in enumerate(lines):
    if l.split("=", 1)[0] == name:
        lines[i] = f"{name}={val}"; done = True
if not done:
    lines.append(f"{name}={val}")
open(".env", "w").write("\n".join(lines) + "\n")
PY
echo "✅ $NAME ჩაიწერა .env-ში (${#VAL} სიმბოლო)"
