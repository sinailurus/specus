# -*- coding: utf-8 -*-
"""Specus 桌面启动器（PyInstaller 入口，结构照抄 SubDeck run_exe.py 定稿）。

设计给「不会 Docker / 不会命令行」的用户：
双击运行 → 读配置 → 端口预检 → 起服务 → 自动打开浏览器。
配置优先级：命令行参数 > specus.ini > 环境变量 > 默认值。

关闭本窗口或 Ctrl+C 即停止服务。
cloudflared 连接器二进制随包内置（bin/ 目录），启动器自动探测并注入；
包内没有时回退 PATH 中的 cloudflared。
"""
import argparse
import configparser
import os
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path

IS_FROZEN = getattr(sys, "frozen", False)

# exe 所在目录（用户文件锚定 exe 旁）；程序资源目录（onefile 解包在临时目录）
BASE_DIR = Path(sys.executable).resolve().parent if IS_FROZEN else Path(__file__).resolve().parent
RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", "")) if IS_FROZEN else Path(__file__).resolve().parent
INI_PATH = BASE_DIR / "specus.ini"

DEFAULT_PORT = 8320

INI_TEMPLATE = """\
# ============================================
#  Specus 配置文件
#  改完保存，重新启动 Specus 生效
# ============================================

# 数据目录：数据库、加密密钥、备份都存在这里。
# 留空 = 本文件旁边的 data 文件夹。
# 想放到别处就写完整路径，例如 D:\\SpecusData
# （换目录=搬家：把整个 data 文件夹复制过去即可，数据不会丢）
data_dir =

# 访问密码：设了之后，打开页面都要先输这个密码。
# 面板会经隧道暴露公网，建议设置 12 位以上随机字符。
# 留空 = 不启用（仅建议本机自用场景）。
password =

# 端口：留空 = 8320。若被其他程序占用，会自动顺延到 8321 并在窗口提示。
port =

# 忘记面板密码时：加一行 reset_password = 1 重启，清除面板内设置的密码，
# 回退用上面的 password 登录；恢复后记得删掉这一行再重启（详见使用说明）
reset_password =
"""


def ensure_ini() -> Path:
    """exe 旁没有配置文件则生成中文注释模板（删除后再次启动会自动重建）。"""
    if not INI_PATH.exists():
        INI_PATH.write_text(INI_TEMPLATE, encoding="utf-8")
    return INI_PATH


def read_ini() -> dict:
    """解析 specus.ini，字段缺失时回退默认，避免配置问题导致启动失败。

    模板不带节头，而 configparser 对节头之前的裸键值对直接抛
    MissingSectionHeaderError（并非归入 DEFAULT 节），因此读前自动补一行
    节头；带显式 [Specus] 节头的文件不受影响。解析异常不再静默，打印提示。"""
    out = {"data_dir": "", "password": "", "port": "", "reset_password": ""}
    try:
        text = INI_PATH.read_text(encoding="utf-8") if INI_PATH.exists() else ""
    except OSError:
        text = ""
    if text and not text.lstrip().startswith("["):
        text = "[Specus]\n" + text
    if text.strip():
        try:
            cp = configparser.ConfigParser()
            cp.read_string(text)
            section = cp["Specus"] if cp.has_section("Specus") else cp.defaults()
            for k in out:
                out[k] = (section.get(k) or "").strip()
        except configparser.Error as e:
            print(f"[提示] specus.ini 解析失败，本次按默认配置启动：{e}")
    return out


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Specus 桌面启动器")
    p.add_argument("--data-dir", dest="data_dir", default="", help="数据目录（覆盖 specus.ini）")
    p.add_argument("--password", default="", help="访问密码（覆盖 specus.ini）")
    p.add_argument("--port", type=int, default=0, help="端口（覆盖 specus.ini）")
    return p.parse_args()


def resolve_settings(cfg: dict, args: argparse.Namespace) -> dict:
    """命令行参数 > ini > 环境变量 > 默认值。返回最终生效配置。"""
    data_dir = args.data_dir or cfg["data_dir"] or os.environ.get("DATA_DIR", "")
    password = args.password or cfg["password"] or os.environ.get("AUTH_PASSWORD", "")
    port = args.port or _to_int(cfg["port"]) or DEFAULT_PORT
    reset = (cfg.get("reset_password") or "").strip().lower() in ("1", "true", "yes")
    return {"data_dir": data_dir, "password": password, "port": port, "reset": reset}


def _to_int(v: str) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


def find_free_port(start: int, tries: int = 10) -> int:
    """端口被占用则顺延，最多试 10 个；全占则退回原端口交给报错提示。"""
    for p in range(start, start + tries):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("0.0.0.0", p))
                return p
            except OSError:
                continue
    return start


def lan_ip() -> str:
    """取本机局域网 IP（UDP connect 只查路由不发包），失败回退 127.0.0.1。"""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"


def resolve_cloudflared() -> str:
    """优先包内 bin/ 目录（随发行包内置），其次 PATH 中的 cloudflared。"""
    exe = "cloudflared.exe" if sys.platform == "win32" else "cloudflared"
    bundled = BASE_DIR / "bin" / exe
    if bundled.exists():
        return str(bundled)
    return "cloudflared"


def open_browser_when_ready(port: int) -> None:
    """轮询到服务端口可连接后再开浏览器，避免打开过早白屏。"""
    for _ in range(100):  # 最多等 20 秒
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.4):
                webbrowser.open(f"http://127.0.0.1:{port}")
                return
        except OSError:
            time.sleep(0.2)


def set_console_title(title: str) -> None:
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.kernel32.SetConsoleTitleW(title)
        except Exception:
            pass


def print_banner(s: dict, port: int, cf_path: str) -> None:
    ip = lan_ip()
    dd = s["data_dir"] or str(BASE_DIR / "data")
    print("=" * 56)
    print("  Specus 已启动")
    print("=" * 56)
    print(f"  本机访问      http://127.0.0.1:{port}")
    print(f"  手机/局域网   http://{ip}:{port}   （连同一个 WiFi）")
    print(f"  数据目录      {dd}")
    print(f"  访问密码      {'已启用' if s['password'] else '未启用'}")
    print(f"  连接器        {cf_path}")
    print("-" * 56)
    if not s["password"]:
        print("  [安全提示] 未设置密码：面板无需登录即可操作，且对局域网开放。")
        print("  仅建议本机自用；若在共用网络，请在 specus.ini 设置 password。")
        print("-" * 56)
    print("  关闭此窗口或按 Ctrl+C 即停止服务")
    print("=" * 56)


def main() -> None:
    ensure_ini()
    cfg = read_ini()
    args = parse_args()
    s = resolve_settings(cfg, args)

    port = find_free_port(s["port"])
    if port != s["port"]:
        print(f"[提示] 端口 {s['port']} 被占用，已自动改用 {port}")

    # 关键：db/auth/cloudflared 模块在 import 时读取环境变量，必须先设定再导入
    os.environ["DATA_DIR"] = s["data_dir"] or str(BASE_DIR / "data")
    os.environ["AUTH_PASSWORD"] = s["password"]
    if s["reset"]:
        os.environ["AUTH_PASSWORD_RESET"] = "1"
    cf_path = resolve_cloudflared()
    os.environ["CLOUDFLARED_BIN"] = cf_path
    if not Path(cf_path).exists() and cf_path != "cloudflared":
        print("[提示] 包内未找到 cloudflared，将尝试使用 PATH 中的 cloudflared")

    # 静态资源按相对路径读取：onefile 解包目录里有完整 static/
    os.chdir(RESOURCE_DIR)

    set_console_title(f"Specus 运行中 - 关闭此窗口即停止服务 (端口 {port})")
    print_banner(s, port, cf_path)

    threading.Thread(target=open_browser_when_ready, args=(port,), daemon=True).start()

    import uvicorn
    from app.main import app
    uvicorn.run(app, host="0.0.0.0", port=port, log_level="info")


if __name__ == "__main__":
    main()
