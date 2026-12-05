"""AP2-style mandates signed by the independent control service (Ed25519).

The agent never holds payment credentials. The payment service executes a payment ONLY for a
Cart Mandate whose signature verifies with the control service's PUBLIC key and whose amount,
suppliers and basket hash match the order exactly.
"""
from __future__ import annotations

import base64
import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from shared.config import DATA_DIR
from shared.schemas import CartMandate

KEY_PATH = DATA_DIR / "control_ed25519.pem"      # gitignored (*.pem)
PUB_PATH = DATA_DIR / "control_ed25519.pub"


def _private_key(path: Path = KEY_PATH) -> Ed25519PrivateKey:
    if path.exists():
        return serialization.load_pem_private_key(path.read_bytes(), password=None)  # type: ignore
    key = Ed25519PrivateKey.generate()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                       serialization.NoEncryption()))
    path.chmod(0o600)
    PUB_PATH.write_text(public_key_b64(key))
    return key


def public_key_b64(key: Ed25519PrivateKey | None = None) -> str:
    key = key or _private_key()
    raw = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.b64encode(raw).decode()


def canonical(mandate: CartMandate) -> bytes:
    """Everything except the signature, in a fixed order."""
    d = mandate.model_dump(mode="json", exclude={"signature"})
    return json.dumps(d, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


def mandate_hash(mandate: CartMandate) -> str:
    return hashlib.sha256(canonical(mandate) + mandate.signature.encode()).hexdigest()


def issue_cart_mandate(intent_id: str, basket_hash: str, total_gel: float, supplier_ids: list[str],
                       ttl_minutes: int = 30) -> CartMandate:
    now = datetime.now(UTC)
    m = CartMandate(id="CM-" + hashlib.sha1(f"{intent_id}|{basket_hash}|{now.isoformat()}".encode()).hexdigest()[:12],
                    intent_id=intent_id, basket_hash=basket_hash, total_gel=round(total_gel, 2),
                    supplier_ids=sorted(supplier_ids), issued_at=now, expires_at=now + timedelta(minutes=ttl_minutes))
    m.signature = base64.b64encode(_private_key().sign(canonical(m))).decode()
    return m


def verify_cart_mandate(m: CartMandate, public_key: str) -> tuple[bool, str]:
    """(ok, Georgian reason). Used by the payment service with the PUBLIC key only."""
    try:
        Ed25519PublicKey.from_public_bytes(base64.b64decode(public_key)).verify(
            base64.b64decode(m.signature), canonical(m))
    except Exception:
        return False, "მანდატის ხელმოწერა არასწორია"
    if datetime.now(UTC) > m.expires_at:
        return False, "მანდატს ვადა გაუვიდა"
    return True, "ok"
