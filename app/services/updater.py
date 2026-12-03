# -*- coding: utf-8 -*-
"""Оркестрация: чтение спецификаций через KompasReader и сохранение в репозиторий."""
import os
from app.kompas.reader import KompasReader

class Updater:
    def __init__(self, repo, log_cb, logger):
        self.repo = repo
        self.log = log_cb
        self.logger = logger

    def update_active(self, progress_cb) -> str:
        reader = KompasReader(progress_cb=self.log)
        reader.connect()
        try:
            spec = reader.read_active_specification()
            n = self.repo.save_specification(spec)
            self.repo.log_sync(spec.source_file, "active", n, "ok")
            self.repo.upsert_spec(spec.source_file, spec.parent_designation,
                                  os.path.getmtime(spec.source_file), n, "ok")
            self.log(f"✅ [активная] {spec.parent_designation}: {n} позиций")
            processed = {os.path.normcase(os.path.abspath(spec.source_file))}
            total = n
            for child in spec.nested_files:
                total += self._process_one(child, reader, processed, "active")
            return f"Обновлено: {spec.parent_designation}. Всего позиций: {total}"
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
            self.log(f"Найдено .spw: {len(files)}")
            processed = set(); total_rows = 0; total_files = 0; skipped = 0
            for fp in files:
                mt = os.path.getmtime(fp) if os.path.isfile(fp) else None
                known = self.repo.get_spec_mtime(fp)
                if not force and known is not None and mt is not None and mt <= known:
                    skipped += 1; continue
                rows = self._process_one(fp, reader, processed, "folder")
                if rows > 0: total_files += 1
                total_rows += rows
            return (f"Обработано файлов: {total_files}/{len(files)}, "
                    f"пропущено без изменений: {skipped}, позиций: {total_rows}")
        finally:
            reader.disconnect()

    def _process_one(self, path, reader, processed, mode) -> int:
        key = os.path.normcase(os.path.abspath(path))
        if key in processed:
            return 0
        processed.add(key)
        if not os.path.isfile(path):
            self.log(f"❌ Не найден: {path}")
            return 0
        n = 0
        try:
            spec = reader.read_specification(path)
            n = self.repo.save_specification(spec)
            self.log(f"✅ {os.path.basename(path)}: {n} позиций")
            self.repo.log_sync(path, mode, n, "ok")
            self.repo.upsert_spec(path, spec.parent_designation, os.path.getmtime(path), n, "ok")
            total = n
            for child in spec.nested_files:
                total += self._process_one(child, reader, processed, mode)
            return total
        except Exception as e:
            self.log(f"❌ {os.path.basename(path)}: {e}")
            self.logger.exception(f"Ошибка обработки {path}")
            self.repo.log_sync(path, mode, 0, f"error: {e}")
            try:
                self.repo.upsert_spec(path, "", None, 0, f"error: {e}")
            except Exception:
                pass
            return 0