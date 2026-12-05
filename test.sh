#!/bin/bash
# Run all tests
cd "$(dirname "$0")" && uv run pytest -q "$@"
