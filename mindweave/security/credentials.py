"""Encryption helpers for user-owned provider credentials."""

from __future__ import annotations

import base64
import hashlib

from cryptography.fernet import Fernet

from mindweave.backend.config import Settings


def _fernet(settings: Settings) -> Fernet:
    if settings.credential_encryption_key:
        return Fernet(settings.credential_encryption_key.encode())
    # Development fallback: derive a stable key from the already-required JWT
    # secret. Production should set an independent MINDWEAVE_CREDENTIAL_ENCRYPTION_KEY.
    digest = hashlib.sha256(settings.jwt_secret.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_secret(value: str, settings: Settings) -> str:
    return _fernet(settings).encrypt(value.encode()).decode()


def decrypt_secret(value: str, settings: Settings) -> str:
    return _fernet(settings).decrypt(value.encode()).decode()
