# -*- coding: utf-8 -*-
"""区 3 端到端测试：登录 → 配凭据 → 建隧道 → 写路由 → 启停连接器 → 日志 → 设置。

运行前提：仓库根目录。脚本自起服务（SPECUS_FAKE_CF=1 + 假 cloudflared 脚本），
全新临时数据目录，幂等可重复跑。
"""
import base64
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

PORT = 8322
BASE = f"http://127.0.0.1:{PORT}"
DATA_DIR = tempfile.mkdtemp(prefix="specus_e2e_")
os.environ.update({"DATA_DIR": DATA_DIR})

PASS = 0
FAIL = 0


def check(name, cond, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok  {name}")
    else:
        FAIL += 1
        print(f"FAIL  {name} {extra}")


class Client:
    """带 cookie 的极简 HTTP 客户端。"""

    def __init__(self, base=None):
        self.cookie = ""
        self.base = base or BASE

    def req(self, method, path, body=None, raw_body=None, ctype=None, expect_json=True):
        headers = {"Content-Type": ctype or "application/json"}
        if self.cookie:
            headers["Cookie"] = self.cookie
        if raw_body is None:
            data = json.dumps(body).encode() if body is not None else None
        else:
            data = raw_body
        r = urllib.request.Request(self.base + path, method=method,
                                   data=data, headers=headers)
        try:
            resp = urllib.request.urlopen(r, timeout=10)
            code = resp.status
            set_cookie = resp.headers.get("Set-Cookie", "")
            payload = resp.read()
        except urllib.error.HTTPError as e:
            code = e.code
            set_cookie = e.headers.get("Set-Cookie", "")
            payload = e.read()
        if set_cookie:
            self.cookie = set_cookie.split(";")[0]
        if raw_body is not None:
            return code, {"raw": payload}
        text = payload.decode()
        data = json.loads(text) if expect_json and text else {}
        return code, data


def main():
    # 假 cloudflared：输出一行后长眠（足够 e2e 走完启停）
    fake_bin = os.path.join(DATA_DIR, "fakecf")
    with open(fake_bin, "w") as f:
        f.write('#!/bin/sh\necho "fake cloudflared started pid=$$"\nsleep 120\n')
    os.chmod(fake_bin, 0o755)

    # 隧道 Token 格式（base64 JSON a/t/s），供连接器凭据文件还原
    def make_tunnel_token(tid):
        return base64.b64encode(json.dumps({
            "a": "acct-1", "t": tid, "s": "secret"}).encode()).decode()

    env = dict(os.environ, AUTH_PASSWORD="test123", DATA_DIR=DATA_DIR,
               SPECUS_FAKE_CF="1", SPECUS_NO_AUTOSTART="1",
               CLOUDFLARED_BIN=fake_bin,
               PYTHONPATH=ROOT)
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(PORT),
         "--no-proxy-headers"],
        env=env, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True)
    c = Client()
    try:
        for _ in range(30):
            try:
                urllib.request.urlopen(BASE + "/api/health", timeout=2)
                break
            except Exception:
                time.sleep(0.5)

        # ---- 鉴权 ----
        code, _ = c.req("GET", "/api/tunnels")
        check("未登录 401", code == 401)
        code, _ = c.req("POST", "/api/login", {"password": "wrong"})
        check("错误密码 401", code == 401)
        code, d = c.req("POST", "/api/login", {"password": "test123"})
        check("登录成功", code == 200 and d.get("ok"))
        code, d = c.req("GET", "/api/me")
        check("会话生效", d.get("logged_in") is True)

        # ---- 凭据 ----
        code, d = c.req("GET", "/api/credentials")
        check("凭据未配置", d.get("configured") is False)
        code, d = c.req("POST", "/api/credentials",
                        {"account_id": "acct-1", "token": "user-api-token"})
        check("保存凭据并验证", code == 200 and d.get("verify") == "active", str(d))
        code, d = c.req("GET", "/api/credentials")
        check("凭据已配置", d.get("configured") is True and d.get("account_id") == "acct-1")
        check("token 掩码只露尾号", d.get("token_tail") == "oken")
        code, d = c.req("POST", "/api/credentials",
                        {"account_id": "acct-wrong", "token": "user-api-token"})
        check("账号不匹配被拒", code == 400)
        # 数据库内无明文 token
        import sqlite3
        con = sqlite3.connect(os.path.join(DATA_DIR, "specus.db"))
        vals = con.execute("SELECT enc_value FROM credentials").fetchall()
        con.close()
        check("落库无明文 token", vals and all("user-api-token" not in v[0] for v in vals))

        # ---- 隧道 ----
        code, d = c.req("GET", "/api/tunnels")
        check("隧道列表空", d.get("items") == [])
        code, d = c.req("POST", "/api/tunnels", {"name": "home"})
        tid = d.get("tunnel", {}).get("id", "")
        check("创建隧道", code == 200 and tid.startswith("fake-"))
        code, d = c.req("GET", "/api/tunnels")
        check("列表含新隧道", len(d["items"]) == 1 and d["items"][0]["name"] == "home")

        # ---- 路由 ----
        code, d = c.req("POST", f"/api/routes/{tid}",
                        {"hostname": "nas.example.com", "service": "127.0.0.1:8300",
                         "note": "主面板入口"})
        check("写路由+自动 zone 匹配", code == 200 and d.get("zone") == "example.com", str(d))
        code, d = c.req("POST", f"/api/routes/{tid}",
                        {"hostname": "app.example.com", "service": "https://127.0.0.1:9443",
                         "no_tls_verify": True})
        check("自签证书路由", code == 200)
        code, d = c.req("POST", f"/api/routes/{tid}",
                        {"hostname": "x.other.net", "service": "127.0.0.1:1"})
        check("无覆盖 zone 报错", code == 400)
        code, d = c.req("GET", f"/api/routes/{tid}")
        check("路由两条", len(d["items"]) == 2)
        check("no_tls 落库", any(r["no_tls_verify"] == 1 for r in d["items"]))
        check("service 自动补 http://", any(r["service"] == "http://127.0.0.1:8300" for r in d["items"]))
        check("https 协议原样保留", any(r["service"] == "https://127.0.0.1:9443" for r in d["items"]))
        check("备注落库", any(r["note"] == "主面板入口" for r in d["items"]))
        rid = d["items"][0]["id"]
        long_note = "很长的备注" * 12  # 60 字
        code, d = c.req("PUT", f"/api/routes/{rid}",
                        {"hostname": "nas.example.com", "service": "https://127.0.0.1:8443",
                         "no_tls_verify": True, "note": long_note + "超长截断"})
        check("编辑路由改服务", code == 200, str(d))
        code, d = c.req("GET", f"/api/routes/{tid}")
        check("编辑落库", any(r["service"] == "https://127.0.0.1:8443" and r["no_tls_verify"] == 1
                          for r in d["items"]))
        code, d = c.req("GET", f"/api/routes/{tid}")
        check("备注编辑与超长截断", any(len(r["note"]) == 60 for r in d["items"]))
        code, d = c.req("PUT", f"/api/routes/{rid}",
                        {"hostname": "web.example.com", "service": "http://127.0.0.1:9000"})
        check("编辑路由改域名（同步 CNAME）", code == 200, str(d))
        code, d = c.req("GET", f"/api/routes/{tid}")
        check("改域名落库", any(r["hostname"] == "web.example.com" for r in d["items"]))
        code, d = c.req("POST", f"/api/routes/{rid}/pause", {"paused": True})
        check("暂停路由", code == 200, str(d))
        code, d = c.req("GET", f"/api/routes/{tid}")
        check("paused 落库", any(r["paused"] == 1 for r in d["items"]))
        code, d = c.req("POST", f"/api/routes/{rid}/pause", {"paused": False})
        check("恢复路由", code == 200)
        code, d = c.req("GET", f"/api/routes/{tid}")
        check("paused 复位", any(r["paused"] == 0 for r in d["items"]))
        code, d = c.req("GET", "/api/zones")
        check("zones 列表供添加路由提示", code == 200
              and d.get("items") == [{"name": "example.com", "id": "zone-1"}], str(d))

        # ingress 配置在启动时生成；先静态验证数据库到配置的链路（启动后读文件）
        code, d = c.req("POST", f"/api/tunnels/{tid}/start")
        check("启动连接器", code == 200 and d.get("running"), str(d))
        code, d = c.req("POST", f"/api/tunnels/{tid}/start")
        check("重复启动幂等", d.get("already") is True)
        code, d = c.req("GET", "/api/connector")
        check("连接器运行中", d.get("running") and d.get("tunnel_id") == tid)
        ingress = open(os.path.join(DATA_DIR, "ingress.yaml")).read()
        check("ingress 含两条路由", "web.example.com" in ingress and "app.example.com" in ingress)
        check("ingress noTLSVerify", "noTLSVerify: true" in ingress)
        cred = json.load(open(os.path.join(DATA_DIR, "tunnel-credentials.json")))
        check("凭据文件还原", cred.get("TunnelID") == tid and cred.get("AccountTag") == "acct-1")
        code, d = c.req("GET", "/api/logs?offset=0")
        check("日志捕获启动输出", any("fake cloudflared started" in l for l in d["lines"]),
              str(d["lines"][-1:]))

        # 回归（2026-12-01 真机 404）：连接器运行中增删路由必须热应用，
        # 否则 cloudflared 手里一直是旧 ingress，新路由永远 404。
        code, d = c.req("POST", f"/api/routes/{tid}",
                        {"hostname": "hot.example.com", "service": "127.0.0.1:9000"})
        check("运行中加路由触发热重启", code == 200 and d.get("reloaded") is True, str(d))
        def wait_connector_running(timeout=8.0):
            """热重启是异步收尾：轮询到新连接器就绪为止，避免固定等待下偶发读到 running=false。"""
            deadline = time.time() + timeout
            d = {}
            while time.time() < deadline:
                _, d = c.req("GET", "/api/connector")
                if d.get("running") and d.get("tunnel_id") == tid:
                    return d
                time.sleep(0.25)
            return d

        d = wait_connector_running()
        check("热重启后连接器仍在运行", d.get("running") and d.get("tunnel_id") == tid)
        ingress = open(os.path.join(DATA_DIR, "ingress.yaml")).read()
        check("新路由已进 ingress", "hot.example.com" in ingress)
        routes_now = c.req("GET", f"/api/routes/{tid}")[1]["items"]
        hot_id = next(r["id"] for r in routes_now if r["hostname"] == "hot.example.com")
        code, d = c.req("DELETE", f"/api/routes/{hot_id}?dns=1")
        check("运行中删路由热重启+带删DNS", code == 200 and d.get("reloaded") is True
              and d.get("dns_deleted") is True, str(d))
        # 黑盒验证 CNAME 确实删了：overwrite=False 重建同名校验无冲突
        code, d = c.req("POST", f"/api/routes/{tid}",
                        {"hostname": "hot.example.com", "service": "127.0.0.1:9000",
                         "overwrite": False})
        check("CNAME 已同步删除（重建不冲突）", code == 200, str(d))
        routes_now = c.req("GET", f"/api/routes/{tid}")[1]["items"]
        hot_id2 = next(r["id"] for r in routes_now if r["hostname"] == "hot.example.com")
        code, d = c.req("DELETE", f"/api/routes/{hot_id2}")
        check("清理热重启回归测试路由", code == 200)
        d = wait_connector_running()
        check("删路由热重启后仍在运行", d.get("running") and d.get("tunnel_id") == tid)

        # ---- 停止与设置 ----
        code, d = c.req("POST", f"/api/tunnels/{tid}/stop")
        check("停止连接器", code == 200 and d.get("running") is False)
        code, d = c.req("GET", "/api/settings")
        check("设置默认值", d.get("connector_protocol") == "http2"
              and d.get("auto_start") == "0")
        code, d = c.req("PUT", "/api/settings", {"connector_protocol": "bogus"})
        check("非法设置被拒", code == 400)
        code, d = c.req("PUT", "/api/settings",
                        {"auto_start": "1", "edge_ip_version": "4"})
        check("合法设置保存", code == 200)
        code, d = c.req("GET", "/api/settings")
        check("设置回读", d.get("auto_start") == "1" and d.get("edge_ip_version") == "4")

        # ---- 外观与登录页设置 ----
        code, _ = c.req("GET", "/api/login-appearance")
        check("登录页外观公开可读", code == 200)
        code, d = c.req("PUT", "/api/login-appearance",
                        {"login_title": "我的面板", "login_welcome": "欢迎回家",
                         "login_bg": "blob:aurora", "login_mask": 40})
        check("保存登录页外观", code == 200)
        code, d = c.req("GET", "/api/login-appearance")
        check("登录页外观落库", d.get("login_title") == "我的面板"
              and d.get("login_bg") == "blob:aurora" and d.get("login_mask") == "40")
        code, d = c.req("PUT", "/api/login-appearance", {"login_bg": "blob:nope"})
        check("非法登录背景 400", code == 400)
        anon = Client()
        code, _ = anon.req("GET", "/api/appearance")
        check("主应用外观未登录 401", code == 401)
        code, _ = anon.req("PUT", "/api/login-appearance", {"login_title": "x"})
        check("登录页外观未登录 401", code == 401)
        code, d = c.req("GET", "/api/appearance")
        check("主应用外观默认值", code == 200 and d.get("bg_mask") == "35")
        code, d = c.req("PUT", "/api/appearance",
                        {"theme_color": "#4F8EF7", "bg_preset": "blob:sunset",
                         "bg_mask": 50, "blob_brightness": 110})
        check("保存主应用外观", code == 200)
        code, d = c.req("GET", "/api/appearance")
        check("主题色落库", d.get("theme_color") == "#4F8EF7"
              and d.get("bg_preset") == "blob:sunset" and d.get("blob_brightness") == "110")
        code, d = c.req("PUT", "/api/appearance", {"theme_color": "red"})
        check("非法主题色 400", code == 400)
        code, d = c.req("PUT", "/api/appearance", {"bg_mask": 200})
        check("非法遮罩 400", code == 400)
        code, d = c.req("PUT", "/api/appearance", {"blob_brightness": 200})
        check("非法亮度 400", code == 400)
        code, d = c.req("PUT", "/api/appearance", {"bg_preset": "preset:sunset"})
        check("旧图片键迁移落库", code == 200 and d.get("ok"))
        code, d = c.req("GET", "/api/appearance")
        check("旧键读回为光斑档", d.get("bg_preset") == "blob:sunset")
        code, d = c.req("GET", "/api/bg-image/main")
        check("无自定义背景 404", code == 404)
        fake_jpeg = "data:image/jpeg;base64," + base64.b64encode(
            b"\xff\xd8\xff\xe0" + b"\x00" * 64).decode()
        code, d = c.req("POST", "/api/appearance/upload-bg",
                        {"scope": "main", "data": fake_jpeg})
        check("上传自定义背景", code == 200)
        code, d = c.req("GET", "/api/bg-image/main", raw_body=b"")
        check("自定义背景可读", code == 200 and d["raw"][:2] == b"\xff\xd8")
        code, d = c.req("POST", "/api/appearance/upload-bg",
                        {"scope": "main", "data": "data:image/png;base64,iVBORw0KGgo="})
        check("非 JPEG dataURL 400", code == 400)
        code, d = c.req("POST", "/api/appearance/upload-bg",
                        {"scope": "login", "data": fake_jpeg})
        check("上传登录页背景", code == 200)
        anon2 = Client()
        code, d = anon2.req("GET", "/api/bg-image/login", raw_body=b"")
        check("登录背景公开可读", code == 200 and d["raw"][:2] == b"\xff\xd8")

        # ---- 导入导出 ----
        import io
        import zipfile
        import sqlite3 as s3
        code, d = c.req("GET", "/api/export?sensitive=0", raw_body=b"")
        z = zipfile.ZipFile(io.BytesIO(d["raw"]))
        check("导出含 manifest+db", {"manifest.json", "specus.db"} <= set(z.namelist()))
        check("导出 manifest 无凭据标记",
              json.loads(z.read("manifest.json"))["sensitive"] is False)
        tmpf = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmpf.write(z.read("specus.db")); tmpf.close()
        con = s3.connect(tmpf.name)
        n_creds = con.execute("SELECT COUNT(*) FROM credentials").fetchone()[0]
        con.close(); os.unlink(tmpf.name)
        check("默认导出不含凭据", n_creds == 0)
        code, d = c.req("GET", "/api/export?sensitive=1", raw_body=b"")
        z1 = zipfile.ZipFile(io.BytesIO(d["raw"]))
        tmpf = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmpf.write(z1.read("specus.db")); tmpf.close()
        con = s3.connect(tmpf.name)
        n_creds = con.execute("SELECT COUNT(*) FROM credentials").fetchone()[0]
        con.close(); os.unlink(tmpf.name)
        check("勾选后导出含凭据密文", n_creds == 1)
        # 含凭据包导回（同机密钥可解，multipart 表单上传）
        boundary = "----specus-e2e"
        mp = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
              f"filename=\"backup.zip\"\r\nContent-Type: application/zip\r\n\r\n"
              ).encode() + d["raw"] + f"\r\n--{boundary}--\r\n".encode()
        code, d = c.req("POST", "/api/import", raw_body=mp,
                        ctype=f"multipart/form-data; boundary={boundary}")
        imp = json.loads(d["raw"])
        check("覆盖式导入", imp.get("ok") is True and imp.get("credentials_restored") == 1, str(d))
        code, d = c.req("GET", "/api/import-status")
        check("回滚存档存在", d.get("has_rollback") is True)
        code, d = c.req("POST", "/api/import/rollback")
        check("一键回滚", code == 200)
        code, d = c.req("GET", "/api/tunnels")
        check("回滚后隧道仍在", any(t["name"] == "home" for t in d.get("items", [])))
        code, d = c.req("GET", "/api/import-status")
        check("回滚后存档作废", d.get("has_rollback") is False)
        mp_bad = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
                  f"filename=\"bad.zip\"\r\n\r\nnot-a-zip\r\n--{boundary}--\r\n").encode()
        code, d = c.req("POST", "/api/import", raw_body=mp_bad,
                        ctype=f"multipart/form-data; boundary={boundary}")
        check("坏包被拒", code == 400)

        # ---- 删除与登出 ----
        code, d = c.req("DELETE", f"/api/tunnels/{tid}")
        check("删除隧道", code == 200)
        code, d = c.req("GET", "/api/tunnels")
        check("删除后列表空", d.get("items") == [])
        con = sqlite3.connect(os.path.join(DATA_DIR, "specus.db"))
        n = con.execute("SELECT COUNT(*) FROM routes").fetchone()[0]
        con.close()
        check("本地路由随隧道清理", n == 0)
        code, d = c.req("POST", "/api/logout")
        code, d = c.req("GET", "/api/me")
        check("登出生效", d.get("logged_in") is False)

    finally:
        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        proc.wait(timeout=10)

    # ---- 回归会话：畸形 CF 数据（2026-12-01 真机事故）----
    # 真机实测：本地配置隧道的 remote_config 是布尔 false、connections 可为
    # null，隧道列表曾因此 500。用带畸形数据的独立实例验证列表不再炸。
    bad_env = dict(env, SPECUS_FAKE_CF_BAD_SHAPE="1")
    bad_port = PORT + 1
    bad_proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(bad_port),
         "--no-proxy-headers"],
        env=bad_env, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True)
    bc = Client(base=f"http://127.0.0.1:{bad_port}")
    try:
        for _ in range(30):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{bad_port}/api/health", timeout=2)
                break
            except Exception:
                time.sleep(0.5)
        code, _ = bc.req("POST", "/api/login", {"password": "test123"})
        code, _ = bc.req("POST", "/api/credentials",
                         {"account_id": "acct-1", "token": "user-api-token"})
        code, d = bc.req("GET", "/api/tunnels")
        bad = [i for i in d.get("items", []) if i["id"] == "fake-bad"]
        check("畸形 remote_config 不炸列表", code == 200 and bad
              and bad[0]["remote"] == "local", str(d)[:120])
    finally:
        os.killpg(os.getpgid(bad_proc.pid), signal.SIGTERM)
        bad_proc.wait(timeout=10)

    print(f"\n结果：{PASS} 通过 / {FAIL} 失败")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
