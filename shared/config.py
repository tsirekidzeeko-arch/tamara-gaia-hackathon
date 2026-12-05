"""Settings loaded from .env (never printed or logged)."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
DB_PATH = Path(os.getenv("TAMARA_DB", DATA_DIR / "tamara.db"))


def _load_dotenv(path: Path = ROOT / ".env") -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip())


_load_dotenv()


def get(name: str, default: str | None = None) -> str | None:
    value = os.getenv(name)
    return value if value else default


AGENT_MODEL = get("AGENT_MODEL", "gemini-3.8-flash")
FIREWALL_MODEL = get("FIREWALL_MODEL", "gemini-3.5-flash-lite")
SOLANA_RPC_URL = get("SOLANA_RPC_URL", "https://api.devnet.solana.com")
