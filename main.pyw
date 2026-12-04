# -*- coding: utf-8 -*-
"""SpecFinder — точка входа для запуска как .pyw/.exe."""
import sys
import traceback
import tkinter as tk
from tkinter import filedialog, messagebox

from app.paths import get_db_path, get_log_path
from app.logging_setup import setup_logging
from app.repositories.sqlite_repo import SQLiteRepository
from app.services.updater import Updater
from app.ui.progress_window import ProgressWindow
from app.ui.worker import Worker
import config

def detect_mode() -> str:
    return "active" if "--active" in sys.argv else "folder"

def get_folder_arg() -> str:
    for i, a in enumerate(sys.argv):
        if a == "--folder" and i + 1 < len(sys.argv):
            return sys.argv[i + 1]
    return ""

def ask_folder_ui() -> str:
    root = tk.Tk(); root.withdraw()
    try:
        return filedialog.askdirectory(title="Выберите папку со спецификациями") or ""
    finally:
        root.destroy()

def run_cli(repo, logger, db_path):
    mode = detect_mode()
    force = "--force" in sys.argv
    if mode == "active":
        title = "SpecFinder — обновление активной спецификации"
    else:
        folder = get_folder_arg() or config.DEFAULT_FOLDER or ask_folder_ui()
        if not folder:
            logger.info("Пользователь отменил выбор папки"); repo.close(); return
        title = "SpecFinder — синхронизация из папки"
    win = ProgressWindow(title=title, db_path=db_path)
    worker = Worker(win)
    updater = Updater(repo, log_cb=worker.log, logger=logger)
    if mode == "active":
        task_fn = lambda cb: updater.update_active(cb)
    else:
        task_fn = lambda cb: updater.update_folder(folder, cb, force)
    win.append_log(f"Режим: {mode}")
    if mode == "folder":
        win.append_log(f"Папка: {folder}")
    win.append_log(f"База:  {db_path}"); win.append_log("")
    def on_finish(ok, msg):
        win.finish(ok, msg)
        try: repo.close()
        except Exception: pass
    worker.run(task=task_fn, on_finish=on_finish, window=win)
    win.mainloop()

def main():
    logger = setup_logging(get_log_path())
    logger.info("=== SpecFinder запущен ===")
    db_path = get_db_path()
    try:
        repo = SQLiteRepository(db_path); repo.init_schema()
    except Exception as e:
        logger.exception("Не удалось инициализировать БД")
        messagebox.showerror("SpecFinder", f"Ошибка инициализации БД:\n{e}"); return
    if "--rebuild" in sys.argv:
        if messagebox.askyesno("SpecFinder", "Пересоздать базу данных?\nВсе данные будут удалены."):
            repo.rebuild(); logger.info("БД пересоздана по запросу пользователя")
        else:
            repo.close(); return
    if ("--active" in sys.argv) or ("--folder" in sys.argv):
        run_cli(repo, logger, db_path)
    else:
        from app.ui.main_window import MainWindow
        win = MainWindow(repo, logger, db_path)
        win.mainloop()
        try: repo.close()
        except Exception: pass
        try: win.ro_repo.close()
        except Exception: pass
    logger.info("=== SpecFinder завершён ===")

if __name__ == "__main__":
    try:
        main()
    except Exception:
        msg = traceback.format_exc()
        try: messagebox.showerror("SpecFinder — критическая ошибка", msg)
        except Exception: pass
        try:
            from app.paths import get_log_path
            with open(get_log_path(), "a", encoding="utf-8") as f:
                f.write("\n" + msg + "\n")
        except Exception:
            pass