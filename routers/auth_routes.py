import hashlib
import hmac
import os
import time

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel

import config

COOKIE_NAME = "dnr_session"
router = APIRouter(tags=["Auth"])

PUBLIC_PATHS = {"/login", "/api/login", "/api/health", "/favicon.ico"}
LOCAL_ONLY_PATHS = {"/api/crawler/posts"}


def _sign(payload: str) -> str:
    return hmac.new(config.SESSION_SECRET.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()


def make_token(user: str) -> str:
    exp = int(time.time()) + config.SESSION_TTL_SECONDS
    payload = f"{user}|{exp}"
    return f"{payload}|{_sign(payload)}"


def verify_token(token: str) -> bool:
    try:
        user, exp, sig = (token or "").split("|")
        if not hmac.compare_digest(sig, _sign(f"{user}|{exp}")):
            return False
        return user == config.ADMIN_USER and int(exp) > time.time()
    except Exception:
        return False


def check_credentials(user: str, password: str) -> bool:
    pw_hash = hashlib.sha256((password or "").encode("utf-8")).hexdigest()
    return hmac.compare_digest((user or "").strip(), config.ADMIN_USER) and hmac.compare_digest(pw_hash, config.ADMIN_PASSWORD_SHA256)


def _is_local(request: Request) -> bool:
    host = request.client.host if request.client else ""
    fwd = request.headers.get("x-forwarded-for", "")
    return host in ("127.0.0.1", "::1", "localhost") and not fwd


def _has_crawler_token(request: Request) -> bool:
    token = request.headers.get("x-crawler-token", "")
    return bool(token) and hmac.compare_digest(token, config.get_internal_crawler_token())


async def auth_middleware(request: Request, call_next):
    path = request.url.path
    if path in PUBLIC_PATHS:
        return await call_next(request)
    if path in LOCAL_ONLY_PATHS and (_is_local(request) or _has_crawler_token(request)):
        return await call_next(request)
    if verify_token(request.cookies.get(COOKIE_NAME, "")):
        return await call_next(request)
    if path.startswith("/api/"):
        return JSONResponse({"detail": "Chưa đăng nhập"}, status_code=401)
    return RedirectResponse("/login", status_code=303)


@router.get("/login")
def login_page(request: Request):
    if verify_token(request.cookies.get(COOKIE_NAME, "")):
        return RedirectResponse("/", status_code=303)
    return FileResponse(os.path.join(config.BACKEND_DIR, "login.html"))


class LoginIn(BaseModel):
    username: str = ""
    password: str = ""


@router.post("/api/login")
def do_login(request: Request, data: LoginIn):
    if not check_credentials(data.username, data.password):
        return JSONResponse({"detail": "Sai tài khoản hoặc mật khẩu"}, status_code=401)
    resp = JSONResponse({"ok": True})
    secure = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
    resp.set_cookie(
        COOKIE_NAME,
        make_token(config.ADMIN_USER),
        max_age=config.SESSION_TTL_SECONDS,
        httponly=True,
        samesite="lax",
        secure=secure,
    )
    return resp


@router.post("/api/logout")
def do_logout():
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(COOKIE_NAME)
    return resp
