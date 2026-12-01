# -*- coding: utf-8 -*-
"""区 3 UI 冒烟：无头浏览器走登录与四页切换，收集 console 报错，截图留档。"""
import os
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 8326
BASE = f"http://127.0.0.1:{PORT}"
DATA_DIR = tempfile.mkdtemp(prefix="specus_ui_")

fake_bin = os.path.join(DATA_DIR, "fakecf")
with open(fake_bin, "w") as f:
    f.write('#!/bin/sh\necho "fake cloudflared started pid=$$"\nsleep 120\n')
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
    import urllib.error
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
        check("登录卡渲染", page.is_visible("#login-card"))
        page.screenshot(path=f"{OUT}/ui-login.png")

        page.fill("#login-password", "test123")
        page.click("#login-btn")
        page.wait_for_selector("#view-app:not([hidden])", timeout=8000)
        check("登录进入主壳", page.is_visible("#view-tunnels"))

        # 凭据页：先验教程入口（表单态 → 帮助视图 → 返回），再走配置
        page.click('.nav-btn[data-view="credentials"]')
        page.wait_for_selector("#link-cred-guide", timeout=8000)
        page.click("#link-cred-guide")
        page.wait_for_selector("#view-cred-help:not([hidden])", timeout=8000)
        page.wait_for_selector("#cred-help-content h1", timeout=8000)
        check("教程视图打开", "Account ID" in page.inner_text("#cred-help-content h1"))
        page.screenshot(path=f"{OUT}/ui-cred-guide.png")
        page.click("#btn-cred-back")
        page.wait_for_selector("#view-credentials:not([hidden])", timeout=8000)
        check("教程返回凭据页", True)
        page.click('.nav-btn[data-view="credentials"]')
        page.fill("#cred-account", "acct-1")
        page.fill("#cred-token", "user-api-token")
        page.click("#cred-save")
        try:
            page.wait_for_selector("text=已配置凭据", timeout=8000)
            check("凭据保存后状态显示", True)
        except Exception as e:
            page.screenshot(path=f"{OUT}/ui-cred-fail.png")
            print("  cred body:", page.inner_text("#cred-body")[:200])
            raise
        page.screenshot(path=f"{OUT}/ui-credentials.png")

        # 隧道：新建
        page.click('.nav-btn[data-view="tunnels"]')
        page.click("#tunnel-new-btn")
        page.fill("#nt-name", "home")
        page.click("#modal-ok")
        page.wait_for_selector(".card .name", timeout=8000)
        check("隧道卡渲染", "home" in page.inner_text("#tunnel-list"))
        page.screenshot(path=f"{OUT}/ui-tunnels.png")

        # 路由页（含自建域名建议下拉：点选自动拼 子域名.zone）
        page.click('.nav-btn[data-view="routes"]')
        page.click("#route-add-btn")
        page.focus("#rt-host")
        page.wait_for_selector(".suggest-item", timeout=8000)
        check("域名建议下拉渲染", "example.com" in page.inner_text(".suggest-item"))
        page.type("#rt-host", "nas.")
        page.wait_for_timeout(200)
        page.click(".suggest-item")
        check("点选拼接子域名", page.input_value("#rt-host") == "nas.example.com",
              page.input_value("#rt-host"))
        page.fill("#rt-service", "127.0.0.1:8300")
        check("HTTP 协议默认隐藏自签勾选", page.locator("#rt-notls-row").is_hidden())
        page.select_option("#rt-type", "https")
        check("HTTPS 亮出自签勾选", page.locator("#rt-notls-row").is_visible())
        page.select_option("#rt-type", "http")
        page.click("#modal-ok")
        page.wait_for_selector("text=nas.example.com", timeout=8000)
        check("路由卡渲染", True)
        check("协议徽章渲染", page.inner_text(".route-svc .proto") == "HTTP"
              and "127.0.0.1:8300" in page.inner_text(".svc-chip"))
        page.screenshot(path=f"{OUT}/ui-routes.png")

        # 日志页（未启动连接器，状态徽章应显示已停止；工具条三件套可用）
        page.click('.nav-btn[data-view="logs"]')
        page.wait_for_timeout(2500)
        check("日志状态徽章", "已停止" in page.inner_text("#log-status"))
        check("实时刷新胶囊默认开", "开" in page.inner_text("#log-live")
              and page.get_attribute("#log-live", "aria-pressed") == "true")
        page.click("#log-live")
        check("关闭后暂停提示", "已暂停" in page.inner_text("#log-msg")
              and page.get_attribute("#log-live", "aria-pressed") == "false")
        page.click("#log-live")
        page.wait_for_timeout(2500)
        check("重开后继续刷新", "实时刷新 · 开" == page.inner_text("#log-live"))
        page.click("#log-copy")
        page.wait_for_selector("#log-msg:text('剪贴板')", timeout=4000)
        check("一键复制反馈", True)

        # 设置页保存
        page.click('.nav-btn[data-view="settings"]')
        page.click("#set-save")
        page.wait_for_selector("text=已保存", timeout=5000)
        check("设置保存反馈", True)
        page.screenshot(path=f"{OUT}/ui-settings.png")

        # 导出需二次确认（真机反馈 2026-12-01：不能点了就下载）
        page.click("#bk-export")
        page.wait_for_selector("#confirm-mask:not([hidden])", timeout=5000)
        check("导出二次确认弹窗", "导出备份" in page.inner_text("#confirm-title"))
        page.click("#confirm-mask [data-close]")
        page.wait_for_timeout(300)
        check("取消后未触发下载", page.inner_text("#bk-msg").strip() == "")

        check("console 零报错", not errors, "; ".join(errors[:3]))
        browser.close()
finally:
    os.killpg(os.getpgid(proc.pid), 15)
    proc.wait(timeout=10)

print(f"\n结果：{passed} 通过 / {failed} 失败")
sys.exit(1 if failed else 0)
