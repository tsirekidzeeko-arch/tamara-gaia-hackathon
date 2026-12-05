"""Solana Devnet anchoring: writes a short proof (mandate hash / audit chain head) into a Memo
transaction. Anyone can verify it in the explorer; test funds only (Devnet)."""
from __future__ import annotations

import base64
import json
from pathlib import Path

import httpx
from solders.hash import Hash
from solders.instruction import AccountMeta, Instruction
from solders.keypair import Keypair
from solders.message import Message
from solders.pubkey import Pubkey
from solders.transaction import Transaction

from shared import config
from shared.config import ROOT

MEMO_PROGRAM = Pubkey.from_string("MemoSq4gqABAXKb96qnH8TysNcWxMyWCqXgDLGmfcHr")


def _rpc(method: str, params: list) -> dict:
    r = httpx.post(config.SOLANA_RPC_URL, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
                   timeout=20)
    r.raise_for_status()
    d = r.json()
    if "error" in d:
        raise RuntimeError(d["error"].get("message", "rpc error"))
    return d["result"]


def keypair() -> Keypair:
    path = Path(config.get("SOLANA_KEYPAIR_PATH", "data/devnet-keypair.json"))
    path = path if path.is_absolute() else ROOT / path
    return Keypair.from_bytes(bytes(json.loads(path.read_text())))


def anchor(memo: str) -> str | None:
    """Send a memo transaction; return its signature (None if Solana is unreachable)."""
    kp = keypair()
    bh = _rpc("getLatestBlockhash", [{"commitment": "confirmed"}])["value"]["blockhash"]
    ix = Instruction(MEMO_PROGRAM, memo.encode()[:500], [AccountMeta(kp.pubkey(), is_signer=True, is_writable=False)])
    msg = Message.new_with_blockhash([ix], kp.pubkey(), Hash.from_string(bh))
    tx = Transaction([kp], msg, Hash.from_string(bh))
    raw = base64.b64encode(bytes(tx)).decode()
    return _rpc("sendTransaction", [raw, {"encoding": "base64", "preflightCommitment": "confirmed"}])


def explorer(sig: str) -> str:
    return f"https://explorer.solana.com/tx/{sig}?cluster=devnet"


def anchor_audit_head(db_path=None) -> str | None:
    from shared import audit
    v = audit.verify(db_path) if db_path else audit.verify()
    if not v.get("ok") or not v.get("count"):
        return None
    return anchor(f"tamara:audit-head:{v['count']}:{v['head']}")
