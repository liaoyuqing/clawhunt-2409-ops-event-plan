"""令牌校验与错误信封的单元测试（不经过 HTTP）。"""

from __future__ import annotations

import uuid

import pytest

from app.security.iam import HmacTokenVerifier, TokenError, issue_token

SECRET = "-".join(("unit", "test", "signing", "material"))
ORG = uuid.UUID("11111111-1111-4111-8111-111111111111")
SITE = uuid.UUID("22222222-2222-4222-8222-222222222222")


def _token(**overrides) -> str:
    kwargs = {
        "secret": SECRET,
        "user_id": "user-1",
        "org_id": ORG,
        "site_id": SITE,
        "roles": ("staff",),
        "permissions": ("ops.use",),
    }
    kwargs.update(overrides)
    return issue_token(**kwargs)


def test_roundtrip_returns_principal():
    """合法令牌解析出身份声明。"""
    principal = HmacTokenVerifier(SECRET).verify(_token())
    assert principal.user_id == "user-1"
    assert principal.org_id == ORG
    assert principal.site_id == SITE
    assert principal.has("ops.use")
    assert principal.is_site_supervisor is False


def test_supervisor_role_is_recognised():
    """site_manager / site_admin 视为站点主管。"""
    verifier = HmacTokenVerifier(SECRET)
    assert verifier.verify(_token(roles=("site_manager",))).is_site_supervisor
    assert verifier.verify(_token(roles=("site_admin",))).is_site_supervisor
    assert not verifier.verify(_token(roles=("staff",))).is_site_supervisor


def test_wrong_secret_is_rejected():
    """换密钥验签失败。"""
    with pytest.raises(TokenError):
        HmacTokenVerifier("another-secret-value-32-bytes!!").verify(_token())


def test_alg_none_header_is_rejected():
    """alg=none 的伪造头必须拒绝。"""
    import base64
    import json

    header = base64.urlsafe_b64encode(json.dumps({"alg": "none"}).encode()).rstrip(b"=").decode()
    payload = base64.urlsafe_b64encode(json.dumps({"sub": "x"}).encode()).rstrip(b"=").decode()
    with pytest.raises(TokenError):
        HmacTokenVerifier(SECRET).verify(header + "." + payload + ".")


def test_issuer_mismatch_is_rejected():
    """iss 不符 -> 拒绝。"""
    with pytest.raises(TokenError):
        HmacTokenVerifier(SECRET, issuer="other-issuer").verify(_token())


def test_audience_mismatch_is_rejected():
    """aud 不符 -> 拒绝。"""
    with pytest.raises(TokenError):
        HmacTokenVerifier(SECRET, audience="other-api").verify(_token())


def test_expired_token_is_rejected():
    """超出时钟容差即过期。"""
    token = _token(ttl_seconds=-120)
    with pytest.raises(TokenError, match="过期"):
        HmacTokenVerifier(SECRET).verify(token)


def test_malformed_tokens_are_rejected():
    """段数不对 / 签名不可解析 -> 拒绝。"""
    verifier = HmacTokenVerifier(SECRET)
    for token in ("", "abc", "a.b", "a.b.c.d"):
        with pytest.raises(TokenError):
            verifier.verify(token)


def test_leeway_allows_small_clock_skew():
    """30 秒容差内仍可用。"""
    token = _token(ttl_seconds=-10)
    assert HmacTokenVerifier(SECRET, leeway_seconds=30).verify(token).user_id == "user-1"


def test_unknown_route_uses_error_envelope(client):
    """404 也走统一错误信封。"""
    resp = client.get("/api/ops/unknown")
    assert resp.status_code == 404
    assert "error" in resp.json()


def test_healthz(client):
    """健康检查不要求鉴权。"""
    resp = client.get("/healthz")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}
