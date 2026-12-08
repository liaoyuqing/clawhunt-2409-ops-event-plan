"""S2-IAM 桩：HMAC-SHA256 签名的 Bearer 令牌。

生产环境由 S2-IAM 下发令牌、本服务只做验签（对接点见 docs/INTEGRATION.md）；
本实现用标准库 hmac 完成签发与验签，不引入第三方 JWT 依赖，也不把密钥写进代码。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol


class TokenError(Exception):
    """令牌无效（签名错误、过期、受众不符等）。"""


@dataclass(frozen=True, slots=True)
class Principal:
    """调用者身份：由令牌声明解析而来。"""

    user_id: str
    org_id: uuid.UUID
    site_id: uuid.UUID | None
    roles: tuple[str, ...] = ()
    permissions: frozenset[str] = frozenset()
    display_name: str | None = None

    def has(self, permission: str) -> bool:
        return permission in self.permissions

    @property
    def is_site_supervisor(self) -> bool:
        return bool(set(self.roles) & {"site_manager", "site_admin"})


class TokenVerifier(Protocol):
    """验签端口：换成 S2-IAM 的 JWKS 验签实现即可，接口不变。"""

    def verify(self, token: str) -> Principal:
        ...


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def _sign(signing_input: bytes, secret: str) -> bytes:
    return hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()


def issue_token(
    *,
    secret: str,
    user_id: str,
    org_id: uuid.UUID,
    site_id: uuid.UUID | None,
    roles: tuple[str, ...] = (),
    permissions: tuple[str, ...] = (),
    display_name: str | None = None,
    issuer: str = "s2-iam",
    audience: str = "member-space-ops",
    ttl_seconds: int = 3600,
    issued_at: datetime | None = None,
) -> str:
    """签发令牌。仅用于本地联调与测试，生产由 S2-IAM 签发。"""
    now = issued_at or datetime.now(UTC)
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "sub": user_id,
        "org_id": str(org_id),
        "site_id": str(site_id) if site_id else None,
        "roles": list(roles),
        "permissions": list(permissions),
        "name": display_name,
        "iss": issuer,
        "aud": audience,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(seconds=ttl_seconds)).timestamp()),
        "jti": uuid.uuid4().hex,
    }
    segments = [
        _b64url_encode(json.dumps(header, separators=(",", ":"), sort_keys=True).encode("utf-8")),
        _b64url_encode(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")),
    ]
    signing_input = ".".join(segments).encode("ascii")
    signature = _b64url_encode(_sign(signing_input, secret))
    return signing_input.decode("ascii") + "." + signature


@dataclass(frozen=True, slots=True)
class HmacTokenVerifier(TokenVerifier):
    """本地验签实现：HS256 + iss/aud/exp 校验。"""

    secret: str
    issuer: str = "s2-iam"
    audience: str = "member-space-ops"
    leeway_seconds: int = 30

    def verify(self, token: str) -> Principal:
        parts = (token or "").split(".")
        if len(parts) != 3:
            raise TokenError("令牌格式不正确")
        signing_input = (parts[0] + "." + parts[1]).encode("ascii")
        expected = _sign(signing_input, self.secret)
        try:
            provided = _b64url_decode(parts[2])
        except (ValueError, TypeError) as exc:
            raise TokenError("令牌签名不可解析") from exc
        if not hmac.compare_digest(expected, provided):
            raise TokenError("令牌签名校验失败")
        try:
            header = json.loads(_b64url_decode(parts[0]))
            claims = json.loads(_b64url_decode(parts[1]))
        except (ValueError, TypeError) as exc:
            raise TokenError("令牌载荷不可解析") from exc
        if header.get("alg") != "HS256":
            raise TokenError("令牌签名算法不受支持")
        if claims.get("iss") != self.issuer or claims.get("aud") != self.audience:
            raise TokenError("令牌签发方或受众不匹配")
        now = datetime.now(UTC).timestamp()
        exp = float(claims.get("exp", 0))
        if now - self.leeway_seconds > exp:
            raise TokenError("令牌已过期")
        nbf = claims.get("nbf")
        if nbf is not None and now + self.leeway_seconds < float(nbf):
            raise TokenError("令牌尚未生效")
        try:
            org_id = uuid.UUID(str(claims["org_id"]))
            site_raw = claims.get("site_id")
            site_id = uuid.UUID(str(site_raw)) if site_raw else None
            user_id = str(claims["sub"])
        except (KeyError, ValueError, TypeError) as exc:
            raise TokenError("令牌声明缺少必需字段") from exc
        return Principal(
            user_id=user_id,
            org_id=org_id,
            site_id=site_id,
            roles=tuple(claims.get("roles") or ()),
            permissions=frozenset(claims.get("permissions") or ()),
            display_name=claims.get("name"),
        )
