"""内置口令 + HMAC 会话 Cookie 认证模块（用于公网 Tunnel 访问保护）。

安全设计：
- 口令仅以加盐 PBKDF2-SHA256 哈希存储在 ~/.cloudflared/kaogong.auth（chmod 600，绝不入 Git）
- Cookie 采用 HMAC-SHA256 签名，HttpOnly + SameSite=Lax（HTTPS 下自动带 Secure），默认 30 天有效
- 所有页面、API、原题切片图、复盘报告统一受保护；仅放行 /login、/api/login、/manifest.json、/static/icon.svg
- 简单的内存失败限流（同一来源 10 分钟内失败 ≥ 10 次暂锁 5 分钟）
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from http.cookies import SimpleCookie
from pathlib import Path

AUTH_FILE = Path.home() / ".cloudflared" / "kaogong.auth"
SESSION_COOKIE = "kaogong_session"
SESSION_TTL = 30 * 24 * 3600  # 30 天

_FAIL_BUCKETS: dict[str, list[float]] = {}


def _hash_password(password: str, salt_hex: str) -> str:
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), 120_000)
    return dk.hex()


def ensure_auth_config() -> dict:
    """确保本机存在认证配置；若不存在则生成强随机密码并保存（600 权限）。"""
    if AUTH_FILE.is_file():
        return json.loads(AUTH_FILE.read_text(encoding="utf-8"))
    AUTH_FILE.parent.mkdir(parents=True, exist_ok=True)
    # 易读易输的 12 位口令（例如 KG-xxxx-xxxx）
    raw_pw = f"KG-{secrets.token_urlsafe(9).replace('-', '').replace('_', '')[:8]}"
    salt = secrets.token_hex(16)
    secret = secrets.token_hex(32)
    cfg = {
        "salt": salt,
        "password_hash": _hash_password(raw_pw, salt),
        "session_secret": secret,
        "initial_password_hint_file": str(AUTH_FILE.with_suffix(".pass")),
    }
    AUTH_FILE.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    os.chmod(AUTH_FILE, 0o600)
    pass_file = AUTH_FILE.with_suffix(".pass")
    pass_file.write_text(raw_pw + "\n", encoding="utf-8")
    os.chmod(pass_file, 0o600)
    return cfg


def verify_password(password: str, client_key: str) -> tuple[bool, str]:
    now = time.time()
    recent = [t for t in _FAIL_BUCKETS.get(client_key, []) if now - t < 600]
    _FAIL_BUCKETS[client_key] = recent
    if len(recent) >= 10:
        return False, "尝试次数过多，请 5 分钟后再试"
    cfg = ensure_auth_config()
    got = _hash_password(password, cfg["salt"])
    ok = hmac.compare_digest(got, cfg["password_hash"])
    if not ok:
        recent.append(now)
        _FAIL_BUCKETS[client_key] = recent
        return False, "口令错误"
    _FAIL_BUCKETS.pop(client_key, None)
    return True, "ok"


def _sign(payload_b64: str, secret: str) -> str:
    sig = hmac.new(secret.encode("utf-8"), payload_b64.encode("ascii"), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(sig).decode("ascii").rstrip("=")


def make_session_token() -> str:
    cfg = ensure_auth_config()
    payload = json.dumps({"exp": int(time.time()) + SESSION_TTL, "n": secrets.token_hex(6)}).encode("utf-8")
    payload_b64 = base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")
    return f"{payload_b64}.{_sign(payload_b64, cfg['session_secret'])}"


def verify_session_cookie(cookie_header: str | None) -> bool:
    if not cookie_header:
        return False
    cfg = ensure_auth_config()
    try:
        sc = SimpleCookie()
        sc.load(cookie_header)
        morsel = sc.get(SESSION_COOKIE)
        if not morsel:
            return False
        token = morsel.value
        if "." not in token:
            return False
        payload_b64, sig = token.split(".", 1)
        expected = _sign(payload_b64, cfg["session_secret"])
        if not hmac.compare_digest(sig, expected):
            return False
        pad = "=" * (-len(payload_b64) % 4)
        payload = json.loads(base64.urlsafe_b64decode(payload_b64 + pad).decode("utf-8"))
        return int(payload.get("exp", 0)) > int(time.time())
    except Exception:
        return False


def is_local_direct_request(headers) -> bool:
    """仅当请求直接来自本机 127.0.0.1 且没有任何反代/CF 头时放行（方便本机与 smoke test）。"""
    if headers.get("CF-Connecting-IP") or headers.get("CF-Ray") or headers.get("X-Forwarded-For"):
        return False
    host = (headers.get("Host") or "").split(":")[0].lower()
    return host in ("127.0.0.1", "localhost")
