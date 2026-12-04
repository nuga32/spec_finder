# -*- coding: utf-8 -*-
"""SQLite-репозиторий: схема v3, миграция, дифф-синк с суммированием, единицы из примечания."""
import os
import logging
import re
import sqlite3
import sqlite_chronicle
from datetime import datetime, timezone

from app.repositories.base import InventoryRepository
from app.domain.models import Specification, aggregate_rows, norm_name

log = logging.getLogger("specfinder")

TABLES_SQL = """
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
    source_file TEXT NOT NULL DEFAULT '',
    UNIQUE(source_file, part_designation, part_name, section)
);
CREATE INDEX IF NOT EXISTS idx_usage_source   ON usage(source_file);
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
CREATE TABLE IF NOT EXISTS specs (
    path TEXT PRIMARY KEY,
    parent_designation TEXT NOT NULL DEFAULT '',
    file_mtime REAL, synced_at TEXT,
    rows_count INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT ''
);
"""

VIEWS_SQL = """
CREATE VIEW IF NOT EXISTS v_where_used AS
SELECT part_designation AS "Обозначение", part_name AS "Наименование",
       parent_designation AS "Родитель", quantity_raw AS "Количество",
       quantity_value AS "Количество_число", quantity_unit AS "Единица",
       note AS "Примечание", section AS "Раздел", source_file AS "Файл"
FROM usage ORDER BY part_designation, parent_designation;
CREATE VIEW IF NOT EXISTS v_spec_content AS
SELECT parent_designation AS "Родитель",
       section          AS "Раздел",
       part_designation AS "Обозначение",
       part_name        AS "Наименование",
       quantity_raw     AS "Количество",
       note             AS "Примечание"
FROM usage
ORDER BY parent_designation,
         CASE section
             WHEN 'Документация'       THEN 1
             WHEN 'Сборочные единицы'  THEN 2
             WHEN 'Детали'             THEN 3
             WHEN 'Стандартные изделия' THEN 4
             WHEN 'Прочие изделия'     THEN 5
             WHEN 'Комплекты'          THEN 6
             WHEN 'Материалы'          THEN 7
             ELSE 8
         END,
         part_designation, part_name;
CREATE VIEW IF NOT EXISTS v_stats AS
SELECT (SELECT COUNT(*) FROM usage) AS "Позиций",
       (SELECT COUNT(DISTINCT parent_designation) FROM usage) AS "Спецификаций",
       (SELECT COUNT(*) FROM parts) AS "Деталей",
       (SELECT MAX(synced_at) FROM sync_log WHERE status='ok') AS "Последнее_обновление";
CREATE VIEW IF NOT EXISTS v_part_hierarchy AS
WITH RECURSIVE hier(leaf_d, leaf_n, sec, qty, src, parent0, cur, path, depth) AS (
    SELECT u.part_designation, u.part_name, u.section, u.quantity_raw,
           u.source_file, u.parent_designation, u.parent_designation,
           u.parent_designation, 1
    FROM usage u
    UNION ALL
    SELECT h.leaf_d, h.leaf_n, h.sec, h.qty, h.src, h.parent0,
           u.parent_designation,
           u.parent_designation || ' → ' || h.path,
           h.depth + 1
    FROM hier h
    JOIN usage u ON u.part_designation = h.cur
    WHERE h.depth < 10
      AND INSTR(' → ' || h.path || ' → ', ' → ' || u.parent_designation || ' → ') = 0
)
SELECT DISTINCT
       leaf_d  AS "Обозначение",
       leaf_n  AS "Наименование",
       cur     AS "Заказ",
       path    AS "Иерархия",
       parent0 AS "Родитель",
       sec     AS "Раздел",
       qty     AS "Количество",
       depth   AS "Уровень",
       src     AS "Файл_родителя"
FROM hier
WHERE depth >= 10
   OR NOT EXISTS (
       SELECT 1 FROM usage u2
       WHERE u2.part_designation = cur
         AND INSTR(' → ' || path || ' → ', ' → ' || u2.parent_designation || ' → ') = 0);
"""


def _pysearch(text, q, mode):
    if text is None or q is None or q == "":
        return 0
    case_sensitive = bool(mode & 1)
    whole_word = bool(mode & 2)
    use_regex = bool(mode & 4)
    if use_regex:
        try:
            return 1 if re.search(q, text, 0 if case_sensitive else re.IGNORECASE) else 0
        except re.error:
            return 0
    t = text if case_sensitive else text.lower()
    qq = q if case_sensitive else q.lower()
    if whole_word:
        return 1 if re.search(r"(?<!\w)" + re.escape(qq) + r"(?!\w)", t) else 0
    return 1 if qq in t else 0


class SQLiteRepository(InventoryRepository):
    def __init__(self, db_path: str):
        self.db_path = db_path
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.execute("PRAGMA busy_timeout=5000")
        self.conn.create_function("PYLOWER", 1, lambda s: (s or "").lower())
        self.conn.create_function("PYSEARCH", 3, _pysearch)
        self.conn.isolation_level = None

    def init_schema(self) -> None:
        for v in ("v_where_used", "v_spec_content", "v_stats", "v_parts_with_time",
                  "v_usage_with_time", "v_part_hierarchy"):
            self.conn.execute(f"DROP VIEW IF EXISTS {v}")
        self.conn.executescript(TABLES_SQL)
        cols = {r[1] for r in self.conn.execute("PRAGMA table_info(usage)")}
        if "quantity" in cols and "quantity_raw" not in cols:
            self._migrate_v1_to_v2()
        if not self._usage_key_has_source():
            self._migrate_usage_key()
        self.conn.execute("PRAGMA user_version=5")
        self.conn.commit()
        self.conn.executescript(VIEWS_SQL)
        sqlite_chronicle.enable_chronicle(self.conn, "parts")
        sqlite_chronicle.enable_chronicle(self.conn, "usage")
        self.conn.commit()
        self.conn.execute("""
        CREATE VIEW IF NOT EXISTS v_parts_with_time AS
        SELECT t.id, t.designation, t.name,
            datetime(c.__added_ms/1000,'unixepoch','localtime') AS created_at,
            datetime(c.__updated_ms/1000,'unixepoch','localtime') AS updated_at
        FROM parts AS t LEFT JOIN _chronicle_parts AS c ON c.id=t.id;
        """)
        self.conn.execute("""
        CREATE VIEW IF NOT EXISTS v_usage_with_time AS
        SELECT t.id, t.parent_designation, t.part_designation, t.part_name,
               t.section, t.quantity_raw,
               datetime(c.__added_ms/1000,'unixepoch','localtime') AS created_at,
               datetime(c.__updated_ms/1000,'unixepoch','localtime') AS updated_at
        FROM usage AS t LEFT JOIN _chronicle_usage AS c ON c.id=t.id;
        """)
        self.conn.commit()

    def _migrate_v1_to_v2(self) -> None:
        try:
            cur.execute("BEGIN")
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

    def _usage_key_has_source(self) -> bool:
        for row in self.conn.execute("PRAGMA index_list(usage)"):
            if row[2]:  # unique
                cols = [r[2] for r in self.conn.execute(f"PRAGMA index_info({row[1]})")]
                if "source_file" in cols:
                    return True
        return False

    def _migrate_usage_key(self) -> None:
        """usage: ключ (source_file, part_designation, part_name, section).
        Состав разных файлов с одинаковым обозначением больше не затирает друг друга."""
        try:
            cur = self.conn.cursor()
            cur.execute("BEGIN IMMEDIATE")
            has_chron = bool(cur.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='_chronicle_usage'").fetchone())
            chron = []
            if has_chron:
                chron = cur.execute(
                    "SELECT id,__added_ms,__updated_ms,__version,__deleted FROM _chronicle_usage").fetchall()
                sqlite_chronicle.disable_chronicle(self.conn, "usage")
            for idx in ("idx_usage_part", "idx_usage_partname", "idx_usage_parent",
                        "idx_usage_section", "idx_usage_source"):
                cur.execute(f"DROP INDEX IF EXISTS {idx}")
            cur.execute("ALTER TABLE usage RENAME TO usage_old")
            cur.execute("""CREATE TABLE usage (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                parent_designation TEXT NOT NULL,
                part_designation TEXT NOT NULL DEFAULT '',
                part_name TEXT NOT NULL DEFAULT '',
                quantity_raw TEXT NOT NULL DEFAULT '',
                quantity_value REAL,
                quantity_unit TEXT NOT NULL DEFAULT '',
                note TEXT NOT NULL DEFAULT '',
                section TEXT NOT NULL DEFAULT '',
                source_file TEXT NOT NULL DEFAULT '',
                UNIQUE(source_file, part_designation, part_name, section))""")
            cur.execute("""INSERT OR IGNORE INTO usage
                (id,parent_designation,part_designation,part_name,quantity_raw,
                 quantity_value,quantity_unit,note,section,source_file)
                SELECT id,parent_designation,part_designation,part_name,quantity_raw,
                       quantity_value,quantity_unit,note,section,COALESCE(source_file,'')
                FROM usage_old""")
            cur.execute("DROP TABLE usage_old")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_usage_part     ON usage(part_designation)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_usage_partname ON usage(part_name)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_usage_parent   ON usage(parent_designation)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_usage_section  ON usage(section)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_usage_source   ON usage(source_file)")
            self.conn.commit()
            if has_chron:
                sqlite_chronicle.enable_chronicle(self.conn, "usage")
                cur.execute("BEGIN")
                cur.executemany(
                    "UPDATE _chronicle_usage SET __added_ms=?,__updated_ms=?,__version=?,__deleted=? WHERE id=?",
                    [(a, u, v, d, i) for (i, a, u, v, d) in chron])
                self.conn.commit()
            log.info("Миграция usage: ключ состава теперь по файлу")
        except Exception:
            self.conn.rollback()
            raise

    def get_duplicate_designations(self):
        return self.conn.execute(
            """SELECT parent_designation, COUNT(*) AS c, GROUP_CONCAT(path, '  |  ') AS paths
               FROM specs GROUP BY parent_designation HAVING c > 1 ORDER BY c DESC""").fetchall()
    
    def save_specification(self, spec: Specification, mode: str = "folder", mtime=None) -> int:
        """Атомарная запись ОДНОЙ спецификации целиком: позиции, документы,
        журнал синхронизации и состояние файла — одна транзакция."""
        try:
            cur = self.conn.cursor()
            cur.execute("BEGIN IMMEDIATE")
            agg = aggregate_rows([(r.designation, r.name, r.quantity_raw, r.note, r.section) for r in spec.rows])
            new_keys, saved = set(), 0
            for d, n, v, u, raw, note, sec, warn in agg:
                if d or n:
                    cur.execute("INSERT OR IGNORE INTO parts (designation,name) VALUES (?,?)", (d, n))
                cur.execute(
                    """INSERT INTO usage (parent_designation,part_designation,part_name,quantity_raw,
                       quantity_value,quantity_unit,note,section,source_file) VALUES (?,?,?,?,?,?,?,?,?)
                       ON CONFLICT(source_file, part_designation, part_name, section)
                       DO UPDATE SET quantity_raw=excluded.quantity_raw, quantity_value=excluded.quantity_value,
                                     quantity_unit=excluded.quantity_unit, note=excluded.note,
                                     source_file=excluded.source_file""",
                    (spec.parent_designation, d, n, raw, v, u, note, sec, spec.source_file))
                new_keys.add((d, n, sec)); saved += 1
                if warn: log.warning("%s: %s / %s [%s] — %s", spec.parent_designation, d, n, sec, warn)
            cur.execute("SELECT id,part_designation,part_name,section FROM usage WHERE source_file=?",
                        (spec.source_file,))
            for rid, d, n, sec in cur.fetchall():
                if (d, n, sec) not in new_keys:
                    cur.execute("DELETE FROM usage WHERE id=?", (rid,))
            cur.execute("DELETE FROM spec_documents WHERE spec_path=?", (spec.source_file,))
            for p in spec.attached_docs:
                cur.execute("INSERT OR IGNORE INTO spec_documents (spec_path,doc_path,doc_type) VALUES (?,?,?)",
                            (spec.source_file, p, os.path.splitext(p)[1].lower().lstrip(".")))
            now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
            cur.execute("INSERT INTO sync_log (synced_at,source_file,mode,rows_saved,status) VALUES (?,?,?,?,?)",
                        (now, spec.source_file, mode, saved, "ok"))
            cur.execute(
                """INSERT INTO specs (path,parent_designation,file_mtime,synced_at,rows_count,status)
                   VALUES (?,?,?,?,?,?)
                   ON CONFLICT(path) DO UPDATE SET parent_designation=excluded.parent_designation,
                     file_mtime=excluded.file_mtime, synced_at=excluded.synced_at,
                     rows_count=excluded.rows_count, status=excluded.status""",
                (spec.source_file, spec.parent_designation, mtime, now, saved, "ok"))
            self.conn.commit()
            return saved
        except Exception:
            self.conn.rollback()
            raise

    def log_sync(self, source_file, mode, rows, status) -> None:
        try:
            self.conn.execute(
                "INSERT INTO sync_log (synced_at,source_file,mode,rows_saved,status) VALUES (?,?,?,?,?)",
                (datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"), source_file, mode, rows, status))
            self.conn.commit()
        except sqlite3.Error:
            self.conn.rollback()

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

    def get_spec_children(self, spec_path):
        return [r[0] for r in self.conn.execute(
            "SELECT doc_path FROM spec_documents WHERE spec_path=? AND doc_type='spw'",
            (spec_path,))]
    
    def search_parts(self, q, limit=300, case_sensitive=False, whole_word=False,
                     use_regex=False, scope="both"):
        raw = q or ""
        q = raw if use_regex else raw.strip()
        if not q:
            return []
        if use_regex:
            re.compile(q, 0 if case_sensitive else re.IGNORECASE)  # re.error уйдёт в GUI
        mode = (1 if case_sensitive else 0) | (2 if whole_word else 0) | (4 if use_regex else 0)
        if scope == "designation":
            where, params = "PYSEARCH(p.designation, ?, ?)", (q, mode)
        elif scope == "name":
            where, params = "PYSEARCH(p.name, ?, ?)", (q, mode)
        else:
            where, params = ("PYSEARCH(p.designation, ?, ?) OR PYSEARCH(p.name, ?, ?)",
                             (q, mode, q, mode))
        return self.conn.execute(
            f"""SELECT p.designation, p.name,
                       (SELECT COUNT(*) FROM usage u
                        WHERE u.part_designation=p.designation AND u.part_name=p.name) AS cnt
                FROM parts p
                WHERE {where}
                ORDER BY p.designation, p.name LIMIT ?""",
            (*params, limit)).fetchall()
    
    def get_where_used(self, designation, name):
        return self.conn.execute(
            """SELECT parent_designation, section, quantity_raw, quantity_unit, note, source_file
               FROM usage WHERE part_designation=? AND part_name=?
               ORDER BY parent_designation, section""", (designation, name)).fetchall()

    def get_spec_documents(self, spec_path):
        return self.conn.execute(
            "SELECT doc_path, doc_type FROM spec_documents WHERE spec_path=? ORDER BY doc_type, doc_path",
            (spec_path,)).fetchall()

    def get_part_hierarchy(self, designation, name):
        return self.conn.execute("""
        WITH RECURSIVE hier(leaf_d, leaf_n, sec, qty, src, parent0, cur, path, depth) AS (
            SELECT u.part_designation, u.part_name, u.section, u.quantity_raw,
                   u.source_file, u.parent_designation, u.parent_designation,
                   u.parent_designation, 1
            FROM usage u
            WHERE u.part_designation = ?1 AND u.part_name = ?2
            UNION ALL
            SELECT h.leaf_d, h.leaf_n, h.sec, h.qty, h.src, h.parent0,
                   u.parent_designation,
                   u.parent_designation || ' → ' || h.path, h.depth + 1
            FROM hier h
            JOIN usage u ON u.part_designation = h.cur
            WHERE h.depth < 10
              AND INSTR(' → ' || h.path || ' → ', ' → ' || u.parent_designation || ' → ') = 0
        )
        SELECT DISTINCT cur AS "Заказ", path AS "Иерархия", parent0 AS "Родитель",
               sec AS "Раздел", qty AS "Количество", depth AS "Уровень",
               src AS "Файл_родителя"
        FROM hier
        WHERE depth >= 10
           OR NOT EXISTS (
               SELECT 1 FROM usage u2
               WHERE u2.part_designation = cur
                 AND INSTR(' → ' || path || ' → ', ' → ' || u2.parent_designation || ' → ') = 0)
        ORDER BY "Уровень", "Заказ"
        """, (designation, name)).fetchall()

    def get_stats(self) -> dict:
        cur = self.conn.cursor()
        cur.execute("SELECT COUNT(*) FROM usage"); u = cur.fetchone()[0]
        cur.execute("SELECT COUNT(DISTINCT parent_designation) FROM usage"); p = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM parts"); pt = cur.fetchone()[0]
        return {"usage": u, "parents": p, "parts": pt}

    def close(self) -> None:
        try: self.conn.close()
        except Exception: pass