"""认证模块：支持 Cloudflare Access RS256 JWT 验签 + 本地口令 Cookie 双模式保护。

安全设计：
- 经 Cloudflare Tunnel 访问时，使用 PyJWT + Cloudflare JWKS 严格验签 `Cf-Access-Jwt-Assertion`（RS256、aud、exp、email）
- 若无 Cloudflare Access 头，回退到内置加盐 PBKDF2-SHA256 口令 + HMAC-SHA256 签名 Cookie（30 天，HttpOnly/SameSite=Lax/Secure）
- 仅直接来自本机 127.0.0.1 / localhost 且无任何反代头的请求免登录直达
- 简单的内存失败限流（10 分钟内失败 ≥10 次暂锁 5 分钟）
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
import urllib.request
from http.cookies import SimpleCookie
from pathlib import Path

AUTH_FILE = Path.home() / ".cloudflared" / "kaogong.auth"
SESSION_COOKIE = "kaogong_session"
SESSION_TTL = 30 * 24 * 3600  # 30 天

CF_TEAM_DOMAIN = "https://white-sun-8a25.cloudflareaccess.com"
CF_ACCESS_AUD = "490ab2c948e3caa4ef7f972a2cbe7fef6a03d1af5a5ad9a9ec99b90485c8b026"
ALLOWED_CF_EMAILS = {"fu603650771@gmail.com"}

_FAIL_BUCKETS: dict[str, list[float]] = {}
_JWKS_CACHE: dict = {"fetched_at": 0.0, "keys": {}}


def _get_cf_public_keys(force: bool = False) -> dict:
    now = time.time()
    if not force and _JWKS_CACHE["keys"] and (now - _JWKS_CACHE["fetched_at"] < 3600):
        return _JWKS_CACHE["keys"]
    try:
        import jwt  # noqa: PLC0415

        url = f"{CF_TEAM_DOMAIN}/cdn-cgi/access/certs"
        with urllib.request.urlopen(url, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        keys = {}
        for jwk in data.get("keys", []):
            kid = jwk.get("kid")
            if kid:
                keys[kid] = jwt.algorithms.RSAAlgorithm.from_jwk(json.dumps(jwk))
        if keys:
            _JWKS_CACHE["keys"] = keys
            _JWKS_CACHE["fetched_at"] = now
        return keys
    except Exception:
        return _JWKS_CACHE["keys"]


def is_cloudflare_access_authenticated(headers) -> bool:
    """严格验证 Cloudflare Access 签发的 RS256 JWT（签名、aud、exp、email）。"""
    token = (headers.get("Cf-Access-Jwt-Assertion") or "").strip()
    if not token:
        return False
    try:
        import jwt  # noqa: PLC0415

        header = jwt.get_unverified_header(token)
        kid = header.get("kid")
        if not kid:
            return False
        keys = _get_cf_public_keys()
        pub = keys.get(kid)
        if not pub:
            keys = _get_cf_public_keys(force=True)
            pub = keys.get(kid)
        if not pub:
            return False
        claims = jwt.decode(
            token,
            key=pub,
            algorithms=["RS256"],
            audience=CF_ACCESS_AUD,
            issuer=CF_TEAM_DOMAIN,
        )
        email = str(claims.get("email") or "").strip().lower()
        return email in ALLOWED_CF_EMAILS
    except Exception:
        return False


def _hash_password(password: str, salt_hex: str) -> str:
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), 120_000)
    return dk.hex()


def ensure_auth_config() -> dict:
    """确保本机存在认证配置；若不存在则生成强随机密码并保存（600 权限）。"""
    if AUTH_FILE.is_file():
        return json.loads(AUTH_FILE.read_text(encoding="utf-8"))
    AUTH_FILE.parent.mkdir(parents=True, exist_ok=True)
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
    """仅当请求直接来自本机 127.0.0.1 且没有任何反代/CF 头时放行。"""
    if headers.get("CF-Connecting-IP") or headers.get("CF-Ray") or headers.get("X-Forwarded-For"):
        return False
    host = (headers.get("Host") or "").split(":")[0].lower()
    return host in ("127.0.0.1", "localhost")
