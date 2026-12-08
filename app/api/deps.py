"""FastAPI 依赖：容器、身份、权限。"""

from __future__ import annotations

from collections.abc import Callable

from fastapi import Depends, Header, Request

from app.constants import CODE_FORBIDDEN, CODE_UNAUTHENTICATED
from app.container import Container
from app.errors import ApiError
from app.security.iam import Principal, TokenError


def get_container(request: Request) -> Container:
    """从应用状态取容器（测试可整体替换）。"""
    return request.app.state.container


def get_principal(
    container: Container = Depends(get_container),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> Principal:
    """解析 Bearer 令牌；缺失或无效一律 401。"""
    if not authorization or not authorization.lower().startswith("bearer "):
        raise ApiError(401, CODE_UNAUTHENTICATED, "缺少访问令牌，请在 Authorization 头中携带 Bearer 令牌")
    token = authorization[7:].strip()
    try:
        return container.verifier.verify(token)
    except TokenError as exc:
        raise ApiError(401, CODE_UNAUTHENTICATED, f"访问令牌无效：{exc}") from exc


def require_permission(permission: str) -> Callable[[Principal], Principal]:
    """生成权限依赖：调用者必须持有指定权限。"""

    def _dependency(principal: Principal = Depends(get_principal)) -> Principal:
        if not principal.has(permission):
            raise ApiError(403, CODE_FORBIDDEN, f"缺少 {permission} 权限，无法调用该接口")
        return principal

    return _dependency
