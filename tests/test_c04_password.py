"""C0.3 阶段 B：Argon2id 密码哈希测试。"""

from __future__ import annotations

from app.auth.password import hash_password, needs_rehash, verify_password


def test_hash_is_argon2id():
    h = hash_password("correct horse battery staple")
    assert h.startswith("$argon2id$v=19$"), h[:40]


def test_correct_password_verifies():
    h = hash_password("s3cret-password")
    assert verify_password(h, "s3cret-password") is True


def test_wrong_password_is_rejected():
    h = hash_password("s3cret-password")
    assert verify_password(h, "wrong-password") is False


def test_salt_makes_hashes_different():
    h1 = hash_password("same-password")
    h2 = hash_password("same-password")
    assert h1 != h2
    assert verify_password(h1, "same-password") and verify_password(h2, "same-password")


def test_empty_password_rejected():
    try:
        hash_password("")
    except ValueError:
        pass
    else:
        raise AssertionError("空密码不应被接受")


def test_invalid_hash_requires_rehash():
    assert needs_rehash("not-a-hash") is True
