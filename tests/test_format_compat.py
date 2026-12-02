# -*- coding: utf-8 -*-
"""格式兼容承诺：最老正式版存下的库，当前版本必须能直接打开并平滑升级。

tests/fixtures/ 下每个 format-* 目录是一份冻结的旧格式样本，来源见目录内 README，文件不许改。
做法：用旧建表语句造库 → 写入虚构样本数据 → 跑当前 init_db()（模拟旧库被新版本启动）
     → 断言新列 / 新表补齐、旧数据原样、库完整、重复执行幂等。
运行：python tests/test_format_compat.py
"""
import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = tempfile.mkdtemp(prefix="specus_fmtcompat_")
os.environ["DATA_DIR"] = TMP  # 必须在 import app.db 之前：DATA_DIR 在导入时读取

from app import db as appdb  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures"
DB = Path(TMP) / "specus.db"
NEW_COLS = {'routes': ['paused', 'note']}
NEW_TABLES = []
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS  " if ok else "FAIL  ") + name + ("" if ok else f"   <- {detail}"))


def run_case(case_dir: Path):
    if DB.exists():
        DB.unlink()
    conn = sqlite3.connect(DB)
    conn.executescript((case_dir / "schema.sql").read_text(encoding="utf-8"))
    conn.executescript((case_dir / "seed.sql").read_text(encoding="utf-8"))
    conn.commit()
    conn.close()

    appdb.init_db()   # 模拟：旧库被新版本启动
    appdb.init_db()   # 幂等：重复执行不应报错

    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    for table, cols in NEW_COLS.items():
        have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        for c in cols:
            check(f"[{case_dir.name}] {table}.{c} 已补齐", c in have)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for t in NEW_TABLES:
        check(f"[{case_dir.name}] 新表 {t} 已建出", t in tables)
    check("旧数据行数不变", conn.execute("SELECT COUNT(*) FROM routes").fetchone()[0] == 1)
    row = conn.execute("SELECT hostname, paused, note FROM routes WHERE id=1").fetchone()
    check("旧数据字段原样 + 新列取默认值", tuple(row) == ("app.example.com", 0, ""), str(row))
    check(f"[{case_dir.name}] integrity_check", conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok")
    conn.close()


try:
    for case in sorted(p for p in FIXTURES.iterdir() if p.is_dir() and p.name.startswith("format-")):
        run_case(case)
finally:
    shutil.rmtree(TMP, ignore_errors=True)

print(f"\n结果：{sum(results)}/{len(results)} 通过")
sys.exit(0 if all(results) else 1)
