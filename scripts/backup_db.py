#!/usr/bin/env python3
"""SQLite 在线热备份脚本（sqlite3.backup()，保留最近 30 份）。"""

from __future__ import annotations

import datetime as dt
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data" / "kaogong.db"
BACKUP_DIR = ROOT / "data" / "backups"
KEEP_COUNT = 30


def backup_db() -> Path:
    if not DB_PATH.is_file():
        raise FileNotFoundError(f"数据库不存在: {DB_PATH}")
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    dst_path = BACKUP_DIR / f"kaogong-{stamp}.db"
    src = sqlite3.connect(str(DB_PATH), timeout=15)
    dst = sqlite3.connect(str(dst_path), timeout=15)
    try:
        src.backup(dst)
        # 快速完整性自检
        chk = dst.execute("PRAGMA integrity_check").fetchone()[0]
        if chk != "ok":
            raise RuntimeError(f"备份完整性校验失败: {chk}")
    finally:
        dst.close()
        src.close()

    # 清理超出保留数量的旧备份
    backups = sorted(BACKUP_DIR.glob("kaogong-*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in backups[KEEP_COUNT:]:
        old.unlink(missing_ok=True)
    return dst_path


def main() -> int:
    out = backup_db()
    size_kb = out.stat().st_size / 1024
    print(f"备份成功 -> {out.name} ({size_kb:.1f} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
