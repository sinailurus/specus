# -*- coding: utf-8 -*-
"""Cloudflare API v4 客户端。

所有对 Cloudflare 的 HTTP 调用集中在本模块：
- 版本锁定随发版节奏走，接口变动只改这里；
- 通过 transport 参数注入假传输层，供测试与离线流程使用；
- API v4 统一返回 {"success": bool, "errors": [...], "messages": [], "result": ...}，
  非成功时抛 CFAPIError（detail 为可读中文，供前端直接展示）。

传输层用标准库 urllib，不引入第三方 HTTP 依赖。
"""
import json
import os
import time
import urllib.error
import urllib.request

API_BASE = "https://api.cloudflare.com/client/v4"
TIMEOUT = 20
RETRY_5XX = 2          # Cloudflare 偶发 5xx 的静默重试次数
RETRY_WAIT = 1.5       # 每次重试前的等待秒数


class CFAPIError(Exception):
    """Cloudflare API 返回失败或请求本身失败。detail 为可直接展示的中文。"""

    def __init__(self, detail: str, status: int = 0):
        super().__init__(detail)
        self.detail = detail
        self.status = status


def _transport_error_text(e: Exception) -> str:
    """超时/连接中断等传输层异常 → 可读中文（创建类操作可能已在 CF 生效，提示先确认）。"""
    if isinstance(e, TimeoutError):  # 含 socket.timeout（3.10+ 同名）
        return (f"请求超时（超过 {TIMEOUT} 秒）。注意：创建类操作此时可能已在 Cloudflare 生效，"
                "请刷新列表确认，避免重复创建")
    if isinstance(e, ConnectionError):  # 含 RemoteDisconnected / ConnectionReset
        return (f"与 Cloudflare API 的连接中断（{e.__class__.__name__}）。"
                "若为创建类操作，请先刷新列表确认是否已生效，避免重复创建")
    return f"请求异常（{type(e).__name__}）：{e}"


def _urlopen_json(req: urllib.request.Request) -> tuple[int, dict]:
    last_5xx: urllib.error.HTTPError | None = None
    for attempt in range(RETRY_5XX + 1):
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                body = resp.read().decode("utf-8", "replace")
                return resp.status, json.loads(body or "{}")
        except urllib.error.HTTPError as e:
            try:
                payload = json.loads(e.read().decode("utf-8", "replace") or "{}")
            except Exception:
                payload = {}
            if 500 <= e.code < 600:
                # Cloudflare 偶发 5xx（如 502），静默重试后再报
                last_5xx = e
                if attempt < RETRY_5XX:
                    time.sleep(RETRY_WAIT)
                    continue
            raise CFAPIError(_cf_error_text(payload, f"HTTP {e.code}"), status=e.code) from None
        except urllib.error.URLError as e:
            raise CFAPIError(f"无法连接 Cloudflare API：{getattr(e, 'reason', e)}") from None
        except TimeoutError as e:
            raise CFAPIError(_transport_error_text(e)) from None
        except ConnectionError as e:
            raise CFAPIError(_transport_error_text(e)) from None
        except json.JSONDecodeError:
            raise CFAPIError("Cloudflare API 返回内容无法解析") from None
    raise CFAPIError(f"HTTP {last_5xx.code}", status=last_5xx.code) if last_5xx else \
        CFAPIError("Cloudflare API 请求失败")


def _cf_error_text(payload: dict, fallback: str) -> str:
    errors = payload.get("errors") or []
    if errors:
        first = errors[0]
        code = first.get("code")
        msg = first.get("message", "")
        # 9109 / 9106：API Token 无效或权限不足（官方错误码）
        if code in (9109, 9106):
            return "API Token 无效或权限不足，请重新生成并确认已勾选 Zone、Account 相关权限"
        return f"Cloudflare API 错误 {code}：{msg}" if code else msg
    return fallback


class CFClient:
    """API Token 模式客户端。transport 参数可注入假传输层做测试。"""

    def __init__(self, token: str, transport=None):
        self.token = token
        self._transport = transport

    def _request(self, method: str, path: str, payload: dict | None = None,
                 params: dict | None = None) -> dict:
        result, _info = self._request_full(method, path, payload, params)
        return result

    def _request_full(self, method: str, path: str, payload: dict | None = None,
                      params: dict | None = None) -> tuple[dict | None, dict]:
        """返回 (result, result_info)。分页场景需要读 result_info.total_pages。"""
        if params:
            from urllib.parse import urlencode
            path = f"{path}?{urlencode(params)}"
        url = f"{API_BASE}{path}"
        data = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Authorization", f"Bearer {self.token}")
        req.add_header("Content-Type", "application/json")
        if self._transport is not None:
            try:
                status, envelope = self._transport(method, url, data)
            except CFAPIError:
                raise
            except Exception as e:
                # 与真实传输层（_urlopen_json）同一套可读化包装，测试注入的假传输层同样受益
                raise CFAPIError(_transport_error_text(e)) from None
        else:
            status, envelope = _urlopen_json(req)
        if not envelope.get("success"):
            raise CFAPIError(_cf_error_text(envelope, "Cloudflare API 返回失败"))
        return envelope.get("result"), envelope.get("result_info") or {}

    # ---- Token 与账号 ----

    def verify_token(self) -> dict:
        """校验 Token 有效性（GET /user/tokens/verify）。
        该端点对无效 Token 也返回 success=true，需自行检查 status。"""
        result = self._request("GET", "/user/tokens/verify")
        if result.get("status") != "active":
            raise CFAPIError("API Token 无效或已失效，请重新生成")
        return result

    def list_accounts(self) -> list:
        return self._request("GET", "/accounts", params={"per_page": "50"}) or []

    # ---- 隧道（cfd_tunnel）----

    def list_tunnels(self, account_id: str) -> list:
        """未删除的隧道列表（自动翻页，每页 50）。"""
        out, page = [], 1
        while True:
            result, info = self._request_full(
                "GET", f"/accounts/{account_id}/cfd_tunnel",
                params={"is_deleted": "false", "per_page": "50", "page": str(page)},
            )
            out.extend(result or [])
            total_pages = int(info.get("total_pages") or 1)
            if page >= total_pages or not result:
                break
            page += 1
        return out

    def create_tunnel(self, account_id: str, name: str) -> dict:
        """创建本地配置模式的隧道（config_src=local，路由由本地 ingress 生成）。"""
        return self._request(
            "POST", f"/accounts/{account_id}/cfd_tunnel",
            payload={"name": name, "config_src": "local"},
        )

    def delete_tunnel(self, account_id: str, tunnel_id: str) -> None:
        self._request("DELETE", f"/accounts/{account_id}/cfd_tunnel/{tunnel_id}")

    def tunnel_token(self, account_id: str, tunnel_id: str) -> str:
        """取隧道 Token（凭据文件的等价形式，供低权限模式使用）。"""
        return self._request(
            "GET", f"/accounts/{account_id}/cfd_tunnel/{tunnel_id}/token")

    # ---- DNS（CNAME 指向隧道）----

    def list_zones(self, name: str | None = None) -> list:
        params = {"per_page": "50"}
        if name:
            params["name"] = name
        return self._request("GET", "/zones", params=params) or []

    def match_zone(self, hostname: str) -> dict | None:
        """按公网域名的最长后缀匹配已授权 Zone（a.b.example.com 优先 example.com）。"""
        labels = hostname.strip(".").split(".")
        for i in range(len(labels) - 1):
            candidate = ".".join(labels[i:])
            zones = self.list_zones(name=candidate)
            if zones:
                return zones[0]
        return None

    def _find_cname(self, zone_id: str, name: str) -> dict | None:
        records = self._request(
            "GET", f"/zones/{zone_id}/dns_records",
            params={"type": "CNAME", "name": name, "per_page": "50"},
        ) or []
        return records[0] if records else None

    def upsert_cname(self, zone_id: str, name: str, tunnel_id: str,
                     overwrite: bool = True) -> dict:
        """写入或覆盖 CNAME 记录，指向 <tunnel_id>.cfargotunnel.com（已代理）。"""
        target = f"{tunnel_id}.cfargotunnel.com"
        existing = self._find_cname(zone_id, name)
        if existing:
            if not overwrite:
                raise CFAPIError(f"{name} 已存在同名 CNAME 记录，且未允许覆盖")
            if existing.get("content") == target and existing.get("proxied"):
                return existing
            return self._request(
                "PUT", f"/zones/{zone_id}/dns_records/{existing['id']}",
                payload={"type": "CNAME", "name": name, "content": target, "proxied": True},
            )
        return self._request(
            "POST", f"/zones/{zone_id}/dns_records",
            payload={"type": "CNAME", "name": name, "content": target, "proxied": True},
        )

    def delete_cname(self, zone_id: str, name: str) -> bool:
        """删除同名 CNAME 记录（存在才删），用于删除路由时的 DNS 清理。"""
        existing = self._find_cname(zone_id, name)
        if not existing:
            return False
        self._request("DELETE", f"/zones/{zone_id}/dns_records/{existing['id']}")
        return True


class FakeTransport:
    """假传输层：按 (method, url) 前缀返回预设响应，供测试与离线演示。
    记录全部请求便于断言调用序列。"""

    def __init__(self):
        self.calls: list[tuple[str, str]] = []
        self.state: dict = {
            "tunnels": [],           # {"id","name","status","created_at"}
            "cnames": {},            # zone_id -> {name: {"id","content","proxied"}}
            "token_valid": True,
        }
        self._seq = 1000
        # 回归开关：模拟真机畸形数据（本地配置隧道 remote_config 为布尔 false、
        # connections 为 null），见 tests/e2e.py 隧道列表回归项。
        if os.environ.get("SPECUS_FAKE_CF_BAD_SHAPE") == "1":
            self.state["tunnels"].append({
                "id": "fake-bad", "name": "bad-shape", "status": "down",
                "created_at": "2026-12-01T00:00:00Z", "account_id": "acct-1",
                "remote_config": False, "connections": None,
            })

    def _next_id(self) -> str:
        self._seq += 1
        return f"fake-{self._seq}"

    def _page(self, items: list, q: dict) -> tuple[list, dict]:
        import math
        per = 50
        total = len(items)
        pages = max(1, math.ceil(total / per))
        page = int(q.get("page") or 1)
        start = (page - 1) * per
        return items[start:start + per], {
            "page": page, "per_page": per,
            "total_pages": pages, "count": len(items[start:start + per]),
        }

    def __call__(self, method: str, url: str, data: bytes | None):
        self.calls.append((method, url))
        path = url.split("/client/v4", 1)[1].split("?", 1)[0]
        payload = json.loads(data) if data else {}
        q = self._query(url)

        def ok(result=None, info=None):
            return 200, {"success": True, "errors": [], "result": result,
                         "result_info": info or {}}

        if path == "/user/tokens/verify":
            if not self.state["token_valid"]:
                return 200, {"success": True, "errors": [], "result": {"status": "invalid"}}
            return ok({"status": "active"})
        if path == "/accounts":
            return ok([{"id": "acct-1", "name": "Fake Account"}])
        if method == "GET" and path.startswith("/accounts/") and path.endswith("/cfd_tunnel"):
            account_id = path.split("/")[2]
            items, info = self._page(
                [t for t in self.state["tunnels"] if t["account_id"] == account_id], q)
            return ok(items, info)
        if method == "POST" and path.endswith("/cfd_tunnel"):
            tunnel = {
                "id": self._next_id(), "name": payload.get("name", ""),
                # 演示/测试场景模拟已连接边缘（真实环境连接器上线后即为 healthy）
                "status": "healthy", "created_at": "2026-12-01T00:00:00Z",
                "account_id": path.split("/")[2],
            }
            self.state["tunnels"].append(tunnel)
            return ok(tunnel)
        if method == "DELETE" and "/cfd_tunnel/" in path:
            tid = path.rsplit("/", 1)[-1]
            self.state["tunnels"] = [t for t in self.state["tunnels"] if t["id"] != tid]
            return ok()
        if path.endswith("/token"):
            tid = path.split("/cfd_tunnel/")[1].rsplit("/", 1)[0]
            # 真实 API 返回 base64 编码的凭据 JSON（键 a/t/s）
            import base64
            tok = base64.b64encode(json.dumps({
                "a": "acct-1", "t": tid, "s": "fake-secret"}).encode()).decode()
            return ok(tok)
        if path == "/zones":
            name = q.get("name")
            zones = [{"id": "zone-1", "name": "example.com"}] if name in ("example.com", None) else []
            return ok(zones)
        if path.endswith("/dns_records") and method == "GET":
            zone_id = path.split("/")[2]
            name = q.get("name", "")
            found = self.state["cnames"].get(zone_id, {}).get(name)
            return ok([found] if found else [])
        if path.endswith("/dns_records") and method == "POST":
            zone_id = path.split("/")[2]
            record = {"id": self._next_id(), "name": payload["name"],
                      "content": payload["content"], "proxied": payload.get("proxied", False)}
            self.state["cnames"].setdefault(zone_id, {})[payload["name"]] = record
            return ok(record)
        if method == "PUT" and "/dns_records/" in path:
            zone_id = path.split("/")[2]
            record_id = path.rsplit("/", 1)[-1]
            zone = self.state["cnames"].setdefault(zone_id, {})
            for name, rec in zone.items():
                if rec["id"] == record_id:
                    rec.update(content=payload["content"], proxied=payload.get("proxied", False))
                    return ok(rec)
            return 404, {"success": False, "errors": [{"code": 0, "message": "not found"}]}
        if method == "DELETE" and "/dns_records/" in path:
            zone_id = path.split("/")[2]
            record_id = path.rsplit("/", 1)[-1]
            zone = self.state["cnames"].get(zone_id, {})
            for name, rec in list(zone.items()):
                if rec["id"] == record_id:
                    zone.pop(name)
                    return ok()
            return 404, {"success": False, "errors": [{"code": 0, "message": "not found"}]}
        return 404, {"success": False, "errors": [{"code": 0, "message": f"no route: {method} {path}"}]}

    @staticmethod
    def _query(url: str) -> dict:
        from urllib.parse import urlparse, parse_qs
        qs = urlparse(url).query
        return {k: v[0] for k, v in parse_qs(qs).items()}


_shared_fake: FakeTransport | None = None


def get_client(token: str, fake: bool = False) -> CFClient:
    """构造客户端。fake=True 用于测试与演示流程；
    假传输层用进程级单例，保证多次构造共享同一份状态。"""
    global _shared_fake
    if fake:
        if _shared_fake is None:
            _shared_fake = FakeTransport()
        return CFClient(token, transport=_shared_fake)
    return CFClient(token)
