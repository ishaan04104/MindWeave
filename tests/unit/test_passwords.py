from __future__ import annotations

from mindweave.backend.auth.passwords import (
    DUMMY_PASSWORD_HASH,
    hash_password,
    needs_rehash,
    verify_password,
)


def test_hash_is_salted_and_verifies() -> None:
    first = hash_password("CorrectHorse9Battery")
    second = hash_password("CorrectHorse9Battery")
    assert first != second  # unique salts
    assert first.startswith("$argon2id$")
    assert "CorrectHorse9Battery" not in first
    assert verify_password("CorrectHorse9Battery", first) is True
    assert verify_password("CorrectHorse9Battery", second) is True


def test_wrong_password_is_rejected() -> None:
    password_hash = hash_password("CorrectHorse9Battery")
    assert verify_password("correcthorse9battery", password_hash) is False
    assert verify_password("", password_hash) is False


def test_malformed_hash_is_rejected_not_raised() -> None:
    assert verify_password("anything", "not-a-valid-argon2-hash") is False
    assert needs_rehash("not-a-valid-argon2-hash") is True


def test_fresh_hash_does_not_need_rehash() -> None:
    assert needs_rehash(hash_password("CorrectHorse9Battery")) is False


def test_dummy_hash_is_valid_argon2() -> None:
    assert DUMMY_PASSWORD_HASH.startswith("$argon2id$")
