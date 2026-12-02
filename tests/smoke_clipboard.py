# -*- coding: utf-8 -*-
"""复制按钮冒烟：真实读写剪贴板，覆盖 Clipboard API 与 execCommand fallback 两条路径。
运行：python -m tests.smoke_clipboard（在仓库根目录）"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.smoke_pw import Client, start_server, stop  # noqa: E402

PASS = FAIL = 0


def check(name, cond, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok  {name}")
    else:
        FAIL += 1
        print(f"FAIL  {name} {extra}")


def login_open_card(pg, base):
    pg.goto(base + "/")
    pg.wait_for_timeout(300)
    # 同 context 的后续页面带着 Cookie 已自动登录，登录框不存在
    if not pg.locator("#view-app").is_visible():
        pg.fill("#login-password", "init-pass-1")
        pg.click("#login-btn")
        pg.wait_for_selector("#view-app", timeout=8000)
    pg.click('.nav-btn[data-view="settings"]')
    pg.wait_for_timeout(300)


def main():
    proc, base = start_server(tempfile.mkdtemp(prefix="specus_clip_"), port=8357)
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            b = p.chromium.launch()
            ctx = b.new_context(permissions=["clipboard-read", "clipboard-write"])

            # ---- 场景 1：Clipboard API 路径（https 安全上下文同款） ----
            pg = ctx.new_page()
            errs = []
            pg.on("pageerror", lambda e: errs.append(str(e)))
            login_open_card(pg, base)
            check("空值时复制按钮禁用", pg.locator("#pw-copy").is_disabled())
            pg.fill("#pw-new", "test-pw-Api9#")
            check("输入后按钮启用", pg.locator("#pw-copy").is_enabled())
            pg.click("#pw-copy")
            pg.wait_for_selector("#confirm-mask:not([hidden])", timeout=5000)
            clip = pg.evaluate("navigator.clipboard.readText()")
            check("API 路径剪贴板内容一致", clip == "test-pw-Api9#", repr(clip))
            alert_txt = pg.inner_text("#confirm-text")
            check("成功二次告知弹层", "已复制" in alert_txt and "只会显示一次" in alert_txt)
            check("按钮变已复制态", pg.inner_text("#pw-copy-txt") == "已复制")
            pg.click("#confirm-ok")
            pg.close()

            # ---- 场景 2：fallback 路径（模拟局域网 http：无 navigator.clipboard） ----
            pg2 = ctx.new_page()
            pg2.add_init_script("Object.defineProperty(navigator, 'clipboard', {get: () => undefined});")
            errs2 = []
            pg2.on("pageerror", lambda e: errs2.append(str(e)))
            login_open_card(pg2, base)
            pg2.fill("#pw-new", "fallback-Pw4$ok")
            pg2.click("#pw-copy")
            pg2.wait_for_selector("#confirm-mask:not([hidden])", timeout=5000)
            # 该页面 clipboard API 已被模拟移除，另开干净页读系统剪贴板
            # （about:blank 非安全上下文无 clipboard API，须回同源页）
            pg2r = ctx.new_page()
            pg2r.goto(base + "/")
            pg2r.wait_for_timeout(300)
            clip2 = pg2r.evaluate("navigator.clipboard.readText()")
            pg2r.close()
            check("fallback 剪贴板内容一致", clip2 == "fallback-Pw4$ok", repr(clip2))
            check("fallback 也弹成功告知", "已复制" in pg2.inner_text("#confirm-text"))
            pg2.close()

            # ---- 场景 3：掩码态复制的是真实值 ----
            pg3 = ctx.new_page()
            login_open_card(pg3, base)
            pg3.fill("#pw-new", "masked-Pw7!xy")
            pg3.click("#pw-copy")
            pg3.wait_for_selector("#confirm-mask:not([hidden])", timeout=5000)
            clip3 = pg3.evaluate("navigator.clipboard.readText()")
            check("掩码态复制真实值", clip3 == "masked-Pw7!xy", repr(clip3))
            pg3.close()

            check("无 JS 错误", not (errs or errs2), str(errs + errs2))
            b.close()
    finally:
        stop(proc)

    print(f"\n结果：{PASS} 通过 / {FAIL} 失败")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
