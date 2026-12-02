# -*- coding: utf-8 -*-
"""密码登录与签名 Cookie。

设计要点：
- 单用户自部署场景，无用户表；密码来源两级：面板设置（DB 哈希）> 环境变量初始值；
- 密码为空时关闭鉴权（纯内网场景）；
- 签名密钥持久化在数据目录，容器重启后登录态不失效；改密后轮换，旧会话全部失效；
- 取客户端 IP 时优先读 CF-Connecting-IP（经 CDN 时由其覆盖写入，不可伪造），
  不信任可任意伪造的 X-Forwarded-For。
"""
import hashlib
import hmac
import os
import time

from .db import DATA_DIR

COOKIE_NAME = "specus_token"
SESSION_DAYS = 30
SECRET_FILE = os.path.join(DATA_DIR, "secret.key")

AUTH_PASSWORD = os.environ.get("AUTH_PASSWORD", "").strip()

# 面板内设置的密码存 settings 表（加盐哈希），与 env 初始密码互不写回
PASSWORD_HASH_KEY = "auth_password_hash"
SESSION_EPOCH_KEY = "session_epoch"
PBKDF2_ITERATIONS = 200_000


def _reset_flag() -> bool:
    """AUTH_PASSWORD_RESET=1：忘记密码兜底开关（只认本机环境变量/ini）。"""
    return os.environ.get("AUTH_PASSWORD_RESET", "").strip().lower() in ("1", "true", "yes")


def _get_hash() -> str:
    from .db import db, get_setting
    with db() as conn:
        return get_setting(conn, PASSWORD_HASH_KEY, "")


def set_password_hash(password: str) -> None:
    """面板设置新密码：PBKDF2 加盐哈希落库，不落明文。"""
    salt = os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, PBKDF2_ITERATIONS)
    rec = f"pbkdf2${PBKDF2_ITERATIONS}${salt.hex()}${dk.hex()}"
    from .db import db, set_setting
    with db() as conn:
        set_setting(conn, PASSWORD_HASH_KEY, rec)


def _clear_password_hash() -> None:
    from .db import db
    with db() as conn:
        conn.execute("DELETE FROM settings WHERE key=?", (PASSWORD_HASH_KEY,))


def clear_custom_password_if_reset() -> None:
    """启动时执行重置开关：清除面板密码，回退环境变量初始值。"""
    if _reset_flag() and _get_hash():
        _clear_password_hash()


def auth_enabled() -> bool:
    return bool(_get_hash() or AUTH_PASSWORD)


def password_source() -> str:
    """密码来源：custom=面板设置，env=环境变量/ini 初始值，none=未启用。"""
    return "custom" if _get_hash() else ("env" if AUTH_PASSWORD else "none")


def _secret() -> bytes:
    """读取或首次生成签名密钥。"""
    os.makedirs(DATA_DIR, exist_ok=True)
    if os.path.exists(SECRET_FILE):
        with open(SECRET_FILE, "rb") as f:
            data = f.read().strip()
            if data:
                return data
    data = os.urandom(32).hex().encode()
    with open(SECRET_FILE, "wb") as f:
        f.write(data)
    os.chmod(SECRET_FILE, 0o600)
    return data


def _sign(payload: str) -> str:
    return hmac.new(_secret(), payload.encode(), hashlib.sha256).hexdigest()


def _session_epoch() -> int:
    """会话纪元：改密时 +1，旧令牌全部失效；不动 secret.key（凭据加密同源依赖）。"""
    from .db import db, get_setting
    with db() as conn:
        v = get_setting(conn, SESSION_EPOCH_KEY, "0")
    try:
        return int(v)
    except ValueError:
        return 0


def bump_session_epoch() -> None:
    from .db import db, get_setting, set_setting
    with db() as conn:
        set_setting(conn, SESSION_EPOCH_KEY, str(int(get_setting(conn, SESSION_EPOCH_KEY, "0")) + 1))


def make_token() -> str:
    """生成 {过期时间戳.会话纪元.签名} 格式的会话令牌。"""
    exp = int(time.time()) + SESSION_DAYS * 86400
    payload = f"{exp}.{_session_epoch()}"
    return f"{payload}.{_sign(payload)}"


def verify_token(token: str | None) -> bool:
    if not token or token.count(".") < 2:
        return False
    payload, sig = token.rsplit(".", 1)
    exp, _, epoch = payload.partition(".")
    if not (exp.isdigit() and epoch.isdigit()):
        return False
    if not hmac.compare_digest(sig, _sign(payload)):
        return False
    if int(epoch) != _session_epoch():
        return False  # 改密前的旧纪元令牌，一律拒绝
    return int(exp) > int(time.time())


def check_password(password: str) -> bool:
    """面板哈希优先；无面板密码时与 env 初始值常数时间比较，防时序侧信道。"""
    rec = _get_hash()
    if rec:
        try:
            _, iters, salt_hex, hash_hex = rec.split("$")
            dk = hashlib.pbkdf2_hmac(
                "sha256", password.encode(), bytes.fromhex(salt_hex), int(iters))
            return hmac.compare_digest(dk.hex(), hash_hex)
        except (ValueError, TypeError):
            return False
    return hmac.compare_digest(
        password.encode(), (AUTH_PASSWORD or "").encode()
    )
