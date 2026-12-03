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
    root = tk.Tk()
    root.withdraw()
    try:
        return filedialog.askdirectory(title="Выберите папку со спецификациями") or ""
    finally:
        root.destroy()


def main():
    logger = setup_logging(get_log_path())
    logger.info("=== SpecFinder запущен ===")

    db_path = get_db_path()
    mode = detect_mode()

    try:
        repo = SQLiteRepository(db_path)
        repo.init_schema()
        if "--rebuild" in sys.argv:
            if messagebox.askyesno("SpecFinder", "Пересоздать базу данных?\nВсе данные будут удалены."):
                repo.rebuild()
                logger.info("БД пересоздана по запросу пользователя")
            else:
                repo.close(); return
    except Exception as e:
        logger.exception("Не удалось инициализировать БД")
        messagebox.showerror("SpecFinder", f"Ошибка инициализации БД:\n{e}")
        return

    updater = Updater(repo, log_cb=lambda m: None, logger=logger)

    if mode == "active":
        task_title = "SpecFinder — обновление активной спецификации"
        task_fn = lambda progress_cb: updater.update_active(progress_cb)
    else:
        folder = get_folder_arg() or config.DEFAULT_FOLDER or ask_folder_ui()
        if not folder:
            logger.info("Пользователь отменил выбор папки")
            repo.close()
            return
        task_title = "SpecFinder — обновление из папки"
        task_fn = lambda progress_cb: updater.update_folder(folder, progress_cb)

    win = ProgressWindow(title=task_title, db_path=db_path)
    win.append_log(f"Режим: {mode}")
    if mode == "folder":
        win.append_log(f"Папка: {folder}")
    win.append_log(f"База:  {db_path}")
    win.append_log("")

    worker = Worker(win)

    def on_finish(success: bool, message: str):
        win.finish(success, message)
        try:
            repo.close()
        except Exception:
            pass

    worker.run(task=task_fn, on_finish=on_finish, window=win)
    win.mainloop()
    logger.info("=== SpecFinder завершён ===")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        msg = traceback.format_exc()
        try:
            messagebox.showerror("SpecFinder — критическая ошибка", msg)
        except Exception:
            pass
        try:
            import os
            from app.paths import get_log_path
            with open(get_log_path(), "a", encoding="utf-8") as f:
                f.write("\n" + msg + "\n")
        except Exception:
            pass