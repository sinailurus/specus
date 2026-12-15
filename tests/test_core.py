# -*- coding: utf-8 -*-
"""区 3a/3b 单测：cfapi 假传输层全流程 + cloudflared 子进程管理。
运行：python -m tests.test_core（在仓库根目录）"""
import base64
import json
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="specus_test_")

from app import cfapi, cloudflared  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, cond: bool, extra: str = ""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok  {name}")
    else:
        FAIL += 1
        print(f"FAIL  {name} {extra}")


def test_cfapi():
    print("== cfapi（FakeTransport）==")
    t = cfapi.FakeTransport()
    c = cfapi.get_client("fake-token", fake=True)
    c._transport = t

    v = c.verify_token()
    check("token 校验", v.get("status") == "active")

    accounts = c.list_accounts()
    check("账号列表", accounts and accounts[0]["id"] == "acct-1")

    tunnel = c.create_tunnel("acct-1", "home")
    check("创建隧道", tunnel["id"].startswith("fake-") and tunnel["name"] == "home")

    tunnels = c.list_tunnels("acct-1")
    check("隧道列表含新隧道", len(tunnels) == 1)

    tok = c.tunnel_token("acct-1", tunnel["id"])
    decoded = json.loads(base64.b64decode(tok))
    check("隧道 token（base64 凭据格式）",
          decoded == {"a": "acct-1", "t": tunnel["id"], "s": "fake-secret"})

    zone = c.match_zone("app.example.com")
    check("zone 最长后缀匹配", zone and zone["name"] == "example.com")

    rec = c.upsert_cname(zone["id"], "app.example.com", tunnel["id"])
    check("写 CNAME", rec["content"] == f"{tunnel['id']}.cfargotunnel.com")

    rec2 = c.upsert_cname(zone["id"], "app.example.com", tunnel["id"])
    check("重复写不报错（同目标幂等）", rec2["content"] == rec["content"])

    other = c.create_tunnel("acct-1", "lab")
    rec3 = c.upsert_cname(zone["id"], "app.example.com", other["id"])
    check("覆盖 CNAME 到新隧道", rec3["content"] == f"{other['id']}.cfargotunnel.com")

    t.state["token_valid"] = False
    try:
        c.verify_token()
        check("无效 token 报错", False)
    except cfapi.CFAPIError as e:
        check("无效 token 报错", "无效" in e.detail, e.detail)
    t.state["token_valid"] = True
    c.verify_token()
    check("恢复后校验通过", True)

    c.delete_tunnel("acct-1", other["id"])
    check("删除隧道", len(c.list_tunnels("acct-1")) == 1)

    t.state["tunnels"] = [{"id": f"t{i}", "name": str(i), "status": "active",
                           "created_at": "", "account_id": "acct-1"}
                          for i in range(120)]
    check("翻页 120 条", len(c.list_tunnels("acct-1")) == 120)

    calls = [m for m, _ in t.calls]
    check("调用序列记录", calls.count("GET") > 0 and "DELETE" in calls)

    # 传输层异常必须转可读 CFAPIError，不能漏成 500（对应真机「请求失败」事故）
    def broken_transport(method, url, data):
        raise TimeoutError("timed out")
    c._transport = broken_transport
    try:
        c.list_accounts()
        check("超时转可读报错", False)
    except cfapi.CFAPIError as e:
        check("超时转可读报错", "超时" in e.detail, e.detail)


def test_cloudflared():
    print("== cloudflared 连接器 ==")
    from app.cloudflared import _ingress_config
    cfg = _ingress_config("tid-1", [
        {"hostname": "a.example.com", "service": "http://127.0.0.1:8300"},
        {"hostname": "b.example.com", "service": "https://127.0.0.1:443",
         "no_tls_verify": True},
    ], "http2", "auto")
    check("ingress 生成含 tunnel", "tunnel: tid-1" in cfg)
    check("ingress 含两条路由", "a.example.com" in cfg and "b.example.com" in cfg)
    check("noTLSVerify 注入", "noTLSVerify: true" in cfg)
    check("catch-all 收尾", cfg.rstrip().endswith("service: http_status:404"))
    check("凭据路径为真实落盘路径",
          cloudflared.CRED_FILE.replace("\\", "/") in cfg, cfg.splitlines()[1])

    # 桌面包随包二进制解析：frozen 时优先 exe 旁 bin/cloudflared
    import sys as _sys
    tmp_bin = os.path.join(os.environ["DATA_DIR"], "frozen-test")
    fake = os.path.join(tmp_bin, "bin", "cloudflared")
    os.makedirs(os.path.dirname(fake), exist_ok=True)
    with open(fake, "w") as f:
        f.write("#!/bin/sh\n")
    os.chmod(fake, 0o644)   # 模拟 zip 解压丢执行位
    old_frozen = getattr(_sys, "frozen", None)
    _sys.frozen = True
    old_exec = _sys.executable
    _sys.executable = os.path.join(tmp_bin, "Specus")
    try:
        resolved = cloudflared._resolve_cloudflared()
        check("frozen 解析随包 bin", resolved == fake, resolved)
        check("执行位已自动补", os.access(fake, os.X_OK))
    finally:
        if old_frozen is None:
            del _sys.frozen
        else:
            _sys.frozen = old_frozen
        _sys.executable = old_exec
    os.environ.pop("CLOUDFLARED_BIN", None)
    check("非 frozen 回落 PATH", cloudflared._resolve_cloudflared() == "cloudflared")

    # 用 python 充当假 cloudflared 验证 spawn/日志/停止/守护
    fake_bin = os.path.join(os.environ["DATA_DIR"], "fakecf")
    with open(fake_bin, "w") as f:
        f.write('#!/bin/sh\necho "fake cloudflared started pid=$$"\nsleep 30\n')
    os.chmod(fake_bin, 0o755)
    cloudflared.CLOUDFLARED_BIN = fake_bin

    import base64
    fake_cf_token = base64.b64encode(json.dumps({
        "a": "acct-1", "t": "tid-fake", "s": "secret-value"}).encode()).decode()
    r = cloudflared.start("tid-fake", mode="local", token=fake_cf_token, routes=[
        {"hostname": "x.example.com", "service": "http://127.0.0.1:1"}])
    check("启动连接器", r["running"] and not r.get("already"))
    cred = json.load(open(cloudflared.CRED_FILE))
    check("凭据文件已生成", cred["TunnelID"] == "tid-fake"
          and cred["AccountTag"] == "acct-1")
    time.sleep(1.2)
    st = cloudflared.status()
    check("状态 running", st["running"] and st["tunnel_id"] == "tid-fake")
    lg = cloudflared.logs_since(0)
    check("日志已捕获", any("fake cloudflared started" in l for l in lg["lines"]),
          str(lg["lines"][-2:]))

    cloudflared.stop()
    time.sleep(0.5)
    st = cloudflared.stop()
    check("停止后不再运行", not st["running"])
    time.sleep(2.5)
    check("守护未复活（stop 置位生效）", not cloudflared.status()["running"])

    print(f"\n结果：{PASS} 通过 / {FAIL} 失败")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    test_cfapi()
    test_cloudflared()
