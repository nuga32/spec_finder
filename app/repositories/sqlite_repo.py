# -*- coding: utf-8 -*-
"""SQLite-репозиторий: схема v2, миграция, дифф-синк с суммированием, единицы из примечания."""
import os
import logging
import sqlite3
import sqlite_chronicle
from datetime import datetime, timezone

from app.repositories.base import InventoryRepository
from app.domain.models import Specification, aggregate_rows, norm_name

log = logging.getLogger("specfinder")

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
    quantity_raw TEXT NOT NULL DEFAULT '',
    quantity_value REAL,
    quantity_unit TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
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
    synced_at TEXT NOT NULL, source_file TEXT, mode TEXT, rows_saved INTEGER, status TEXT
);
CREATE TABLE IF NOT EXISTS spec_documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    spec_path TEXT NOT NULL, doc_path TEXT NOT NULL, doc_type TEXT NOT NULL DEFAULT '',
    UNIQUE(spec_path, doc_path)
);
CREATE INDEX IF NOT EXISTS idx_specdoc_spec ON spec_documents(spec_path);
CREATE VIEW IF NOT EXISTS v_where_used AS
SELECT part_designation AS "Обозначение", part_name AS "Наименование",
       parent_designation AS "Родитель", quantity_raw AS "Количество",
       quantity_value AS "Количество_число", quantity_unit AS "Единица",
       note AS "Примечание", section AS "Раздел", source_file AS "Файл"
FROM usage ORDER BY part_designation, parent_designation;
CREATE VIEW IF NOT EXISTS v_spec_content AS
SELECT parent_designation AS "Родитель", section AS "Раздел",
       part_designation AS "Обозначение", part_name AS "Наименование",
       quantity_raw AS "Количество", note AS "Примечание"
FROM usage ORDER BY parent_designation, section, part_designation;
CREATE VIEW IF NOT EXISTS v_stats AS
SELECT (SELECT COUNT(*) FROM usage) AS "Позиций",
       (SELECT COUNT(DISTINCT parent_designation) FROM usage) AS "Спецификаций",
       (SELECT COUNT(*) FROM parts) AS "Деталей",
       (SELECT MAX(synced_at) FROM sync_log WHERE status='ok') AS "Последнее_обновление";
"""

class SQLiteRepository(InventoryRepository):
    def __init__(self, db_path: str):
        self.db_path = db_path
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")

    def init_schema(self) -> None:
        for v in ("v_where_used", "v_spec_content", "v_stats"):
            self.conn.execute(f"DROP VIEW IF EXISTS {v}")
        self.conn.executescript(SCHEMA_SQL)
        cols = {r[1] for r in self.conn.execute("PRAGMA table_info(usage)")}
        if "quantity" in cols and "quantity_raw" not in cols:
            self._migrate_v1_to_v2()
        self.conn.execute("PRAGMA user_version=2")
        self.conn.commit()
        sqlite_chronicle.enable_chronicle(self.conn, "parts")
        self.conn.commit()
        self.conn.execute("""
        CREATE VIEW IF NOT EXISTS v_parts_with_time AS
        SELECT t.id, t.designation, t.name,
            datetime(c.__added_ms/1000,'unixepoch','localtime') AS created_at,
            datetime(c.__updated_ms/1000,'unixepoch','localtime') AS updated_at
        FROM parts AS t LEFT JOIN _chronicle_parts AS c ON c.id=t.id;
        """)
        self.conn.commit()

    def _migrate_v1_to_v2(self) -> None:
        try:
            cur = self.conn.cursor()
            cur.execute("ALTER TABLE usage RENAME COLUMN quantity TO quantity_raw")
            cur.execute("ALTER TABLE usage ADD COLUMN quantity_value REAL")
            cur.execute("ALTER TABLE usage ADD COLUMN quantity_unit TEXT NOT NULL DEFAULT ''")
            cur.execute("ALTER TABLE usage ADD COLUMN note TEXT NOT NULL DEFAULT ''")
            rows = cur.execute(
                "SELECT parent_designation,part_designation,part_name,quantity_raw,section,source_file FROM usage").fetchall()
            by_parent = {}
            for parent, d, n, q, sec, src in rows:
                by_parent.setdefault(parent, []).append((d, n, q, "", sec, src))
            cur.execute("DELETE FROM usage")
            for parent, items in by_parent.items():
                src = items[0][5]
                for d, n, v, u, raw, note, sec, warn in aggregate_rows([(d, n, q, nt, s) for d, n, q, nt, s, _ in items]):
                    cur.execute(
                        """INSERT INTO usage (parent_designation,part_designation,part_name,quantity_raw,
                           quantity_value,quantity_unit,note,section,source_file) VALUES (?,?,?,?,?,?,?,?,?)""",
                        (parent, d, n, raw, v, u, note, sec, src))
            parts = cur.execute("SELECT id,designation,name FROM parts ORDER BY id").fetchall()
            keep, dup = {}, []
            for pid, d, n in parts:
                key = (d, norm_name(n))
                if key in keep: dup.append(pid)
                else: keep[key] = pid
            for pid in dup: cur.execute("DELETE FROM parts WHERE id=?", (pid,))
            for (d, nn), pid in keep.items(): cur.execute("UPDATE parts SET name=? WHERE id=?", (nn, pid))
            self.conn.commit()
            log.info("Миграция схемы v1->v2 выполнена")
        except sqlite3.Error:
            self.conn.rollback(); raise

    def save_specification(self, spec: Specification) -> int:
        try:
            cur = self.conn.cursor()
            agg = aggregate_rows([(r.designation, r.name, r.quantity_raw, r.note, r.section) for r in spec.rows])
            new_keys, saved = set(), 0
            for d, n, v, u, raw, note, sec, warn in agg:
                if d or n:
                    cur.execute("INSERT OR IGNORE INTO parts (designation,name) VALUES (?,?)", (d, n))
                cur.execute(
                    """INSERT INTO usage (parent_designation,part_designation,part_name,quantity_raw,
                       quantity_value,quantity_unit,note,section,source_file) VALUES (?,?,?,?,?,?,?,?,?)
                       ON CONFLICT(parent_designation,part_designation,part_name,section)
                       DO UPDATE SET quantity_raw=excluded.quantity_raw, quantity_value=excluded.quantity_value,
                                     quantity_unit=excluded.quantity_unit, note=excluded.note,
                                     source_file=excluded.source_file""",
                    (spec.parent_designation, d, n, raw, v, u, note, sec, spec.source_file))
                new_keys.add((d, n, sec)); saved += 1
                if warn: log.warning("%s: %s / %s [%s] — %s", spec.parent_designation, d, n, sec, warn)
            cur.execute("SELECT id,part_designation,part_name,section FROM usage WHERE parent_designation=?",
                        (spec.parent_designation,))
            for rid, d, n, sec in cur.fetchall():
                if (d, n, sec) not in new_keys:
                    cur.execute("DELETE FROM usage WHERE id=?", (rid,))
            cur.execute("DELETE FROM spec_documents WHERE spec_path=?", (spec.source_file,))
            for p in spec.attached_docs:
                cur.execute("INSERT OR IGNORE INTO spec_documents (spec_path,doc_path,doc_type) VALUES (?,?,?)",
                            (spec.source_file, p, os.path.splitext(p)[1].lower().lstrip(".")))
            self.conn.commit()
            return saved
        except sqlite3.Error:
            self.conn.rollback(); raise

    def log_sync(self, source_file, mode, rows, status) -> None:
        try:
            self.conn.execute(
                "INSERT INTO sync_log (synced_at,source_file,mode,rows_saved,status) VALUES (?,?,?,?,?)",
                (datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"), source_file, mode, rows, status))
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
        try: self.conn.close()
        except Exception: pass