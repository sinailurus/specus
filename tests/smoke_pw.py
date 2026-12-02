# -*- coding: utf-8 -*-
"""密码生命周期回归：面板改密 / 会话失效 / 重置开关。
运行：python -m tests.smoke_pw（在仓库根目录）"""
import base64
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

PASS = FAIL = 0


def check(name, cond, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok  {name}")
    else:
        FAIL += 1
        print(f"FAIL  {name} {extra}")


class Client:
    def __init__(self, base):
        self.base = base
        self.cookie = ""

    def req(self, method, path, body=None, raw_body=None):
        headers = {"Content-Type": "application/json"}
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
            code, set_cookie, payload = resp.status, resp.headers.get("Set-Cookie", ""), resp.read()
        except urllib.error.HTTPError as e:
            code, set_cookie, payload = e.code, e.headers.get("Set-Cookie", ""), e.read()
        if set_cookie:
            self.cookie = set_cookie.split(";")[0]
        if raw_body is not None:
            return code, {"raw": payload}
        return code, json.loads(payload.decode() or "{}")


def start_server(data_dir, auth_password="init-pass-1", extra_env=None, port=8340):
    fake_bin = os.path.join(data_dir, "fakecf")
    with open(fake_bin, "w") as f:
        f.write('#!/bin/sh\nsleep 120\n')
    os.chmod(fake_bin, 0o755)
    env = dict(os.environ, AUTH_PASSWORD=auth_password, DATA_DIR=data_dir,
               SPECUS_FAKE_CF="1", SPECUS_NO_AUTOSTART="1", CLOUDFLARED_BIN=fake_bin,
               PYTHONPATH=ROOT)
    env.pop("AUTH_PASSWORD_RESET", None)
    env.update(extra_env or {})
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port),
         "--no-proxy-headers"],
        env=env, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True)
    base = f"http://127.0.0.1:{port}"
    for _ in range(30):
        try:
            urllib.request.urlopen(base + "/api/health", timeout=2)
            return proc, base
        except Exception:
            time.sleep(0.5)
    raise RuntimeError("server not up")


def stop(proc):
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()


def main():
    data_dir = tempfile.mkdtemp(prefix="specus_pw_")
    proc, base = start_server(data_dir)
    c = Client(base)
    try:
        code, _ = c.req("POST", "/api/login", {"password": "init-pass-1"})
        check("初始密码登录", code == 200)
        code, d = c.req("GET", "/api/auth-password")
        check("状态=env", code == 200 and d["source"] == "env" and d["enabled"] and not d["reset_pending"])

        code, _ = c.req("PUT", "/api/auth-password", {"password": "12345"})
        check("弱密码 400", code == 400)

        old_cookie = c.cookie
        # 改密前落一份凭据密文：改密后必须仍可解（secret.key 绝不能被动）
        sys.path.insert(0, ROOT)
        os.environ["DATA_DIR"] = data_dir
        from app import secrets as creds_mod
        enc_before = creds_mod.encrypt("cf-token-under-test")
        code, _ = c.req("PUT", "/api/auth-password", {"password": "brand-new-pw-9"})
        check("改密成功", code == 200)
        check("旧会话已失效", old_cookie != c.cookie)
        check("改密后旧凭据密文可解", creds_mod.decrypt(enc_before) == "cf-token-under-test")
        check("改密后新加解密正常", creds_mod.decrypt(creds_mod.encrypt("x")) == "x")
        # 备份包不得包含面板密码哈希（防离线爆破；恢复后回退初始密码）
        import io
        import zipfile
        import sqlite3 as s3
        code, d = c.req("GET", "/api/export?sensitive=0", raw_body=b"")
        z = zipfile.ZipFile(io.BytesIO(d["raw"]))
        tmpf = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmpf.write(z.read("specus.db")); tmpf.close()
        con = s3.connect(tmpf.name)
        n_hash = con.execute(
            "SELECT COUNT(*) FROM settings WHERE key='auth_password_hash'").fetchone()[0]
        con.close(); os.unlink(tmpf.name)
        check("备份包不含面板密码哈希", n_hash == 0)
        # 旧 Cookie 手动回放验证纪元已递增
        r = urllib.request.Request(base + "/api/tunnels", headers={"Cookie": old_cookie})
        try:
            urllib.request.urlopen(r, timeout=10)
            old_ok = True
        except urllib.error.HTTPError as e:
            old_ok = e.code != 401
        check("旧 Cookie 401", not old_ok)
        code, _ = c.req("GET", "/api/auth-password")
        check("新会话有效", code == 200)

        code, _ = c.req("POST", "/api/login", {"password": "init-pass-1"})
        check("旧密码登录 401", code == 401)
        code, _ = c.req("POST", "/api/login", {"password": "brand-new-pw-9"})
        check("新密码登录 200", code == 200)
        code, d = c.req("GET", "/api/auth-password")
        check("状态=custom", d["source"] == "custom")
    finally:
        stop(proc)

    # 重启（无开关）：custom 密码持久保留
    proc, base = start_server(data_dir)
    c = Client(base)
    try:
        code, _ = c.req("POST", "/api/login", {"password": "brand-new-pw-9"})
        check("重启后 custom 仍生效", code == 200)
    finally:
        stop(proc)

    # 重置开关：清除 custom，回退初始密码
    proc, base = start_server(data_dir, extra_env={"AUTH_PASSWORD_RESET": "1"})
    c = Client(base)
    try:
        code, _ = c.req("POST", "/api/login", {"password": "init-pass-1"})
        check("RESET 后初始密码登录", code == 200)
        code, d = c.req("GET", "/api/auth-password")
        check("RESET 后状态=env 且警示", d["source"] == "env" and d["reset_pending"])
        # 开关开启时重新设密码 → 再次重启应被清回 env（警示语义）
        code, _ = c.req("PUT", "/api/auth-password", {"password": "temp-pw-123"})
        check("开关期改密成功", code == 200)
    finally:
        stop(proc)

    proc, base = start_server(data_dir, extra_env={"AUTH_PASSWORD_RESET": "1"})
    c = Client(base)
    try:
        code, _ = c.req("POST", "/api/login", {"password": "init-pass-1"})
        check("开关仍在 → temp 被清", code == 200)
    finally:
        stop(proc)

    # 关闭开关重启 → 面板密码已回退 env；重新设置后应持久保留
    proc, base = start_server(data_dir)
    c = Client(base)
    try:
        code, d = c.req("POST", "/api/login", {"password": "init-pass-1"})
        check("关开关后回退 env", code == 200)
        code, d = c.req("GET", "/api/auth-password")
        check("状态=env 且警示消除", d["source"] == "env" and not d["reset_pending"])
        code, _ = c.req("PUT", "/api/auth-password", {"password": "final-pw-456"})
        check("重新设置成功", code == 200)
    finally:
        stop(proc)

    proc, base = start_server(data_dir)
    c = Client(base)
    try:
        code, _ = c.req("POST", "/api/login", {"password": "final-pw-456"})
        check("重启后最终密码持久", code == 200)
    finally:
        stop(proc)

    print(f"\n结果：{PASS} 通过 / {FAIL} 失败")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
