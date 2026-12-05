"""Tamper-evident audit log: every event stores the hash of the previous one (hash chain).
Changing any old row breaks every hash after it -> `verify()` finds the first broken link.
(The chain head is also anchored on Solana Devnet by the control service.)"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from shared.config import DB_PATH

GENESIS = "0" * 64
SCHEMA = """CREATE TABLE IF NOT EXISTS audit (
    seq INTEGER PRIMARY KEY, ts TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL,
    payload_json TEXT NOT NULL, prev_hash TEXT NOT NULL, hash TEXT NOT NULL, solana_signature TEXT)"""


def _db(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.execute(SCHEMA)
    return conn


def _hash(seq: int, ts: str, actor: str, action: str, payload_json: str, prev: str) -> str:
    return hashlib.sha256(f"{seq}|{ts}|{actor}|{action}|{payload_json}|{prev}".encode()).hexdigest()


def log(actor: str, action: str, payload: dict | None = None, db_path: Path = DB_PATH) -> dict:
    conn = _db(db_path)
    with conn:
        row = conn.execute("SELECT seq, hash FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
        seq, prev = (row[0] + 1, row[1]) if row else (1, GENESIS)
        ts = datetime.now(UTC).isoformat()
        pj = json.dumps(payload or {}, ensure_ascii=False, sort_keys=True, default=str)
        h = _hash(seq, ts, actor, action, pj, prev)
        conn.execute("INSERT INTO audit (seq, ts, actor, action, payload_json, prev_hash, hash) VALUES (?,?,?,?,?,?,?)",
                     (seq, ts, actor, action, pj, prev, h))
    conn.close()
    return {"seq": seq, "ts": ts, "actor": actor, "action": action, "hash": h}


def events(db_path: Path = DB_PATH, limit: int = 500) -> list[dict]:
    conn = _db(db_path)
    conn.row_factory = sqlite3.Row
    rows = [dict(r) for r in conn.execute("SELECT * FROM audit ORDER BY seq DESC LIMIT ?", (limit,))]
    conn.close()
    return rows


def verify(db_path: Path = DB_PATH) -> dict:
    """{'ok': True, 'count': n} or {'ok': False, 'broken_at': seq}."""
    conn = _db(db_path)
    prev, n = GENESIS, 0
    for seq, ts, actor, action, pj, prev_hash, h in conn.execute(
            "SELECT seq, ts, actor, action, payload_json, prev_hash, hash FROM audit ORDER BY seq"):
        if prev_hash != prev or _hash(seq, ts, actor, action, pj, prev_hash) != h:
            conn.close()
            return {"ok": False, "broken_at": seq, "count": n}
        prev, n = h, n + 1
    conn.close()
    return {"ok": True, "count": n, "head": prev}
