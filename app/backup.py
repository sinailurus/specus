# -*- coding: utf-8 -*-
"""数据备份 / 导入 / 回滚。

导出包结构（zip）：
  manifest.json   {"schema_version": 1, "app_version", "exported_at", "sensitive": bool}
  specus.db       SQLite 库快照（sensitive=False 时已剔除凭据）

导入语义（覆盖式）：
  routes          整表替换（按现库列交集读包，兼容旧版本导出包）
  settings        按 key UPSERT（包里没有的 key 保留本地现状）
  connector_state 整表替换
  credentials     密文依赖本机 secret.key 加密：逐行尝试解密验证，失败则丢弃
                  （换机导入时凭据解不开即视为「待重新授权」，填回 Token 即可）
导入前自动留档（仅保留最近一次）→ 支持一键回滚。
secret.key（会话密钥）永不进包。
"""
import datetime
import io
import json
import os
import sqlite3
import tempfile
import zipfile

from .db import DATA_DIR

SCHEMA_VERSION = 1

ROLLBACK_DIR = os.path.join(DATA_DIR, "import-rollback")
ROLLBACK_FILE = os.path.join(ROLLBACK_DIR, "pre-import.zip")


# 始终不进备份的 settings key：面板密码哈希（PBKDF2，防弱密码被离线爆破）
# 与会话纪元（跨机恢复后本地重登一次即可）。恢复后无密码哈希 = 回退部署初始密码，
# 与「忘记密码」重置开关的兜底行为一致。
BACKUP_EXCLUDED_SETTINGS_KEYS = ("auth_password_hash",)


def _snapshot_db_bytes(strip_sensitive: bool) -> bytes:
    """用 sqlite backup API 取一致性快照；strip_sensitive 时清空凭据表，
    并始终剔除面板密码哈希（不随备份离开本机数据目录）。"""
    src = sqlite3.connect(os.path.join(DATA_DIR, "specus.db"), timeout=10)
    fd, tmp_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        dst = sqlite3.connect(tmp_path)
        try:
            src.backup(dst)
        finally:
            dst.close()
        dst = sqlite3.connect(tmp_path)
        try:
            if strip_sensitive:
                dst.execute("DELETE FROM credentials")
            placeholders = ",".join("?" * len(BACKUP_EXCLUDED_SETTINGS_KEYS))
            dst.execute(f"DELETE FROM settings WHERE key IN ({placeholders})",
                        BACKUP_EXCLUDED_SETTINGS_KEYS)
            dst.commit()
        finally:
            dst.close()
        with open(tmp_path, "rb") as f:
            return f.read()
    finally:
        src.close()
        try:
            os.unlink(tmp_path)
        except OSError:
            pass


def _pack_zip(sensitive: bool, strip_sensitive: bool = False) -> bytes:
    """打包完整备份。strip_sensitive=True 时剔除凭据（用户未勾选「含凭据」）。

    内部回滚快照传 (True, False)：内部档永远保全量，回滚必须完整。
    """
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        manifest = {
            "schema_version": SCHEMA_VERSION,
            "app_version": datetime.datetime.utcnow().isoformat(timespec="seconds") + "Z",
            "exported_at": datetime.datetime.utcnow().isoformat(timespec="seconds") + "Z",
            "sensitive": bool(sensitive),
        }
        z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        z.writestr("specus.db", _snapshot_db_bytes(strip_sensitive=strip_sensitive))
    return buf.getvalue()


def export_bytes(sensitive: bool) -> bytes:
    """用户导出：sensitive=True 保留凭据密文；False 剔除。"""
    return _pack_zip(sensitive=sensitive, strip_sensitive=not sensitive)


def has_rollback() -> bool:
    return os.path.isfile(ROLLBACK_FILE)


def _restore_db(db_bytes: bytes) -> dict:
    """逻辑还原：routes / connector_state 整表替换，settings 按 key UPSERT，
    credentials 逐行解密验证后还原（解不开的丢弃并计数）。"""
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    try:
        with open(tmp.name, "wb") as f:
            f.write(db_bytes)
        tmp.close()
        try:
            src = sqlite3.connect(tmp.name)
            src.row_factory = sqlite3.Row
            tables = {r[0] for r in src.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
        except sqlite3.DatabaseError:
            raise ValueError("备份包数据库不是有效的 SQLite 文件") from None
        if not {"settings", "routes"} <= tables:
            raise ValueError("备份包数据库结构不符（缺少核心表）")
        src_routes = [dict(r) for r in src.execute("SELECT * FROM routes")]
        src_states = []
        if "connector_state" in tables:
            src_states = [dict(r) for r in src.execute("SELECT * FROM connector_state")]
        src_settings = src.execute("SELECT key, value FROM settings").fetchall()
        src_creds = []
        if "credentials" in tables:
            src_creds = [dict(r) for r in src.execute("SELECT * FROM credentials")]

        from .db import db
        restored_creds = dropped_creds = 0
        with db() as conn:
            dst_cols = [r[1] for r in conn.execute("PRAGMA table_info(routes)")]
            conn.execute("DELETE FROM routes")
            for row in src_routes:
                cols = [c for c in row.keys() if c in dst_cols]
                ph = ",".join("?" * len(cols))
                conn.execute(
                    f"INSERT INTO routes ({','.join(cols)}) VALUES ({ph})",
                    [row[c] for c in cols])
            conn.execute("DELETE FROM connector_state")
            for row in src_states:
                cols = [c for c in row.keys() if c in [r[1] for r in
                        conn.execute("PRAGMA table_info(connector_state)")]]
                ph = ",".join("?" * len(cols))
                conn.execute(
                    f"INSERT INTO connector_state ({','.join(cols)}) VALUES ({ph})",
                    [row[c] for c in cols])
            for srow in src_settings:
                conn.execute(
                    "INSERT INTO settings(key, value) VALUES(?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (srow["key"], srow["value"]),
                )
            conn.execute("DELETE FROM credentials")
            from . import secrets as creds
            for row in src_creds:
                try:
                    creds.decrypt(row["enc_value"])
                except ValueError:
                    dropped_creds += 1
                    continue
                cols = [c for c in row.keys() if c in
                        [r[1] for r in conn.execute("PRAGMA table_info(credentials)")]]
                ph = ",".join("?" * len(cols))
                conn.execute(
                    f"INSERT INTO credentials ({','.join(cols)}) VALUES ({ph})",
                    [row[c] for c in cols])
                restored_creds += 1
        src.close()
        return {
            "routes": len(src_routes),
            "settings": len(src_settings),
            "credentials_restored": restored_creds,
            "credentials_dropped": dropped_creds,
        }
    finally:
        try:
            os.unlink(tmp.name)
        except OSError:
            pass


def _open_backup(data: bytes):
    """校验并打开备份包，返回 (zipfile, manifest)。结构不符抛 ValueError。"""
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise ValueError("不是有效的 zip 文件")
    names = set(zf.namelist())
    if "manifest.json" not in names or "specus.db" not in names:
        raise ValueError("缺少 manifest.json 或 specus.db，不是 Specus 备份包")
    # 解压后大小上限，防 zip 炸弹（小压缩包解出超大文件占满磁盘）
    for info in zf.infolist():
        if info.file_size > 256 * 1024 * 1024:
            raise ValueError(f"备份包含超大文件（{info.filename} 解压后超过 256MB）")
    try:
        manifest = json.loads(zf.read("manifest.json"))
    except json.JSONDecodeError:
        raise ValueError("manifest.json 解析失败")
    if manifest.get("schema_version") is None or manifest.get("schema_version") > SCHEMA_VERSION:
        raise ValueError(f"备份包 schema 版本不符（{manifest.get('schema_version')}）")
    return zf, manifest


def import_zip_bytes(data: bytes) -> dict:
    """覆盖式导入。导入前自动留档（覆盖旧档，只保留最近一次可回滚）。
    导入会覆盖隧道路由等数据，导入前请确认连接器状态（服务端会先停止连接器）。"""
    zf, manifest = _open_backup(data)
    db_bytes = zf.read("specus.db")
    os.makedirs(ROLLBACK_DIR, exist_ok=True)
    with open(ROLLBACK_FILE, "wb") as f:
        f.write(_pack_zip(sensitive=True, strip_sensitive=False))
    stats = _restore_db(db_bytes)
    return {
        "ok": True,
        "sensitive": bool(manifest.get("sensitive")),
        "exported_at": manifest.get("exported_at", ""),
        **stats,
        "rollback_available": True,
    }


def rollback() -> dict:
    """一键回滚到最近一次导入前的状态；回滚后快照作废。"""
    if not has_rollback():
        raise ValueError("没有可回滚的导入存档")
    with open(ROLLBACK_FILE, "rb") as f:
        data = f.read()
    zf, _manifest = _open_backup(data)
    stats = _restore_db(zf.read("specus.db"))
    try:
        os.remove(ROLLBACK_FILE)
    except OSError:
        pass
    return {"ok": True, **stats, "rollback_available": False}
