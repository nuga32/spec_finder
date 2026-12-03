# -*- coding: utf-8 -*-
"""SQLite-реализация репозитория."""
import sqlite3
import sqlite_chronicle
from datetime import datetime, timezone

from app.repositories.base import InventoryRepository
from app.domain.models import Specification, aggregate_rows, norm_name


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS parts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    designation TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL DEFAULT '',
    UNIQUE(designation, name)
);

CREATE TABLE IF NOT EXISTS usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    parent_designation TEXT NOT NULL,
    part_designation TEXT NOT NULL DEFAULT '',
    part_name TEXT NOT NULL DEFAULT '',
    quantity TEXT NOT NULL DEFAULT '',
    section TEXT NOT NULL DEFAULT '',
    source_file TEXT,
    UNIQUE(parent_designation, part_designation, part_name, section)
);

CREATE INDEX IF NOT EXISTS idx_usage_part     ON usage(part_designation);
CREATE INDEX IF NOT EXISTS idx_usage_partname ON usage(part_name);
CREATE INDEX IF NOT EXISTS idx_usage_parent   ON usage(parent_designation);
CREATE INDEX IF NOT EXISTS idx_usage_section  ON usage(section);

CREATE TABLE IF NOT EXISTS sync_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    synced_at TEXT NOT NULL,
    source_file TEXT,
    mode TEXT,
    rows_saved INTEGER,
    status TEXT
);

CREATE VIEW IF NOT EXISTS v_where_used AS
SELECT part_designation AS "Обозначение",
       part_name        AS "Наименование",
       parent_designation AS "Родитель",
       quantity         AS "Количество",
       section          AS "Раздел",
       source_file      AS "Файл"
FROM usage
ORDER BY part_designation, parent_designation;

CREATE VIEW IF NOT EXISTS v_spec_content AS
SELECT parent_designation AS "Родитель",
       section          AS "Раздел",
       part_designation AS "Обозначение",
       part_name        AS "Наименование",
       quantity         AS "Количество"
FROM usage
ORDER BY parent_designation, section, part_designation;

CREATE VIEW IF NOT EXISTS v_stats AS
SELECT (SELECT COUNT(*) FROM usage) AS "Позиций",
       (SELECT COUNT(DISTINCT parent_designation) FROM usage) AS "Спецификаций",
       (SELECT COUNT(*) FROM parts) AS "Деталей",
       (SELECT MAX(synced_at) FROM sync_log WHERE status='ok') AS "Последнее_обновление";

CREATE TABLE IF NOT EXISTS specs (
    path TEXT PRIMARY KEY,
    parent_designation TEXT NOT NULL DEFAULT '',
    file_mtime REAL, synced_at TEXT,
    rows_count INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT ''
);
"""


class SQLiteRepository(InventoryRepository):
    def __init__(self, db_path: str):
        self.db_path = db_path
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.create_function("PYLOWER", 1, lambda s: (s or "").lower())

    def init_schema(self) -> None:
        self.conn.executescript(SCHEMA_SQL)
        self.conn.commit()

        sqlite_chronicle.enable_chronicle(self.conn, 'parts')
        self.conn.commit()

        self.conn.execute("""
        CREATE VIEW IF NOT EXISTS v_parts_with_time AS
        SELECT
            t.id,
            t.designation,
            t.name,
            datetime(c.__added_ms   / 1000, 'unixepoch', 'localtime') AS created_at,
            datetime(c.__updated_ms / 1000, 'unixepoch', 'localtime') AS updated_at
        FROM parts AS t
        LEFT JOIN _chronicle_parts AS c ON c.id = t.id;
        """)
        self.conn.commit()

    def save_specification(self, spec: Specification) -> int:
        try:
            cur = self.conn.cursor()
            saved = 0
            for r in spec.rows:
                d = (r.designation or "").strip()
                n = (r.name or "").strip()
                q = (r.quantity or "").strip()
                sec = (r.section or "").strip()

                if d or n:
                    cur.execute(
                        "INSERT OR IGNORE INTO parts (designation, name) VALUES (?, ?)",
                        (d, n),
                    )
                cur.execute(
                    """INSERT INTO usage
                       (parent_designation, part_designation, part_name,
                        quantity, section, source_file)
                       VALUES (?, ?, ?, ?, ?, ?)
                       ON CONFLICT(parent_designation, part_designation, part_name, section)
                       DO UPDATE SET
                           quantity = excluded.quantity,
                           source_file = excluded.source_file""",
                    (spec.parent_designation, d, n, q, sec, spec.source_file),
                )
                saved += 1
            self.conn.commit()
            return saved
        except sqlite3.Error:
            self.conn.rollback()
            raise

    def log_sync(self, source_file: str, mode: str, rows: int, status: str) -> None:
        try:
            cur = self.conn.cursor()
            cur.execute(
                """INSERT INTO sync_log (synced_at, source_file, mode, rows_saved, status)
                   VALUES (?, ?, ?, ?, ?)""",
                (datetime.now().isoformat(timespec="seconds"),
                 source_file, mode, rows, status),
            )
            self.conn.commit()
        except sqlite3.Error:
            self.conn.rollback()

    def get_stats(self) -> dict:
        cur = self.conn.cursor()
        cur.execute("SELECT COUNT(*) FROM usage"); u = cur.fetchone()[0]
        cur.execute("SELECT COUNT(DISTINCT parent_designation) FROM usage"); p = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM parts"); pt = cur.fetchone()[0]
        return {"usage": u, "parents": p, "parts": pt}

    def close(self) -> None:
        try:
            self.conn.close()
        except Exception:
            pass

    def get_spec_mtime(self, path):
        r = self.conn.execute("SELECT file_mtime FROM specs WHERE path=?", (path,)).fetchone()
        return r[0] if r else None

    def upsert_spec(self, path, parent, mtime, rows, status):
        self.conn.execute(
            """INSERT INTO specs (path,parent_designation,file_mtime,synced_at,rows_count,status)
               VALUES (?,?,?,?,?,?)
               ON CONFLICT(path) DO UPDATE SET parent_designation=excluded.parent_designation,
                 file_mtime=excluded.file_mtime, synced_at=excluded.synced_at,
                 rows_count=excluded.rows_count, status=excluded.status""",
            (path, parent, mtime, datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"), rows, status))
        self.conn.commit()

    def rebuild(self) -> None:
        cur = self.conn.cursor()
        for (n,) in cur.execute("SELECT name FROM sqlite_master WHERE type='view'").fetchall():
            cur.execute(f"DROP VIEW IF EXISTS {n}")
        for (n,) in cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall():
            cur.execute(f"DROP TABLE IF EXISTS {n}")
        self.conn.commit()
        self.init_schema()

    def search_parts(self, q, limit=300):
        q = (q or "").strip().lower()
        if not q:
            return []
        like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        return self.conn.execute(
            """SELECT p.designation, p.name,
                      (SELECT COUNT(*) FROM usage u
                       WHERE u.part_designation=p.designation AND u.part_name=p.name) AS cnt
               FROM parts p
               WHERE PYLOWER(p.designation) LIKE ? ESCAPE '\\'
                  OR PYLOWER(p.name) LIKE ? ESCAPE '\\'
               ORDER BY p.designation, p.name LIMIT ?""",
            (like, like, limit)).fetchall()

    def get_where_used(self, designation, name):
        return self.conn.execute(
            """SELECT parent_designation, section, quantity_raw, quantity_unit, note, source_file
               FROM usage WHERE part_designation=? AND part_name=?
               ORDER BY parent_designation, section""", (designation, name)).fetchall()

    def get_spec_documents(self, spec_path):
        return self.conn.execute(
            "SELECT doc_path, doc_type FROM spec_documents WHERE spec_path=? ORDER BY doc_type, doc_path",
            (spec_path,)).fetchall()