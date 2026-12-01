# -*- coding: utf-8 -*-
"""Cloudflare Tunnel 图形管理器。

单容器运行：管理面板（Web UI + 后端）与 cloudflared 子进程同容器。
区 2 骨架：登录鉴权、健康检查、静态资源版本戳注入。
"""
import re
import time

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import auth
from .db import init_db

APP_VERSION = "0.1.0-beta.1"
LOGIN_MAX_FAILS = 5
LOGIN_LOCK_SECONDS = 15 * 60
_LOGIN_FAILS: dict[str, tuple[int, float]] = {}

init_db()

app = FastAPI(title="Specus", version=APP_VERSION, docs_url=None, redoc_url=None)

# 静态资源统一走 /assets 前缀（icon / css / js）
app.mount("/assets", StaticFiles(directory="static"), name="assets")


@app.middleware("http")
async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "no-referrer"
    return resp


def _logged_in(request: Request) -> bool:
    return auth.verify_token(request.cookies.get(auth.COOKIE_NAME))


def require_auth(request: Request) -> None:
    if not _logged_in(request):
        raise HTTPException(status_code=401, detail="未登录")


def _session_cookie(response: Response) -> None:
    response.set_cookie(
        auth.COOKIE_NAME,
        auth.make_token(),
        max_age=auth.SESSION_DAYS * 86400,
        httponly=True,
        samesite="lax",
        secure=False,
        path="/",
    )


@app.get("/api/health")
def health():
    return {"status": "ok", "version": APP_VERSION}


@app.get("/api/me")
def me(request: Request):
    return {
        "logged_in": _logged_in(request),
        "auth_enabled": auth.auth_enabled(),
        "version": APP_VERSION,
    }


def _client_ip(request: Request) -> str:
    """经 CDN 时取 CF-Connecting-IP（由其覆盖写入，不可伪造），直连取对端地址。"""
    return request.headers.get("cf-connecting-ip") or (
        request.client.host if request.client else "unknown")


@app.post("/api/login")
def login(request: Request, body: dict):
    if not auth.auth_enabled():
        return {"ok": True, "msg": "未启用密码保护"}
    ip = _client_ip(request)
    now = time.time()
    fails, lock_until = _LOGIN_FAILS.get(ip, (0, 0.0))
    if now < lock_until:
        remain = int((lock_until - now) // 60) + 1
        raise HTTPException(status_code=429, detail=f"密码错误次数过多，请约 {remain} 分钟后再试")
    if not isinstance(body.get("password"), str) or not auth.check_password(body["password"]):
        fails += 1
        if fails >= LOGIN_MAX_FAILS:
            _LOGIN_FAILS[ip] = (0, now + LOGIN_LOCK_SECONDS)
            raise HTTPException(status_code=429, detail="密码错误次数过多，已锁定 15 分钟")
        _LOGIN_FAILS[ip] = (fails, 0.0)
        raise HTTPException(status_code=401, detail="密码错误")
    _LOGIN_FAILS.pop(ip, None)
    resp = JSONResponse({"ok": True})
    _session_cookie(resp)
    return resp


@app.post("/api/logout")
def logout():
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(auth.COOKIE_NAME)
    return resp


# ---------------------------------------------------------------- 静态资源

@app.get("/", response_class=HTMLResponse)
def index():
    """根路由：返回主页面，静态资源版本戳自动跟随 APP_VERSION，
    避免发版后浏览器缓存旧资源导致更新看似未生效。"""
    with open("static/index.html", encoding="utf-8") as f:
        content = f.read()
    content = re.sub(r"\?v=[\w.]+", f"?v={APP_VERSION}", content)
    return HTMLResponse(content, headers={"Cache-Control": "no-cache"})
