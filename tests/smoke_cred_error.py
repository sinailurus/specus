# -*- coding: utf-8 -*-
"""定向回归：凭据保存失败时错误提示必须可见（修复静默失败 bug）。

SPECUS_FAKE_CF=1 下填错 Account ID（后端校验必失败），
点「保存并验证」后断言 #cred-msg 显示后端 detail 文案。
"""
import os
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 8327
BASE = f"http://127.0.0.1:{PORT}"
DATA_DIR = tempfile.mkdtemp(prefix="specus_crederr_")

fake_bin = os.path.join(DATA_DIR, "fakecf")
with open(fake_bin, "w") as f:
    f.write('#!/bin/sh\nsleep 120\n')
os.chmod(fake_bin, 0o755)

env = dict(os.environ, AUTH_PASSWORD="test123", DATA_DIR=DATA_DIR,
           SPECUS_FAKE_CF="1", SPECUS_NO_AUTOSTART="1",
           CLOUDFLARED_BIN=fake_bin, PYTHONPATH=ROOT)
proc = subprocess.Popen(
    [sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(PORT),
     "--no-proxy-headers"],
    env=env, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    start_new_session=True)

OUT = os.path.join(ROOT, "packaging", "logo", "_preview")
os.makedirs(OUT, exist_ok=True)
errors = []
passed = failed = 0


def check(name, cond, extra=""):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok  {name}")
    else:
        failed += 1
        print(f"FAIL  {name} {extra}")


try:
    from playwright.sync_api import sync_playwright
    import urllib.request
    for _ in range(30):
        try:
            urllib.request.urlopen(BASE + "/api/health", timeout=2)
            break
        except Exception:
            time.sleep(0.5)

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 800})
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(str(e)))

        page.goto(BASE + "/", wait_until="networkidle")
        page.fill("#login-password", "test123")
        page.click("#login-btn")
        page.wait_for_selector("#view-app:not([hidden])", timeout=8000)

        page.click('.nav-btn[data-view="credentials"]')
        page.fill("#cred-account", "wrong-account")  # 与假 CF 返回的 acct-1 不匹配
        page.fill("#cred-token", "some-token")
        page.click("#cred-save")

        # 按钮进入验证中状态
        try:
            page.wait_for_selector("#cred-save:disabled", timeout=3000)
            check("按钮进入禁用态", True)
        except Exception:
            check("按钮进入禁用态", False, page.inner_text("#cred-body")[:120])

        # 错误提示出现且包含后端 detail
        try:
            page.wait_for_selector("#cred-msg:not([hidden])", timeout=8000)
            text = page.inner_text("#cred-msg")
            check("错误提示可见", "Account ID" in text, text[:160])
        except Exception:
            check("错误提示可见", False, "cred-msg 未出现")
        page.screenshot(path=f"{OUT}/ui-cred-error.png")

        # 表单仍在（可修改重试）；console 只允许预期内 400 的资源日志，不许有 JS 报错
        check("表单仍在可重试", page.is_visible("#cred-save"))
        real_errors = [e for e in errors if "400 (Bad Request)" not in e]
        check("console 无 JS 报错", not real_errors, "; ".join(real_errors[:3]))
        browser.close()
finally:
    os.killpg(os.getpgid(proc.pid), 15)
    proc.wait(timeout=10)

print(f"\n结果：{passed} 通过 / {failed} 失败")
sys.exit(1 if failed else 0)
