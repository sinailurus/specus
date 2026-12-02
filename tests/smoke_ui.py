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
        bad = []
        page.on("response", lambda r: bad.append(f"{r.status} {r.url}") if r.status >= 400 else None)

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
        # 等凭据 GET 响应真到位再填表：networkidle 可能在 fetch 发出前就放行，
        # 抢填会被异步重渲染替换节点丢值（表现为 400 必填误报，曾长期偶发）。
        with page.expect_response("**/api/credentials", timeout=8000):
            page.click('.nav-btn[data-view="credentials"]')
        page.wait_for_timeout(300)  # 响应到达 ≠ 渲染完成：留出 innerHTML 重渲染窗口
        page.fill("#cred-account", "acct-1")
        page.fill("#cred-token", "user-api-token")
        page.click("#cred-save")
        try:
            page.wait_for_selector("text=已配置凭据", timeout=8000)
            check("凭据保存后状态显示", True)
        except Exception as e:
            page.screenshot(path=f"{OUT}/ui-cred-fail.png")
            print("  cred body:", page.inner_text("#cred-body")[:200])
            print("  cred msg:", page.inner_text("#cred-msg")
                  if page.locator("#cred-msg").count() else "NO MSG EL")
            print("  account node:", page.locator("#cred-account").count(),
                  "value:", page.input_value("#cred-account")
                  if page.locator("#cred-account").count() else "-")
            print("  bad responses:", bad)
            print("  js errors:", errors[:5])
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
        page.wait_for_selector("#route-tunnel-select .select-btn", timeout=8000)
        page.click("#route-add-btn")
        page.focus("#rt-host")
        try:
            page.wait_for_selector("#rt-suggest .suggest-item", timeout=8000)
        except Exception:
            page.screenshot(path=f"{OUT}/ui-route-modal-fail.png")
            print("  modal mask hidden:", page.get_attribute("#modal-mask", "hidden"))
            print("  modal body len:", len(page.inner_html("#modal-body")))
            print("  modal body head:", page.inner_html("#modal-body")[:300])
            print("  zones hint:", page.inner_text("#rt-zones")
                  if page.locator("#rt-zones").count() else "NO HINT")
            print("  bad responses:", bad)
            print("  js errors:", errors[:5])
            raise
        check("域名建议下拉渲染", "example.com" in page.inner_text("#rt-suggest .suggest-item"))
        page.type("#rt-host", "nas.")
        page.wait_for_timeout(200)
        page.click("#rt-suggest .suggest-item")
        check("点选拼接子域名", page.input_value("#rt-host") == "nas.example.com",
              page.input_value("#rt-host"))
        page.fill("#rt-service", "127.0.0.1:8300")
        page.fill("#rt-note", "DSM 面板")
        check("HTTP 协议自签勾选禁用带说明", page.locator("#rt-notls-row").is_visible()
              and page.is_disabled("#rt-notls")
              and "仅 HTTPS 服务可用" in page.inner_text("#rt-notls-hint"))
        page.click("#rt-type .select-btn")
        page.wait_for_selector('#rt-type .suggest-item[data-val="https"]', state="visible", timeout=4000)
        check("协议下拉主题化渲染", "HTTPS" in page.inner_text("#rt-type .select-pop"))
        page.click('#rt-type .suggest-item[data-val="https"]')
        check("HTTPS 亮出自签勾选可用", page.locator("#rt-notls").is_enabled()
              and "自签证书" in page.inner_text("#rt-notls-hint"))
        page.click("#rt-type .select-btn")
        page.click('#rt-type .suggest-item[data-val="http"]')
        check("HTTP 收起自签勾选禁用", page.locator("#rt-notls").is_disabled())
        page.click("#modal-ok")
        page.wait_for_selector("text=nas.example.com", timeout=8000)
        check("路由卡渲染", True)
        check("备注展示在卡片", "DSM 面板" in page.inner_text(".route-card .route-note"))
        try:
            page.wait_for_selector(".route-svc .proto", timeout=4000)
        except Exception:
            print("  route list html:", page.inner_html("#route-list")[:400])
            print("  confirm text:", page.inner_text("#confirm-text"))
            print("  bad responses:", bad)
            print("  js errors:", errors[:5])
            raise
        check("协议徽章渲染", page.inner_text(".route-svc .proto") == "HTTP"
              and "127.0.0.1:8300" in page.inner_text(".svc-chip"))
        check("日期并入路由行", "添加于" in page.inner_text(".route-card .route-date"))
        check("启停开关初始态", page.get_attribute("[data-rpause]", "aria-pressed") == "true"
              and page.inner_text(".route-card .state-word").strip() == "已启用"
              and "switch-btn on" in (page.get_attribute("[data-rpause]", "class") or ""))
        page.click("[data-rpause]")
        page.wait_for_selector(".route-card.paused", timeout=8000)
        check("启停开关生效", page.inner_text(".route-card .state-word").strip() == "已暂停"
              and page.get_attribute("[data-rpause]", "aria-pressed") == "false"
              and "已暂停（DNS 与配置保留" not in page.inner_text(".route-card"))
        page.click("[data-rpause]")
        page.wait_for_selector(".route-card:not(.paused)", timeout=8000)
        check("恢复路由生效", page.inner_text(".route-card .state-word").strip() == "已启用")
        page.click("[data-redit]")
        page.wait_for_selector("#rt-host", timeout=8000)
        check("编辑弹窗预填", page.input_value("#rt-host") == "nas.example.com"
              and page.input_value("#rt-service") == "127.0.0.1:8300"
              and page.input_value("#rt-note") == "DSM 面板")
        page.fill("#rt-service", "127.0.0.1:9999")
        page.click("#modal-ok")
        page.wait_for_selector("text=127.0.0.1:9999", timeout=8000)
        check("编辑保存生效", True)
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

        # 外观面板：三档布局导航（含登录密码共 6 项）+ 主题色实时预览 + 背景预设
        check("设置分区导航渲染", page.is_visible(".settings-nav")
              and page.locator(".settings-nav a").count() == 6)
        default_accent = page.evaluate(
            "getComputedStyle(document.documentElement).getPropertyValue('--accent').trim()")
        page.click('#theme-swatches .sw[data-color="#4F8EF7"]')
        page.wait_for_timeout(150)
        themed = page.evaluate(
            "getComputedStyle(document.documentElement).getPropertyValue('--accent').trim()")
        check("主题色点击实时生效", themed == "#4F8EF7" and themed != default_accent,
              f"{default_accent} → {themed}")
        page.click('#bg-presets .preset-swatch[data-preset="preset:aurora"]')
        check("背景预设选中态", "on" in page.get_attribute(
            '#bg-presets .preset-swatch[data-preset="preset:aurora"]', "class"))
        page.click("#appearance-save")
        page.wait_for_selector("#appearance-msg:not([hidden])", timeout=5000)
        check("外观保存反馈", True)
        page.click('#theme-swatches .sw[data-color="#F6821F"]')  # 还原主题橙
        page.screenshot(path=f"{OUT}/ui-settings.png")

        # 导出需二次确认（真机反馈 2026-12-01：不能点了就下载）
        page.click("#bk-export")
        page.wait_for_selector("#confirm-mask:not([hidden])", timeout=5000)
        check("导出二次确认弹窗", "导出备份" in page.inner_text("#confirm-title"))
        page.click("#confirm-mask [data-close]")
        page.wait_for_timeout(300)
        check("取消后未触发下载", page.inner_text("#bk-msg").strip() == "")

        check("console 零报错", not errors, "; ".join(errors[:3]) + " | bad: " + "; ".join(bad[:6]))

        # 手机 UA 顶栏：退出登录不得被顶出屏幕（beta.15 真机截图问题）
        page.set_viewport_size({"width": 390, "height": 844})
        page.wait_for_timeout(400)
        box = page.locator("#logout-btn").bounding_box()
        nav_box = page.locator("#app-nav").bounding_box()
        side_box = page.locator(".app-side").bounding_box()
        check("手机顶栏退出按钮在屏内", box is not None and box["x"] >= 0
              and box["x"] + box["width"] <= 390, str(box))
        check("手机顶栏导航可收缩", nav_box is not None and nav_box["width"] <= 390, str(nav_box))
        # 顶栏必须单行：高度超 76px = 导航竖排堆叠（beta.16 曾因丢 flex-direction:row 翻车）
        check("手机顶栏单行高度", side_box is not None and side_box["height"] <= 76,
              str(side_box))
        page.screenshot(path=f"{OUT}/ui-mobile-topbar.png")
        browser.close()
finally:
    os.killpg(os.getpgid(proc.pid), 15)
    proc.wait(timeout=10)

print(f"\n结果：{passed} 通过 / {failed} 失败")
sys.exit(1 if failed else 0)
