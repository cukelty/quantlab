"""认证与用户管理接口。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app.domains.auth import service as auth
from app.domains.auth.service import SESSION_TTL_HOURS

router = APIRouter(prefix="/api/auth", tags=["账户"])


class LoginRequest(BaseModel):
    username: str
    password: str


class UserRequest(BaseModel):
    username: str = Field(..., min_length=2, max_length=32)
    password: str = Field(..., min_length=6)
    role: str = "member"
    display_name: str | None = None


class PasswordRequest(BaseModel):
    password: str = Field(..., min_length=6)


class ProfileRequest(BaseModel):
    display_name: str | None = Field(None, max_length=32)


class ChangePasswordRequest(BaseModel):
    old_password: str
    new_password: str = Field(..., min_length=6)


@router.get("/status", summary="系统是否需要登录（前端启动时判断）")
def status():
    return {"auth_required": auth.auth_required(), "users": auth.count_users()}


@router.post("/login", summary="登录，返回会话 token")
def login(body: LoginRequest, request: Request, response: Response):
    """同一 IP + 用户名每分钟最多 5 次，超了等一会儿。

    pbkdf2 20 万轮本身有成本，但脚本无限重试照样能慢慢猜；
    本机/局域网场景不需要验证码，一个便宜的节流就够。
    """
    key = auth.throttle_key(request.client.host if request.client else "?", body.username)
    wait = auth.check_throttle(key)
    if wait:
        raise HTTPException(429, f"尝试次数过多，请 {wait} 秒后再试")
    try:
        r = auth.login(body.username, body.password)
    except ValueError as e:
        auth.record_failure(key)
        raise HTTPException(401, str(e)) from e
    auth.clear_attempts(key)
    # 会话放 HttpOnly cookie：前端不碰 token，XSS 也就偷不走；
    # 响应体仍返回 token，给脚本/API 客户端用 Bearer。
    response.set_cookie(
        "ql_session", r["token"], max_age=SESSION_TTL_HOURS * 3600,
        httponly=True, samesite="lax", path="/",
        secure=request.url.scheme == "https",
    )
    return r


@router.post("/logout", summary="登出（作废当前会话）")
def logout(request: Request, response: Response, token: str | None = None):
    """作废旧会话。Bearer 和 cookie 可能各是一个 token，两个都作废，避免"登出了还有一条活着"。"""
    header = request.headers.get("authorization", "")
    bearer = header[7:].strip() if header.startswith("Bearer ") else ""
    tokens = {t for t in (token, bearer, request.cookies.get("ql_session")) if t}
    for t in tokens:
        auth.logout(t)
    response.delete_cookie("ql_session", path="/")
    return {"ok": True}


@router.get("/me", summary="当前登录用户")
def me():
    u = auth.current_user()
    if not u:
        return {"authenticated": False}
    return {"authenticated": True, **u, "auth_required": auth.auth_required()}


@router.patch("/me", summary="修改自己的资料（显示名）")
def update_me(body: ProfileRequest):
    u = auth.current_user()
    if not u:
        raise HTTPException(401, "未登录")
    try:
        return {"ok": True, **auth.update_profile(u["id"], body.display_name)}
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.post("/me/password", summary="修改自己的密码（需旧密码）")
def change_my_password(body: ChangePasswordRequest):
    u = auth.current_user()
    if not u:
        raise HTTPException(401, "未登录")
    try:
        auth.change_password(u["id"], body.old_password, body.new_password)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    # 会话全被清掉了，前端需要重新登录
    return {"ok": True, "relogin": True}


@router.get("/users", summary="用户列表（管理员）")
def users():
    if not auth.is_admin():
        raise HTTPException(403, "需要管理员权限")
    return auth.list_users()


@router.post("/users", summary="新建用户（管理员；表为空时任何人可建第一个管理员）")
def create_user(body: UserRequest):
    if auth.count_users() > 0 and not auth.is_admin():
        raise HTTPException(403, "需要管理员权限")
    try:
        return auth.create_user(body.username, body.password, body.role, body.display_name)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.post("/users/{uid}/password", summary="重置密码（管理员）")
def reset_password(uid: str, body: PasswordRequest):
    """只保留管理员语义。

    以前这里允许"本人"调用，且不验旧密码、不清会话：拿到一个已登录会话的人
    可以直接改密码并继续用旧会话，等于绕过了旧密码这道门。
    本人改密码走 /api/auth/me/password（验旧密码 + 吊销全部会话）。
    """
    if not auth.is_admin():
        raise HTTPException(403, "需要管理员权限；修改自己的密码请用 /api/auth/me/password")
    auth.set_password(uid, body.password)
    return {"ok": True}


@router.delete("/users/{uid}", summary="删除用户（管理员）")
def delete_user(uid: str):
    if not auth.is_admin():
        raise HTTPException(403, "需要管理员权限")
    me_ = auth.current_user()
    if me_ and me_["id"] == uid:
        raise HTTPException(400, "不能删除自己")
    auth.delete_user(uid)
    return {"ok": True}
