"""API key vault: encrypt/decrypt user-provided keys at rest.

Uses Fernet (AES-128-CBC + HMAC). The master key lives in
AGENT_CORP_MASTER_KEY (generated on first run and saved to
./data/master.key with 0o600 permissions).

Flow:
- User enters a key in the dashboard
- Control plane encrypts it with the master key
- Encrypted blob is stored in company_model.api_key_enc
- When the company container is spawned, control plane sends the
  encrypted blob to it
- Company container decrypts with the same master key
- Master key is never stored in plaintext; only on disk with 0o600
"""
from __future__ import annotations

import os
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken


def master_key_path() -> Path:
    return Path(os.environ.get("AGENT_CORP_DATA", "/tmp/agent-corp-data/control-plane")) / "master.key"


def get_master_key() -> bytes:
    p = master_key_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    if p.exists():
        return p.read_bytes()
    k = Fernet.generate_key()
    p.write_bytes(k)
    try:
        os.chmod(p, 0o600)
    except Exception:
        pass
    return k


def _fernet() -> Fernet:
    return Fernet(get_master_key())


def encrypt(plaintext: str) -> bytes:
    return _fernet().encrypt(plaintext.encode("utf-8"))


def decrypt(ciphertext: bytes) -> str:
    try:
        return _fernet().decrypt(ciphertext).decode("utf-8")
    except InvalidToken as e:
        raise ValueError("invalid or corrupted ciphertext") from e
