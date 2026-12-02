# -*- coding: utf-8 -*-
"""Минимальное окно прогресса: лог + путь к БД + кнопка закрытия."""
import os
import sys
import subprocess
import tkinter as tk
from tkinter import ttk


class ProgressWindow(tk.Tk):
    def __init__(self, title: str, db_path: str):
        super().__init__()
        self.title(title)
        self.geometry("820x500")
        self.minsize(600, 400)
        self.db_path = db_path
        self._closed = False

        header = ttk.Label(self, text=title, font=("Segoe UI", 11, "bold"))
        header.pack(anchor="w", padx=12, pady=(12, 4))

        frame_db = ttk.Frame(self)
        frame_db.pack(fill="x", padx=12, pady=4)
        ttk.Label(frame_db, text="База данных:").pack(side="left")
        ttk.Label(frame_db, text=db_path, foreground="#0a58ca").pack(side="left", padx=6)
        ttk.Button(frame_db, text="📂 Открыть папку",
                   command=self._open_db_folder).pack(side="right")

        self.progress = ttk.Progressbar(self, mode="indeterminate")
        self.progress.pack(fill="x", padx=12, pady=(8, 4))
        self.progress.start(12)

        self.log = tk.Text(self, height=18, wrap="word", state="disabled",
                           font=("Consolas", 9))
        self.log.pack(fill="both", expand=True, padx=12, pady=4)

        self.close_btn = ttk.Button(self, text="Закрыть", state="disabled",
                                    command=self._on_close)
        self.close_btn.pack(pady=(4, 12))

        self.protocol("WM_DELETE_WINDOW", self._on_close_request)

    def append_log(self, msg: str):
        if self._closed:
            return
        self.log.configure(state="normal")
        self.log.insert("end", msg + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def finish(self, ok: bool, summary: str):
        if self._closed:
            return
        self.progress.stop()
        self.append_log("")
        self.append_log(("✅ " if ok else "❌ ") + summary)
        self.close_btn.configure(state="normal")

    def _open_db_folder(self):
        folder = os.path.dirname(self.db_path)
        try:
            if sys.platform.startswith("win"):
                os.startfile(folder)
            elif sys.platform == "darwin":
                subprocess.Popen(["open", folder])
            else:
                subprocess.Popen(["xdg-open", folder])
        except Exception as e:
            self.append_log(f"⚠️ Не удалось открыть папку: {e}")

    def _on_close_request(self):
        # Если работа ещё идёт — просто скрываем окно, не убиваем процесс
        self.withdraw()

    def _on_close(self):
        self._closed = True
        self.destroy()