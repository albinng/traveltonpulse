from __future__ import annotations
import base64, hashlib, hmac, os, secrets
from . import db

_ALGO = "pbkdf2_sha256"
_ITERS = 240_000
SESSION_DAYS = 30
COOKIE = "tp_session"


def hash_password(pw: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, _ITERS)
    return f"${_ALGO}${_ITERS}${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"


def verify_password(pw: str, stored: str) -> bool:
    try:
        _, algo, iters, salt_b64, dk_b64 = stored.split("$")
        if algo != _ALGO:
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(dk_b64)
        dk = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, int(iters))
        return hmac.compare_digest(dk, expected)
    except Exception:
        return False


def create_session(user_id: int, conn=None) -> str:
    token = secrets.token_urlsafe(32)
    sql = "INSERT INTO sessions (token, user_id, expires_at) VALUES (?, ?, datetime('now', ?))"
    params = (token, user_id, f"+{SESSION_DAYS} days")
    if conn is not None:
        conn.execute(sql, params)
    else:
        db.execute(sql, params)
    return token


def get_user_from_token(token: str | None) -> dict | None:
    if not token:
        return None
    return db.query_one(
        "SELECT u.id, u.email, u.name, u.created_at FROM sessions s"
        " JOIN users u ON u.id = s.user_id"
        " WHERE s.token = ? AND s.expires_at > datetime('now')",
        (token,),
    )


def destroy_session(token: str | None):
    if token:
        db.execute("DELETE FROM sessions WHERE token = ?", (token,))
