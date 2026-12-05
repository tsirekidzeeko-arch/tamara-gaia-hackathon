#!/bin/bash
# Pre-demo warm-up: runs the demo requests from docs/demo.md so search results are cached.
cd "$(dirname "$0")" && uv run python scripts/warmup.py
