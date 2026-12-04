# -*- coding: utf-8 -*-
"""Оркестрация: чтение спецификаций через KompasReader и сохранение в репозиторий."""
import os
from app.kompas.reader import KompasReader
from collections import deque

class Updater:
    def __init__(self, repo, log_cb, logger, cancel_event=None, bar_cb=None):
        self.repo = repo
        self.log = log_cb
        self.logger = logger
        self.cancel = cancel_event
        self.bar = bar_cb or (lambda c, t: None)

    def _cancelled(self):
        return self.cancel is not None and self.cancel.is_set()

    def _read_and_save(self, path, reader, mode):
        """Читает и ПОЛНОСТЬЮ сохраняет одну спецификацию. Возврат (позиций, вложенные)."""
        if not os.path.isfile(path):
            self.log(f"❌ Не найден: {path}")
            return 0, []
        try:
            spec = reader.read_specification(path)
            n = self.repo.save_specification(spec, mode, os.path.getmtime(path))
            self.log(f"✅ {os.path.basename(path)}: {n} позиций")
            return n, list(spec.nested_files)
        except Exception as e:
            self.log(f"❌ {os.path.basename(path)}: {e}")
            self.logger.exception(f"Ошибка обработки {path}")
            self.repo.log_sync(path, mode, 0, f"error: {e}")
            try:
                self.repo.upsert_spec(path, "", None, 0, f"error: {e}")
            except Exception:
                pass
            return 0, []

    def _walk_queue(self, initial, reader, mode, force, top_total=None):
        """Обход в глубину: вложенные обрабатываются сразу за родителем."""
        queue = deque((p, True) for p in initial)
        seen = set()
        done = 0; nested = 0; rows_total = 0; files_ok = 0; skipped = 0
        cancelled = False
        if top_total is not None:
            self.bar(0, top_total, 0)
        while queue:
            if self._cancelled():
                cancelled = True
                break
            path, is_top = queue.popleft()
            key = os.path.normcase(os.path.abspath(path))
            if key in seen:
                if is_top:
                    done += 1
                    if top_total is not None:
                        self.bar(done, top_total, nested)
                continue
            seen.add(key)
            mt = os.path.getmtime(path) if os.path.isfile(path) else None
            known = self.repo.get_spec_mtime(path)
            unchanged = (not force and known is not None and mt is not None and mt <= known)
            if unchanged:
                skipped += 1
                children = self.repo.get_spec_children(path)
            else:
                n, children = self._read_and_save(path, reader, mode)
                rows_total += n
                if n > 0:
                    files_ok += 1
            for ch in reversed(children):          # дети — в голову очереди
                if os.path.normcase(os.path.abspath(ch)) not in seen:
                    queue.appendleft((ch, False))
            if is_top:
                done += 1
            else:
                nested += 1
            if top_total is not None:
                self.bar(done, top_total, nested)
        return done, files_ok, skipped, rows_total, nested, cancelled
    
    def update_active(self, progress_cb) -> str:
        reader = KompasReader(progress_cb=self.log)
        reader.connect()
        try:
            spec = reader.read_active_specification()
            n = self.repo.save_specification(spec, "active", os.path.getmtime(spec.source_file))
            self.log(f"✅ [активная] {spec.parent_designation}: {n} позиций")
            self.bar(1, 1)
            done, ok, skipped, rows, nested, cancelled = self._walk_queue(
                spec.nested_files, reader, "active", force=True)
            suffix = " (отменено)" if cancelled else ""
            return f"Обновлено: {spec.parent_designation}. Всего позиций: {n + rows}{suffix}"
        except Exception as e:
            self.repo.log_sync("", "active", 0, f"error: {e}")
            self.logger.exception("update_active failed")
            raise
        finally:
            reader.disconnect()

    def update_folder(self, folder: str, progress_cb, force=False) -> str:
        if not os.path.isdir(folder):
            raise RuntimeError(f"Папка не найдена: {folder}")
        reader = KompasReader(progress_cb=self.log)
        reader.connect()
        try:
            files = []
            for dp, _, fns in os.walk(folder):
                for f in fns:
                    if f.lower().endswith(".spw"):
                        files.append(os.path.join(dp, f))
            total = len(files)
            self.log(f"Найдено .spw в папке: {total}")
            done, ok, skipped, rows, nested, cancelled = self._walk_queue(
                files, reader, "folder", force, top_total=total)
            if cancelled:
                return (f"Отменено пользователем: файлов папки проверено {done} из {total}, "
                        f"вложенных {nested}, пропущено без изменений {skipped}, позиций {rows}")
            return (f"Файлов папки: {done} (без изменений: {skipped}), "
                    f"вложенных проверено: {nested}, записано файлов: {ok}, позиций: {rows}")
        finally:
            reader.disconnect()