# -*- coding: utf-8 -*-
"""Cloudflare Tunnel 图形管理器。

单容器运行：管理面板（Web UI + 后端）与 cloudflared 子进程同容器。
API 分组：登录鉴权、凭据、隧道、路由、连接器、日志、设置。
环境变量 SPECUS_FAKE_CF=1 时注入假 CF 传输层（测试与演示用，不外发请求）。
"""
import os
import re
import time
import traceback

from fastapi import FastAPI, File, HTTPException, Request, Response, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import auth, backup, cloudflared, secrets as creds
from .cfapi import CFAPIError, get_client
from .db import init_db, get_setting, set_setting, db

APP_VERSION = "1.2.0-beta.1"
LOGIN_MAX_FAILS = 5            # 单 IP 连续失败上限
LOGIN_GLOBAL_MAX = 20         # 全局失败上限（跨 IP 汇总，防分布式撞库换 IP 绕单点限速）
LOGIN_LOCK_SECONDS = 15 * 60
_LOGIN_FAILS: dict[str, tuple[int, float]] = {}
_LOGIN_GLOBAL: list = [0, 0.0]  # [全局失败数, 全局锁定截止时间]

init_db()

app = FastAPI(title="Specus", version=APP_VERSION, docs_url=None, redoc_url=None)

# 静态资源统一走 /assets 前缀（icon / css / js）
app.mount("/assets", StaticFiles(directory="static"), name="assets")

FAKE_CF = os.environ.get("SPECUS_FAKE_CF") == "1"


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
    if not auth.auth_enabled():
        return  # 免密模式：未设置密码视为公开面板，直接放行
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


def _client_ip(request: Request) -> str:
    """经 CDN 时取 CF-Connecting-IP（由其覆盖写入，不可伪造），直连取对端地址。"""
    return request.headers.get("cf-connecting-ip") or (
        request.client.host if request.client else "unknown")


@app.post("/api/login")
def login(request: Request, body: dict):
    """登录。限速语义：锁只拦错误尝试，正确密码始终放行并清除锁定，
    避免攻击者故意触发全局锁把合法用户锁在门外；锁定期内的错误尝试
    会滚动延长锁定时间，撞库速率不受影响。"""
    if not auth.auth_enabled():
        # 免密模式：直接下发会话，前端登录一次即进入面板（与 require_auth 放行一致）
        resp = JSONResponse({"ok": True, "msg": "未启用密码保护"})
        _session_cookie(resp)
        return resp
    ip = _client_ip(request)
    now = time.time()
    pwd_ok = isinstance(body.get("password"), str) and auth.check_password(body["password"])

    def _ok():
        _LOGIN_FAILS.pop(ip, None)
        _LOGIN_GLOBAL[0] = 0
        _LOGIN_GLOBAL[1] = 0.0
        resp = JSONResponse({"ok": True})
        _session_cookie(resp)
        return resp

    # 全局锁定期
    if now < _LOGIN_GLOBAL[1]:
        if pwd_ok:
            return _ok()
        _LOGIN_GLOBAL[1] = now + LOGIN_LOCK_SECONDS   # 错误尝试滚动延长
        _LOGIN_FAILS.clear()
        raise HTTPException(status_code=429,
                            detail="密码错误次数过多，已全局锁定 15 分钟")
    # 单 IP 锁定期
    fails, lock_until = _LOGIN_FAILS.get(ip, (0, 0.0))
    if now < lock_until:
        if pwd_ok:
            return _ok()
        _LOGIN_FAILS[ip] = (0, now + LOGIN_LOCK_SECONDS)  # 错误尝试滚动延长
        raise HTTPException(status_code=429,
                            detail="密码错误次数过多，已锁定 15 分钟")
    if not pwd_ok:
        fails += 1
        _LOGIN_GLOBAL[0] += 1
        if _LOGIN_GLOBAL[0] >= LOGIN_GLOBAL_MAX:
            _LOGIN_GLOBAL[0] = 0
            _LOGIN_GLOBAL[1] = now + LOGIN_LOCK_SECONDS
            _LOGIN_FAILS.clear()
            raise HTTPException(status_code=429,
                                detail="密码错误次数过多，已全局锁定 15 分钟")
        if fails >= LOGIN_MAX_FAILS:
            _LOGIN_FAILS[ip] = (0, now + LOGIN_LOCK_SECONDS)
            raise HTTPException(status_code=429, detail="密码错误次数过多，已锁定 15 分钟")
        _LOGIN_FAILS[ip] = (fails, 0.0)
        raise HTTPException(status_code=401, detail="密码错误")
    return _ok()


@app.post("/api/logout")
def logout():
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(auth.COOKIE_NAME)
    return resp


@app.get("/api/auth-password")
def auth_password_get(request: Request):
    """登录密码状态（设置页「登录密码」卡片用）。"""
    require_auth(request)
    return {
        "enabled": auth.auth_enabled(),
        "source": auth.password_source(),
        "reset_pending": auth._reset_flag(),
    }


@app.put("/api/auth-password")
def auth_password_put(request: Request, body: dict):
    """面板内修改登录密码：哈希落库并递增会话纪元。

    纪元 +1 后所有旧令牌验签失效；响应用新纪元给当前设备签发新 Cookie，无缝续登。
    注意：不得轮换 secret.key——凭据加密与其同源，轮换会导致已存凭据永久解不开。
    """
    require_auth(request)
    pw = body.get("password")
    if not isinstance(pw, str) or not 6 <= len(pw) <= 128:
        raise HTTPException(status_code=400, detail="密码长度需在 6 到 128 位之间")
    auth.set_password_hash(pw)
    auth.bump_session_epoch()
    resp = JSONResponse({"ok": True})
    _session_cookie(resp)
    return resp


@app.get("/api/health")
def health():
    return {"status": "ok", "version": APP_VERSION}


@app.get("/api/me")
def me(request: Request):
    enabled = auth.auth_enabled()
    return {
        # 免密模式视为已登录：前端启动检查据此直接进入面板，不留死锁
        "logged_in": True if not enabled else _logged_in(request),
        "auth_enabled": enabled,
        "version": APP_VERSION,
    }


# ---------------------------------------------------------------- 凭据

def _load_credential(conn) -> tuple[str, str]:
    """读凭据表，返回 (account_id, 明文 token)。未配置时抛 HTTP 400。"""
    row = conn.execute(
        "SELECT enc_value FROM credentials WHERE kind='cf_token'").fetchone()
    if not row:
        raise HTTPException(status_code=400, detail="尚未配置 Cloudflare 凭据")
    account_id = get_setting(conn, "account_id", "")
    return account_id, creds.decrypt(row["enc_value"])


def _client():
    """构造 CF 客户端。任何读取/解密异常都转可读报错：
    此处在 _cf_call 保护圈之外，漏保护会让隧道页只见笼统「请求失败」。"""
    try:
        with db() as conn:
            account_id, token = _load_credential(conn)
        return account_id, get_client(token, fake=FAKE_CF)
    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=400,
                            detail=f"请求异常（{type(e).__name__}）：{e}") from None


def _cf_call(fn, *args, **kwargs):
    """统一包装 CF API 错误为 400（detail 可直接展示）。

    未知异常也转可读报错透出（避免前端只见笼统「请求失败」），
    同时把完整堆栈打进容器日志（docker logs 可查）。"""
    try:
        return fn(*args, **kwargs)
    except CFAPIError as e:
        raise HTTPException(status_code=400, detail=e.detail) from None
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=400,
                            detail=f"请求异常（{type(e).__name__}）：{e}") from None


@app.get("/api/credentials")
def credentials_get(request: Request):
    require_auth(request)
    with db() as conn:
        row = conn.execute(
            "SELECT enc_value, updated_at FROM credentials WHERE kind='cf_token'"
        ).fetchone()
        account_id = get_setting(conn, "account_id", "")
    if not row:
        return {"configured": False}
    tail = ""
    try:
        token = creds.decrypt(row["enc_value"])
        tail = token[-4:] if len(token) > 4 else ""
    except ValueError as e:
        return {"configured": True, "account_id": account_id, "error": str(e)}
    return {"configured": True, "account_id": account_id,
            "token_tail": tail, "updated_at": row["updated_at"]}


@app.post("/api/credentials")
def credentials_set(request: Request, body: dict):
    """保存凭据：先调 verify 与账号列表确认 Token 可用，再加密落库。"""
    require_auth(request)
    account_id = (body.get("account_id") or "").strip()
    token = (body.get("token") or "").strip()
    if not account_id or not token:
        raise HTTPException(status_code=400, detail="Account ID 与 API Token 均必填")
    client = get_client(token, fake=FAKE_CF)
    verify = _cf_call(client.verify_token)
    accounts = _cf_call(client.list_accounts)
    if account_id not in {a["id"] for a in accounts}:
        visible = "、".join(f"{a.get('name', '')}({a['id']})" for a in accounts)
        raise HTTPException(
            status_code=400,
            detail="该 Token 关联的账号里没有这个 Account ID，请检查后重填。"
                   f"Token 当前可见的帐户：{visible or '（空，可能令牌刚创建尚未生效）'}")
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ")
    with db() as conn:
        set_setting(conn, "account_id", account_id)
        conn.execute(
            "INSERT INTO credentials(kind, enc_value, created_at, updated_at) "
            "VALUES ('cf_token', ?, ?, ?) "
            "ON CONFLICT(kind) DO UPDATE SET enc_value=excluded.enc_value, "
            "updated_at=excluded.updated_at",
            (creds.encrypt(token), now, now),
        )
    return {"ok": True, "verify": verify.get("status"),
            "account": next((a["name"] for a in accounts if a["id"] == account_id), "")}


@app.delete("/api/credentials")
def credentials_delete(request: Request):
    require_auth(request)
    with db() as conn:
        conn.execute("DELETE FROM credentials WHERE kind='cf_token'")
    return {"ok": True}


# ---------------------------------------------------------------- 隧道

def _remote_source(t: dict) -> str:
    """隧道配置来源：Cloudflare 对「本地配置」隧道会把 remote_config
    返回为布尔 false 而非字典（真机实测），字段结构不可信，逐层防御。"""
    rc = t.get("remote_config")
    if not isinstance(rc, dict):
        return "local"
    cfg = rc.get("config")
    if not isinstance(cfg, dict):
        return "local"
    return cfg.get("source") or "local"


@app.get("/api/tunnels")
def tunnels_list(request: Request):
    require_auth(request)
    account_id, client = _client()
    tunnels = _cf_call(client.list_tunnels, account_id)
    with db() as conn:
        states = {r["tunnel_id"]: dict(r) for r in
                  conn.execute("SELECT * FROM connector_state").fetchall()}
        route_counts = {r["tunnel_id"]: r["n"] for r in conn.execute(
            "SELECT tunnel_id, COUNT(*) AS n FROM routes GROUP BY tunnel_id").fetchall()}
    conn_status = cloudflared.status()
    items = []
    for t in tunnels:
        st = states.get(t["id"], {})
        items.append({
            "id": t["id"],
            "name": t.get("name", ""),
            "status": t.get("status", ""),
            "remote": _remote_source(t),
            "routes": route_counts.get(t["id"], 0),
            "connector": bool(st.get("enabled")),
            "running": conn_status["running"] and conn_status["tunnel_id"] == t["id"],
            "created_at": t.get("created_at", ""),
        })
    return {"items": items, "connector": conn_status}


@app.post("/api/tunnels")
def tunnels_create(request: Request, body: dict):
    require_auth(request)
    name = (body.get("name") or "").strip()
    if not name or len(name) > 40:
        raise HTTPException(status_code=400, detail="隧道名称必填且不超过 40 字符")
    account_id, client = _client()
    t = _cf_call(client.create_tunnel, account_id, name)
    return {"ok": True, "tunnel": {"id": t["id"], "name": t.get("name", name)}}


@app.delete("/api/tunnels/{tunnel_id}")
def tunnels_delete(request: Request, tunnel_id: str):
    require_auth(request)
    account_id, client = _client()
    if cloudflared.status()["running"] and cloudflared.status()["tunnel_id"] == tunnel_id:
        cloudflared.stop()
    _cf_call(client.delete_tunnel, account_id, tunnel_id)
    with db() as conn:
        conn.execute("DELETE FROM routes WHERE tunnel_id=?", (tunnel_id,))
        conn.execute("DELETE FROM connector_state WHERE tunnel_id=?", (tunnel_id,))
    return {"ok": True}


# ---------------------------------------------------------------- 连接器

@app.post("/api/tunnels/{tunnel_id}/start")
def tunnels_start(request: Request, tunnel_id: str):
    require_auth(request)
    return _start_tunnel(tunnel_id)


def _start_tunnel(tunnel_id: str) -> dict:
    """启动连接器（local 模式）。供 API 与开机自连共用，不做鉴权。"""
    account_id, client = _client()
    with db() as conn:
        routes = [dict(r) for r in conn.execute(
            "SELECT hostname, service, no_tls_verify FROM routes "
            "WHERE tunnel_id=? AND paused=0", (tunnel_id,)).fetchall()]
        protocol = get_setting(conn, "connector_protocol", "http2")
        edge_ip = get_setting(conn, "edge_ip_version", "auto")
    cf_token = _cf_call(client.tunnel_token, account_id, tunnel_id)
    result = cloudflared.start(
        tunnel_id, mode="local", token=cf_token, routes=routes,
        protocol=protocol, edge_ip_version=edge_ip)
    with db() as conn:
        conn.execute(
            "INSERT INTO connector_state(tunnel_id, enabled, updated_at) "
            "VALUES (?, 1, ?) ON CONFLICT(tunnel_id) DO UPDATE SET enabled=1, "
            "updated_at=excluded.updated_at",
            (tunnel_id, time.strftime("%Y-%m-%dT%H:%M:%SZ")))
    return result


def _reload_connector(tunnel_id: str) -> bool:
    """路由变更后热应用：连接器正跑该隧道时原地重启，让新路由立即生效。

    ingress 配置只在启动时生成，路由增删后不重启会一直走旧规则（曾致 404）。
    重启为秒级断线，cloudflared 正常场景 2~3 秒内恢复。"""
    st = cloudflared.status()
    if not (st["running"] and st["tunnel_id"] == tunnel_id):
        return False
    try:
        cloudflared.stop()
        _start_tunnel(tunnel_id)
        return True
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=400,
                            detail=f"路由已保存，但连接器热重启失败：{e}；"
                                   "可在隧道页手动停止后重新启动") from None


@app.post("/api/tunnels/{tunnel_id}/stop")
def tunnels_stop(request: Request, tunnel_id: str):
    require_auth(request)
    result = cloudflared.stop()
    with db() as conn:
        conn.execute(
            "UPDATE connector_state SET enabled=0, updated_at=? WHERE tunnel_id=?",
            (time.strftime("%Y-%m-%dT%H:%M:%SZ"), tunnel_id))
    return result


@app.get("/api/connector")
def connector_status(request: Request):
    require_auth(request)
    return cloudflared.status()


# ---------------------------------------------------------------- 路由

@app.get("/api/routes/{tunnel_id}")
def routes_list(request: Request, tunnel_id: str):
    require_auth(request)
    with db() as conn:
        items = [dict(r) for r in conn.execute(
            "SELECT id, tunnel_id, hostname, service, no_tls_verify, paused, note, created_at "
            "FROM routes WHERE tunnel_id=? ORDER BY id", (tunnel_id,)).fetchall()]
    return {"items": items}


@app.get("/api/zones")
def zones_list(request: Request):
    """账号内已绑定的域名 Zone 列表：添加路由时供前端下拉提示，避免记错域名。"""
    require_auth(request)
    account_id, client = _client()
    zones = _cf_call(client.list_zones)
    return {"items": [{"name": z["name"], "id": z["id"]} for z in zones]}


def _clean_note(body: dict) -> str:
    """路由备注：可选，去首尾空白，超长截断到 60 字。"""
    note = (body.get("note") or "").strip()
    return note[:60]


@app.post("/api/routes/{tunnel_id}")
def routes_add(request: Request, tunnel_id: str, body: dict):
    """添加路由：匹配 Zone 并写 CNAME（已存在可覆盖），同时落本地路由表。"""
    require_auth(request)
    hostname = (body.get("hostname") or "").strip().lower()
    service = (body.get("service") or "").strip()
    no_tls = 1 if body.get("no_tls_verify") else 0
    note = _clean_note(body)
    overwrite = body.get("overwrite", True)
    if not hostname or "." not in hostname:
        raise HTTPException(status_code=400, detail="公网域名格式不正确")
    if not service:
        raise HTTPException(status_code=400, detail="内网服务地址必填")
    if not (service.startswith("http://") or service.startswith("https://")):
        service = "http://" + service
    account_id, client = _client()
    zone = _cf_call(client.match_zone, hostname)
    if not zone:
        raise HTTPException(
            status_code=400,
            detail=f"没有找到覆盖 {hostname} 的 DNS Zone：请确认该域名已添加到此 Cloudflare 账号")
    record = _cf_call(client.upsert_cname, zone["id"], hostname, tunnel_id,
                      overwrite=bool(overwrite))
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ")
    with db() as conn:
        conn.execute(
            "INSERT INTO routes(tunnel_id, hostname, service, no_tls_verify, note, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)", (tunnel_id, hostname, service, no_tls, note, now))
    reloaded = _reload_connector(tunnel_id)
    return {"ok": True, "zone": zone["name"], "dns_record": record.get("id", ""),
            "reloaded": reloaded}


@app.put("/api/routes/{route_id}")
def routes_update(request: Request, route_id: int, body: dict):
    """编辑路由：改服务地址/协议/自签勾选直接生效；改公网域名时同步更新 CNAME
    （新域名写入，旧域名记录尽力删除，删除失败不阻塞编辑）。"""
    require_auth(request)
    hostname = (body.get("hostname") or "").strip().lower()
    service = (body.get("service") or "").strip()
    no_tls = 1 if body.get("no_tls_verify") else 0
    note = _clean_note(body)
    if not hostname or "." not in hostname:
        raise HTTPException(status_code=400, detail="公网域名格式不正确")
    if not service:
        raise HTTPException(status_code=400, detail="内网服务地址必填")
    if not (service.startswith("http://") or service.startswith("https://")):
        service = "http://" + service
    with db() as conn:
        row = conn.execute("SELECT * FROM routes WHERE id=?", (route_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="路由不存在")
    tunnel_id = row["tunnel_id"]
    hostname_changed = hostname != row["hostname"]
    dns_record, zone_name = "", ""
    if hostname_changed:
        account_id, client = _client()
        zone = _cf_call(client.match_zone, hostname)
        if not zone:
            raise HTTPException(
                status_code=400,
                detail=f"没有找到覆盖 {hostname} 的 DNS Zone：请确认该域名已添加到此 Cloudflare 账号")
        record = _cf_call(client.upsert_cname, zone["id"], hostname, tunnel_id,
                          overwrite=True)
        dns_record, zone_name = record.get("id", ""), zone["name"]
        try:
            old_zone = _cf_call(client.match_zone, row["hostname"])
            if old_zone:
                _cf_call(client.delete_cname, old_zone["id"], row["hostname"])
        except Exception:
            pass  # 旧 CNAME 删不掉不影响编辑生效，新记录已指向隧道
    with db() as conn:
        conn.execute(
            "UPDATE routes SET hostname=?, service=?, no_tls_verify=?, note=? WHERE id=?",
            (hostname, service, no_tls, note, route_id))
    reloaded = _reload_connector(tunnel_id)
    return {"ok": True, "zone": zone_name, "dns_record": dns_record,
            "reloaded": reloaded}


@app.post("/api/routes/{route_id}/pause")
def routes_pause(request: Request, route_id: int, body: dict):
    """暂停/恢复路由：暂停时仅从 ingress 规则摘除（连接器热重启生效），
    DNS 解析记录与本地路由配置均保留，恢复即时可用。"""
    require_auth(request)
    paused = 1 if body.get("paused") else 0
    with db() as conn:
        row = conn.execute("SELECT tunnel_id FROM routes WHERE id=?",
                           (route_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="路由不存在")
        conn.execute("UPDATE routes SET paused=? WHERE id=?", (paused, route_id))
    reloaded = _reload_connector(row["tunnel_id"])
    return {"ok": True, "reloaded": reloaded}


@app.delete("/api/routes/{route_id}")
def routes_delete(request: Request, route_id: int, dns: int = 0):
    """删除路由记录。dns=1 时同时删除 Cloudflare 上的 CNAME 解析记录；
    DNS 删除失败不阻塞本地路由删除，失败原因随响应返回。"""
    require_auth(request)
    with db() as conn:
        row = conn.execute("SELECT * FROM routes WHERE id=?", (route_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="路由不存在")
    tunnel_id = row["tunnel_id"]
    dns_deleted, dns_error = False, ""
    if dns:
        try:
            account_id, client = _client()
            zone = _cf_call(client.match_zone, row["hostname"])
            if zone:
                _cf_call(client.delete_cname, zone["id"], row["hostname"])
                dns_deleted = True
        except Exception as e:
            dns_error = str(e)  # DNS 删不掉不拦着本地路由删除，路由删了不再对外
    with db() as conn:
        conn.execute("DELETE FROM routes WHERE id=?", (route_id,))
    reloaded = _reload_connector(tunnel_id)
    return {"ok": True, "dns_deleted": dns_deleted, "dns_error": dns_error,
            "reloaded": reloaded}


# ---------------------------------------------------------------- 日志

@app.get("/api/logs")
def logs(request: Request, offset: int = 0):
    require_auth(request)
    data = cloudflared.logs_since(offset)
    data["connector"] = cloudflared.status()
    return data


# ---------------------------------------------------------------- 设置

SETTING_KEYS = {"connector_protocol": ("http2", "quic"),
                "edge_ip_version": ("auto", "4", "6"),
                "auto_start": ("0", "1")}


@app.get("/api/settings")
def settings_get(request: Request):
    require_auth(request)
    with db() as conn:
        return {k: get_setting(conn, k, d[0] if (d := SETTING_KEYS.get(k)) else "")
                for k in SETTING_KEYS}


@app.put("/api/settings")
def settings_put(request: Request, body: dict):
    require_auth(request)
    with db() as conn:
        for key, value in body.items():
            if key not in SETTING_KEYS:
                continue
            allowed = SETTING_KEYS[key]
            if value not in allowed:
                raise HTTPException(status_code=400,
                                    detail=f"{key} 只接受 {' / '.join(allowed)}")
            set_setting(conn, key, value)
    return {"ok": True}


# ---------------------------------------------------------------- 外观

# bg_preset 取值：blob:*=光斑预设（同一 CSS 渲染换配色，家族标准）；custom=自定义上传；空串=无背景。
# 旧版图片壁纸键（preset:*）在读取时自动迁移到对应光斑档。
BG_PRESETS = {"", "custom", "blob:brand", "blob:aurora", "blob:candy",
              "blob:sunset", "blob:pine", "blob:deepsea"}
_LEGACY_BG_MAP = {
    "preset:aurora": "blob:aurora", "preset:candy": "blob:candy",
    "preset:sunset": "blob:sunset", "preset:pine": "blob:pine",
    "preset:deepsea": "blob:deepsea",
}


def _migrate_bg(value: str | None) -> str:
    """旧取值 → 光斑预设键。None（未设置）→ 品牌光斑（出厂默认背景）；
    空串=用户选了无背景，保留；已知旧图片键映射到对应光斑档；未知值回落品牌光斑。"""
    if value is None:
        return "blob:brand"
    if value == "":
        return ""
    if value in BG_PRESETS:
        return value
    return _LEGACY_BG_MAP.get(value, "blob:brand")


BG_DIR_NAME = "bg"
_BG_FILES = {"main": "bg-main.jpg", "login": "bg-login.jpg"}
_HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def _read_appearance(conn, keys: dict) -> dict:
    return {k: get_setting(conn, k, d) for k, d in keys.items()}


def _bg_path(scope: str) -> str:
    from .db import DATA_DIR
    return os.path.join(DATA_DIR, BG_DIR_NAME, _BG_FILES[scope])


@app.get("/api/appearance")
def appearance_get(request: Request):
    """主应用外观（登录后可见）。theme_color 空串 = 默认主题橙；
    bg_preset 缺省/旧值自动迁移 → 光斑预设（品牌光斑为出厂默认）。"""
    require_auth(request)
    with db() as conn:
        data = _read_appearance(conn, {"theme_color": "", "bg_preset": None,
                                       "bg_mask": "35", "blob_brightness": "100"})
    data["bg_preset"] = _migrate_bg(data["bg_preset"])
    data["has_custom_bg"] = os.path.exists(_bg_path("main"))
    return data


@app.put("/api/appearance")
def appearance_put(request: Request, body: dict):
    require_auth(request)
    if "theme_color" in body and body["theme_color"] and not _HEX_RE.match(body["theme_color"]):
        raise HTTPException(status_code=400, detail="主题色格式应为 #RRGGBB")
    if "bg_preset" in body:
        # blob: 前缀但不在白名单 = 新客户端乱键，严格拒绝；
        # 旧客户端的 preset:* 图片键才静默迁移为光斑键
        if body["bg_preset"].startswith("blob:") and body["bg_preset"] not in BG_PRESETS:
            raise HTTPException(status_code=400, detail="未知的背景预设")
        body["bg_preset"] = _migrate_bg(body["bg_preset"])
        if body["bg_preset"] not in BG_PRESETS:
            raise HTTPException(status_code=400, detail="未知的背景预设")
    if "bg_mask" in body:
        try:
            if not 0 <= int(body["bg_mask"]) <= 85:
                raise ValueError
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="遮罩浓度应为 0-85 的整数")
    if "blob_brightness" in body:
        try:
            if not 60 <= int(body["blob_brightness"]) <= 140:
                raise ValueError
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="光斑亮度应为 60-140 的整数")
    with db() as conn:
        for key, value in body.items():
            if key in ("theme_color", "bg_preset", "bg_mask", "blob_brightness"):
                set_setting(conn, key, str(value))
    return {"ok": True}


@app.get("/api/login-appearance")
def login_appearance_get():
    """登录页外观：登录前公开可见（仅标题/欢迎语/背景，无敏感信息）。"""
    with db() as conn:
        data = _read_appearance(conn, {"login_title": "", "login_welcome": "",
                                       "login_bg": "", "login_mask": "45"})
    data["has_custom_bg"] = os.path.exists(_bg_path("login"))
    return data


@app.put("/api/login-appearance")
def login_appearance_put(request: Request, body: dict):
    require_auth(request)
    if "login_bg" in body:
        # 登录页特有取值：""=主题渐变（默认）、"none"=无背景；其余经迁移映射为光斑键
        v = body["login_bg"]
        if v not in ("", "none"):
            if v.startswith("blob:") and v not in BG_PRESETS:
                raise HTTPException(status_code=400, detail="未知的登录页背景")
            v = _migrate_bg(v)
            if v not in BG_PRESETS:
                raise HTTPException(status_code=400, detail="未知的登录页背景")
        body["login_bg"] = v
    if "login_mask" in body:
        try:
            if not 0 <= int(body["login_mask"]) <= 85:
                raise ValueError
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="遮罩浓度应为 0-85 的整数")
    with db() as conn:
        for key, value in body.items():
            if key in ("login_title", "login_welcome", "login_bg", "login_mask"):
                set_setting(conn, key, str(value))
    return {"ok": True}


@app.post("/api/appearance/upload-bg")
def appearance_upload_bg(request: Request, body: dict):
    """上传自定义背景图（前端已压缩为 JPEG dataURL）。scope: main / login。"""
    require_auth(request)
    scope = body.get("scope")
    if scope not in _BG_FILES:
        raise HTTPException(status_code=400, detail="scope 只接受 main / login")
    data_url = body.get("data") or ""
    if not data_url.startswith("data:image/jpeg;base64,"):
        raise HTTPException(status_code=400, detail="背景图应为 JPEG dataURL（前端压缩后上传）")
    import base64
    try:
        raw = base64.b64decode(data_url.split(",", 1)[1])
    except Exception:
        raise HTTPException(status_code=400, detail="背景图数据解码失败")
    if not raw.startswith(b"\xff\xd8"):
        raise HTTPException(status_code=400, detail="背景图数据不是合法 JPEG")
    if len(raw) > 6 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="背景图过大（压缩后应 ≤6MB）")
    path = _bg_path(scope)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(raw)
    return {"ok": True}


@app.get("/api/bg-image/{scope}")
def bg_image_get(scope: str, request: Request):
    """自定义背景图。main 需登录；login 登录前公开（设置页已警示隐私）。"""
    if scope not in _BG_FILES:
        raise HTTPException(status_code=404, detail="未知 scope")
    if scope == "main":
        require_auth(request)
    path = _bg_path(scope)
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail="未设置自定义背景")
    with open(path, "rb") as f:
        content = f.read()
    return Response(content=content, media_type="image/jpeg",
                    headers={"Cache-Control": "no-cache"})


# ---------------------------------------------------------------- 数据备份

@app.get("/api/export")
def export_backup(request: Request, sensitive: int = 0):
    """导出备份包 zip。sensitive=1 时保留凭据密文（默认剔除）。

    密文依赖本机 secret.key 解密：跨机器导入时密文解不开会自动丢弃，
    恢复后填回 Token 即可。无论是否含凭据，secret.key 永不进包。
    """
    require_auth(request)
    data = backup.export_bytes(sensitive=bool(sensitive))
    stamp = time.strftime("%Y%m%d-%H%M")
    return Response(
        data,
        media_type="application/zip",
        headers={"Content-Disposition": f"attachment; filename=specus-backup-{stamp}.zip"},
    )


@app.get("/api/import-status")
def import_status(request: Request):
    """回滚可用性查询（前端据此显隐「回滚上次导入」按钮）。"""
    require_auth(request)
    return {"has_rollback": backup.has_rollback()}


@app.post("/api/import")
async def import_backup(request: Request, file: UploadFile = File(...)):
    """覆盖式导入备份包 zip；导入前自动留档，可一键回滚到导入前。
    导入会覆盖路由等数据并停止连接器，恢复启动即可。"""
    require_auth(request)
    try:
        data = await file.read()
        if not data:
            raise ValueError("上传文件为空")
        # 导入包大小上限（备份 zip 实际几十 KB，64MB 余量足够；防误传大包占满内存）
        if len(data) > 64 * 1024 * 1024:
            raise ValueError("备份包超过 64MB 上限，请检查是否选错文件")
        result = backup.import_zip_bytes(data)
        cloudflared.stop()
        return result
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


@app.post("/api/import/rollback")
def rollback_import(request: Request):
    """一键回滚到最近一次导入前的状态（回滚后存档作废）。"""
    require_auth(request)
    try:
        return backup.rollback()
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


# ---------------------------------------------------------------- 静态资源

@app.get("/", response_class=HTMLResponse)
def index():
    """根路由：返回主页面，静态资源版本戳自动跟随 APP_VERSION，
    避免发版后浏览器缓存旧资源导致更新看似未生效。"""
    with open("static/index.html", encoding="utf-8") as f:
        content = f.read()
    content = re.sub(r"\?v=[\w.]+", f"?v={APP_VERSION}", content)
    return HTMLResponse(content, headers={"Cache-Control": "no-cache"})


@app.get("/help/credentials", response_class=HTMLResponse)
def help_credentials():
    """凭据教程帮助片段（源 static/docs/cred-guide.zh.html）。
    结构仿 SubDeck：前端按需拉取一次，注入帮助视图。"""
    with open("static/docs/cred-guide.zh.html", encoding="utf-8") as f:
        return HTMLResponse(f.read(), headers={"Cache-Control": "no-cache"})


@app.get("/help/password-reset", response_class=HTMLResponse)
def help_password_reset():
    """忘记密码恢复指引（源 static/docs/password-reset.zh.html）。"""
    with open("static/docs/password-reset.zh.html", encoding="utf-8") as f:
        return HTMLResponse(f.read(), headers={"Cache-Control": "no-cache"})


@app.get("/help/protocol", response_class=HTMLResponse)
def help_protocol():
    """传输协议介绍（源 static/docs/protocol-guide.zh.html）。"""
    with open("static/docs/protocol-guide.zh.html", encoding="utf-8") as f:
        return HTMLResponse(f.read(), headers={"Cache-Control": "no-cache"})


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    """黑匣子：任何漏网异常都落盘 /data/error.log 并向前端返回异常摘要。

    没有 SSH 的部署环境（UGOS 容器终端）也能靠 cat /data/error.log 拿到
    完整堆栈，前端不再只见笼统「请求失败」。"""
    tb = traceback.format_exc()
    try:
        data_dir = os.environ.get("DATA_DIR") or "data"
        with open(os.path.join(data_dir, "error.log"), "a", encoding="utf-8") as f:
            f.write(f"\n==== {time.strftime('%Y-%m-%d %H:%M:%S')} "
                    f"{request.method} {request.url.path} ====\n{tb}\n")
    except Exception:
        pass  # 落盘失败不影响响应
    return JSONResponse(status_code=500, content={
        "detail": f"服务器内部错误（{type(exc).__name__}）：{exc}。"
                  "完整堆栈已写入数据目录 error.log，可在容器终端查看"})


@app.on_event("startup")
def on_startup():
    """启动钩子：先执行忘记密码重置开关，再做开机自连（失败不阻塞服务）。"""
    try:
        auth.clear_custom_password_if_reset()
    except Exception as e:  # 重置失败不阻塞启动，登录仍按旧逻辑
        print(f"[startup] 密码重置开关执行失败: {e}")

    # 开机自连：容器重启后按 connector_state.enabled 重新拉起隧道。
    # 放在后台线程执行，失败不阻塞服务启动（守护线程自带退避重试）。
    if os.environ.get("SPECUS_NO_AUTOSTART") == "1":
        return

    def _auto():
        try:
            with db() as conn:
                if get_setting(conn, "auto_start", "0") != "1":
                    return
                rows = [r["tunnel_id"] for r in conn.execute(
                    "SELECT tunnel_id FROM connector_state WHERE enabled=1").fetchall()]
            for tunnel_id in rows:
                _start_tunnel(tunnel_id)
        except Exception as e:  # 自连失败不中断启动，日志页可见守护重试
            print(f"auto start skipped: {e}", flush=True)

    import threading
    threading.Thread(target=_auto, daemon=True).start()
