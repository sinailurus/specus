# -*- coding: utf-8 -*-
"""cloudflared 连接器：子进程启动、守护重启、日志环形缓冲。

设计要点：
- 管理面板与 cloudflared 同容器，用 subprocess 直接拉起子进程；
- 支持两种运行模式：
  local = 本地配置模式（tunnel --config <ingress.yaml> run），路由由本应用生成；
  token = 低权限模式（tunnel token 一串即可运行，路由在 Cloudflare 网页配置）；
- 守护线程监控进程退出，异常退出按退避间隔自动重启，停止开关关闭后不再拉起；
- 日志写入内存环形缓冲（deque 上限 500 行），供日志页轮询。
"""
import base64
import json
import os
import shlex
import subprocess
import sys
import threading
import time
from collections import deque

from .db import DATA_DIR


def _resolve_cloudflared() -> str:
    """连接器二进制解析优先级：环境变量 > 桌面包随包 bin/ > PATH。

    发行 zip 把官方 cloudflared 放在可执行文件旁的 bin/ 目录（见使用说明），
    桌面（PyInstaller frozen）场景默认自动使用，免装依赖；zip 解压在
    mac/Linux 上会丢执行位，首次使用时自动补。容器/源码部署走原逻辑不变。
    """
    env = os.environ.get("CLOUDFLARED_BIN", "")
    if env:
        return env
    if getattr(sys, "frozen", False):
        name = "cloudflared.exe" if os.name == "nt" else "cloudflared"
        bundled = os.path.join(os.path.dirname(sys.executable), "bin", name)
        if os.path.exists(bundled):
            if os.name != "nt":
                try:
                    if not os.access(bundled, os.X_OK):
                        os.chmod(bundled, 0o755)
                except OSError:
                    pass
            return bundled
    return "cloudflared"


CLOUDFLARED_BIN = _resolve_cloudflared()
INGRESS_FILE = os.path.join(DATA_DIR, "ingress.yaml")
CRED_FILE = os.path.join(DATA_DIR, "tunnel-credentials.json")
LOG_MAX_LINES = 500
RESTART_BACKOFF = [2, 5, 10, 30, 60]   # 秒，循环取尾

_lock = threading.Lock()
_proc: subprocess.Popen | None = None
_running_tunnel: str = ""
_stop_flag = False
_watchdog: threading.Thread | None = None
_logs: deque = deque(maxlen=LOG_MAX_LINES)


def _log(line: str) -> None:
    for chunk in line.splitlines() or [""]:
        ts = time.strftime("%m-%d %H:%M:%S")
        _logs.append(f"[{ts}] {chunk}")


def status() -> dict:
    """当前连接器状态：running / stopped / exited，含运行中的隧道与最近退出码。"""
    with _lock:
        alive = _proc is not None and _proc.poll() is None
        return {
            "running": alive,
            "tunnel_id": _running_tunnel if alive else "",
            "last_exit": _proc.returncode if _proc is not None else None,
            "pid": _proc.pid if alive else None,
        }


def logs_since(offset: int = 0) -> dict:
    """返回 offset 之后的新日志与最新 offset（日志页轮询用）。"""
    items = list(_logs)
    return {"lines": items[offset:], "offset": len(items), "total": len(items)}


def _write_credentials(cf_token: str) -> None:
    """由隧道 Token 还原凭据文件（local 模式 cloudflared run 需要）。

    Token 是 base64 的 JSON，键 a/t/s 分别对应 AccountTag/TunnelID/TunnelSecret。
    仅隧道 ID 与入口不一致时重写，避免无谓落盘。
    """
    raw = base64.b64decode(cf_token)
    d = json.loads(raw)
    cred = {
        "AccountTag": d["a"],
        "TunnelID": d["t"],
        "TunnelSecret": d["s"],
    }
    current = ""
    if os.path.exists(CRED_FILE):
        try:
            with open(CRED_FILE, encoding="utf-8") as f:
                current = json.load(f).get("TunnelID", "")
        except Exception:
            current = ""
    if current != cred["TunnelID"]:
        with open(CRED_FILE, "w", encoding="utf-8") as f:
            json.dump(cred, f)
        os.chmod(CRED_FILE, 0o600)


def _ingress_config(tunnel_id: str, routes: list[dict], protocol: str,
                    edge_ip_version: str) -> str:
    """由本地路由表生成 cloudflared 配置文件（ingress 语义）。

    routes: [{"hostname": str, "service": str, "no_tls_verify": bool}]
    末条 catch-all 返回 404（cloudflared 要求）。
    凭据文件路径用本应用真实落盘路径（正斜杠写法容器/桌面通用，
    硬编码 /data 在桌面包上会让 cloudflared 读不到凭据）。
    """
    cred_yaml = CRED_FILE.replace("\\", "/")
    lines = [
        f"tunnel: {tunnel_id}",
        f"credentials-file: {cred_yaml}",
        f"protocol: {protocol}",
        f"edge-ip-version: {edge_ip_version}",
        "ingress:",
    ]
    for r in routes:
        lines.append(f"  - hostname: {r['hostname']}")
        svc = r["service"]
        if r.get("no_tls_verify") and svc.startswith("https://"):
            lines.append(f"    originRequest: {{ noTLSVerify: true }}")
        lines.append(f"    service: {svc}")
    lines.append("  - service: http_status:404")
    return "\n".join(lines) + "\n"


def _watch_loop(tunnel_id: str, mode: str, restart_cmd: list[str]):
    """守护循环：进程退出且未收到停止指令时按退避重启。"""
    global _proc, _running_tunnel
    attempt = 0
    while True:
        code = _proc.wait()
        _log(f"cloudflared 退出，exit={code}")
        with _lock:
            _running_tunnel = ""
        if _stop_flag:
            _log("已手动停止，不再重启")
            return
        delay = RESTART_BACKOFF[min(attempt, len(RESTART_BACKOFF) - 1)]
        attempt += 1
        _log(f"{delay} 秒后自动重启（第 {attempt} 次）")
        time.sleep(delay)
        try:
            _proc = subprocess.Popen(
                restart_cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True,
            )
            with _lock:
                _running_tunnel = tunnel_id
            _log(f"cloudflared 已重启（pid={_proc.pid}）")
            _drain(_proc)
        except OSError as e:
            _log(f"重启失败：{e}")


def _drain(proc: subprocess.Popen):
    """后台线程持续读取子进程输出进日志环。"""
    def pump():
        for line in proc.stdout:
            _log(line.rstrip())
    threading.Thread(target=pump, daemon=True).start()


def start(tunnel_id: str, mode: str = "local", token: str = "",
          routes: list[dict] | None = None, protocol: str = "http2",
          edge_ip_version: str = "auto") -> dict:
    """启动连接器。已在运行时返回当前状态不重复拉起。"""
    global _proc, _running_tunnel, _stop_flag
    with _lock:
        if _proc is not None and _proc.poll() is None:
            return {"running": True, "tunnel_id": _running_tunnel, "already": True}
        _stop_flag = False

        if mode == "token":
            if not token:
                raise ValueError("token 模式需要提供 Tunnel Token")
            cmd = [CLOUDFLARED_BIN, "tunnel", "--no-autoupdate", "run",
                   "--token", token]
        else:
            if token:
                _write_credentials(token)
            with open(INGRESS_FILE, "w", encoding="utf-8") as f:
                f.write(_ingress_config(tunnel_id, routes or [], protocol,
                                        edge_ip_version))
            cmd = [CLOUDFLARED_BIN, "tunnel", "--no-autoupdate",
                   "--config", INGRESS_FILE, "run", tunnel_id]

        # 日志只记骨架，token 模式的凭据参数不进日志
        logged_cmd = [
            c if not (mode == "token" and c == token) else "***"
            for c in cmd
        ]
        _log(f"启动 cloudflared：{' '.join(shlex.quote(c) for c in logged_cmd)}")
        _proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        _running_tunnel = tunnel_id
        _drain(_proc)

    global _watchdog
    restart_cmd = list(cmd)
    _watchdog = threading.Thread(
        target=_watch_loop, args=(tunnel_id, mode, restart_cmd), daemon=True)
    _watchdog.start()
    return {"running": True, "tunnel_id": tunnel_id}


def stop() -> dict:
    """停止连接器：置停止位后终止进程，守护循环不再拉起。"""
    global _proc, _running_tunnel, _stop_flag
    _stop_flag = True
    with _lock:
        if _proc is not None and _proc.poll() is None:
            _proc.terminate()
            try:
                _proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                _proc.kill()
                _proc.wait(timeout=5)
        _running_tunnel = ""
    _log("cloudflared 已停止")
    return status()


def auto_start_enabled() -> bool:
    """开机自连判定：auto_start=1 且本地存在 ingress 配置时由 main 启动时调用。"""
    return os.path.exists(INGRESS_FILE) and os.environ.get("SPECUS_NO_AUTOSTART") != "1"
