import jwt
import pytest

from app.security import create_token, decode_token, hash_password, verify_password


def test_password_roundtrip():
    hashed = hash_password("secret123")
    assert hashed != "secret123"
    assert verify_password("secret123", hashed)
    assert not verify_password("wrong", hashed)


def test_token_roundtrip():
    assert decode_token(create_token(42)) == (42, 0)
    assert decode_token(create_token(42, 3)) == (42, 3)


def test_bad_token_rejected():
    with pytest.raises(jwt.PyJWTError):
        decode_token("not-a-token")
