# -*- coding: utf-8 -*-
"""宣传用渲染图：fakecf 演示实例 + 虚构数据 + 深色玻璃主题，逐页截图。
产出 docs/screenshots/*.png（README 门面）与 docs/banner-1280x640.png。
运行：python -m tests.marketing_render"""
import sys
import os
import shutil

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

from tests.smoke_pw import start_server, stop  # noqa: E402

OUT = os.path.join(ROOT, "docs")
DATA = os.path.expanduser("~/specus-marketing")


def main():
    import urllib.request
    import urllib.error
    import json
    import time

    # 每次全新实例，避免历史运行残留重复数据
    shutil.rmtree(DATA, ignore_errors=True)
    os.makedirs(DATA, exist_ok=True)
    proc, base = start_server(DATA, port=8360)

    def req(method, path, body=None, cookie=None):
        r = urllib.request.Request(base + path, method=method,
                                   data=json.dumps(body).encode() if body is not None else None,
                                   headers={"Content-Type": "application/json",
                                            **({"Cookie": cookie} if cookie else {})})
        try:
            resp = urllib.request.urlopen(r, timeout=10)
            sc = resp.headers.get("Set-Cookie", "")
            return resp.status, json.loads(resp.read().decode() or "{}"), sc
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode() or "{}"), e.headers.get("Set-Cookie", "")

    try:
        _, _, sc = req("POST", "/api/login", {"password": "init-pass-1"})
        ck = sc.split(";")[0]
        req("POST", "/api/credentials", {"account_id": "acct-1", "token": "demo-token-for-marketing-shot"}, cookie=ck)
        _, d1, _ = req("POST", "/api/tunnels", {"name": "home-lab"}, cookie=ck)
        _, d2, _ = req("POST", "/api/tunnels", {"name": "media-relay"}, cookie=ck)
        lab = d1["tunnel"]["id"]
        med = d2["tunnel"]["id"]
        for tid, host, svc, note in [
            (lab, "nas.example.com", "http://192.168.1.10:5000", "NAS 管理页"),
            (lab, "grafana.example.com", "http://192.168.1.20:3000", "监控面板"),
            (med, "jellyfin.example.com", "http://192.168.1.30:8096", "影音库"),
        ]:
            req("POST", f"/api/routes/{tid}",
                {"hostname": host, "service": svc, "note": note, "no_tls_verify": 0},
                cookie=ck)
        req("PUT", "/api/appearance",
            {"theme_color": "", "bg_preset": "blob:brand", "blob_brightness": 100}, cookie=ck)
        # 启动两条隧道的本地连接器（fake cloudflared），卡片呈现运行中状态
        req("POST", f"/api/tunnels/{lab}/start", {}, cookie=ck)
        req("POST", f"/api/tunnels/{med}/start", {}, cookie=ck)
        time.sleep(2)
        req("POST", "/api/logout", {}, cookie=ck)

        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            b = p.chromium.launch()

            def login(pg):
                pg.goto(base + "/")
                pg.fill("#login-password", "init-pass-1")
                pg.click("#login-btn")
                pg.wait_for_selector("#view-app", timeout=8000)

            def shot(pg, view, name, wait_sel=None):
                pg.click(f'.nav-btn[data-view="{view}"]')
                if wait_sel:
                    pg.wait_for_selector(wait_sel, timeout=8000)
                pg.wait_for_timeout(900)
                pg.screenshot(path=os.path.join(OUT, "screenshots", name))

            # ---- PC 版 1200x714 ----
            pg = b.new_page(viewport={"width": 1200, "height": 714})
            pg.goto(base + "/")
            pg.wait_for_timeout(800)
            pg.screenshot(path=os.path.join(OUT, "screenshots", "ui-login.png"))
            login(pg)
            shot(pg, "tunnels", "ui-tunnels.png", ".card, .tunnel-card, #tunnel-list")
            shot(pg, "routes", "ui-routes.png")
            shot(pg, "credentials", "ui-credentials.png")
            shot(pg, "settings", "ui-settings.png")
            pg.close()

            # ---- 手机版 780x1688（390x844 @2x）----
            pm = b.new_page(viewport={"width": 390, "height": 844}, device_scale_factor=2)
            login(pm)
            pm.click('.nav-btn[data-view="tunnels"]')
            pm.wait_for_selector(".card, .tunnel-card, #tunnel-list", timeout=8000)
            pm.wait_for_timeout(900)
            pm.screenshot(path=os.path.join(OUT, "screenshots", "ui-mobile.png"))
            pm.close()

            # ---- README 顶部 banner 1280x640 ----
            html = """<!DOCTYPE html><html><head><meta charset="utf-8"><style>
body{margin:0;width:1280px;height:640px;overflow:hidden;position:relative;
 font-family:-apple-system,'PingFang SC','Segoe UI',sans-serif;
 background:linear-gradient(135deg,#1a2332 0%,#2b1f2e 55%,#4a2c35 100%);}
.glow{position:absolute;border-radius:50%;filter:blur(90px);opacity:.5;}
.g1{width:520px;height:520px;left:-140px;top:-180px;background:#f6821f;}
.g2{width:460px;height:460px;right:-120px;bottom:-200px;background:#8452c9;}
.card{position:absolute;left:80px;top:96px;width:520px;color:#fff;}
.badge{display:inline-block;font-size:15px;letter-spacing:2px;color:#ffb37a;
 border:1px solid rgba(255,179,122,.45);border-radius:999px;padding:6px 18px;margin-bottom:26px;}
h1{font-size:84px;margin:0 0 6px;font-weight:700;letter-spacing:1px;
 text-shadow:0 2px 12px rgba(0,0,0,.45);}
.sub{font-size:26px;color:#e8eaee;margin:0 0 30px;font-weight:400;}
.desc{font-size:17px;line-height:1.8;color:#b8c0cc;}
.pills{position:absolute;left:80px;bottom:88px;display:flex;gap:14px;}
.pill{font-size:15px;color:#fff;background:rgba(16,26,42,.55);border:1px solid rgba(255,255,255,.18);
 border-radius:999px;padding:9px 22px;backdrop-filter:blur(8px);box-shadow:0 6px 18px rgba(0,0,0,.25);}
.mock{position:absolute;right:72px;top:110px;width:430px;background:rgba(16,26,42,.62);
 border:1px solid rgba(255,255,255,.16);border-radius:16px;padding:22px;backdrop-filter:blur(12px);
 box-shadow:0 16px 40px rgba(0,0,0,.35),inset 0 1px 0 rgba(255,255,255,.28);}
.mrow{display:flex;align-items:center;justify-content:space-between;padding:13px 0;
 border-bottom:1px solid rgba(255,255,255,.09);color:#fff;font-size:16px;}
.mrow:last-child{border-bottom:none;}
.dot{width:9px;height:9px;border-radius:50%;background:#61ab83;display:inline-block;margin-right:10px;}
.st{font-size:13px;color:#7fd6a8;border:1px solid rgba(127,214,168,.4);border-radius:999px;padding:2px 12px;}
.host{color:#e8eaee;font-size:14.5px;margin-top:4px;color:#9aa3b2;}
</style></head><body>
<div class="glow g1"></div><div class="glow g2"></div>
<div class="card">
  <span class="badge">SPECUS · 自托管</span>
  <h1>Specus</h1>
  <p class="sub">Cloudflare Tunnel 图形管理器</p>
  <p class="desc">在你的 NAS 上用官方 cloudflared 连接器，把内网服务发布到公网域名：隧道、路由 DNS、连接器与日志，一个面板完成。数据全部保存在本地。</p>
</div>
<div class="pills">
  <span class="pill">隧道 · 路由 · 日志</span>
  <span class="pill">DNS 自动写入</span>
  <span class="pill">PC / 平板 / 手机</span>
  <span class="pill">浅色 · 深色自适应</span>
</div>
<div class="mock">
  <div class="mrow"><span><span class="dot"></span>home-lab<div class="host">nas.example.com → 192.168.1.10:5000</div></span><span class="st">运行中</span></div>
  <div class="mrow"><span><span class="dot"></span>media-relay<div class="host">jellyfin.example.com → 192.168.1.30:8096</div></span><span class="st">运行中</span></div>
  <div class="mrow"><span><span class="dot"></span>连接器 cloudflared<div class="host">QUIC · 4 条边缘连接</div></span><span class="st">健康</span></div>
</div>
</body></html>"""
            pb = b.new_page(viewport={"width": 1280, "height": 640})
            pb.set_content(html)
            pb.wait_for_timeout(400)
            pb.screenshot(path=os.path.join(OUT, "banner-1280x640.png"))
            pb.close()
            b.close()
        print("渲染完成")
    finally:
        stop(proc)


if __name__ == "__main__":
    main()
