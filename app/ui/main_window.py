# -*- coding: utf-8 -*-
"""Главное окно: поиск, где используется, открытие .cdw и папки в Total Commander."""
import os
import re
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from app.repositories.sqlite_repo import SQLiteRepository
from app.services.updater import Updater
from app.ui.worker import Worker
from app.ui.settings import load_settings, save_settings

HELP_TEXT = """SpecFinder — поиск деталей по спецификациям КОМПАС

НАЧАЛО РАБОТЫ
1. В «Настройках» укажите папку со спецификациями и путь к Total Commander.
2. Первый раз — «Полная синхронизация»: программа прочитает все .spw через
   КОМПАС. Файлы КОМПАС при этом не изменяются.
3. В дальнейшем — «Сверить папку»: перечитываются только изменённые файлы.

ПОИСК
Введите обозначение или наименование (можно регулярное выражение), при
необходимости уточните флаги и нажмите «Найти» или Enter. По стрелке поля
поиска доступна история последних 5 запросов. Клик по найденной позиции
заполняет вкладки внизу.

ВКЛАДКИ
• Где используется — в каких сборках встречается позиция.
  Двойной клик — папка спецификации в Total Commander.
• Иерархия до заказа — цепочка от позиции до заказа.
  Двойной клик — папка спецификации этого уровня в Total Commander.
• Чертежи / схемы — прикреплённые .cdw. Двойной клик открывает чертёж.

КНОПКИ ПАНЕЛИ
• Сверить папку — обновить только изменённые .spw.
• Полная синхронизация — перечитать все .spw заново.
• Активная спецификация — внести открытую сейчас в КОМПАС спецификацию.
• Пересоздать БД — очистить и пересоздать базу (с подтверждением).
• Настройки — папка по умолчанию и путь к Total Commander.
• Папка БД — открыть папку базы, логов и настроек.

ДАННЫЕ
База:      %LOCALAPPDATA%\\SpecFinder\\specfinder.db
Логи:      %LOCALAPPDATA%\\SpecFinder\\specfinder.log
Настройки: %LOCALAPPDATA%\\SpecFinder\\settings.json
Готовые запросы для DB-клиента — в файле queries.sql.

ОСОБЕННОСТИ
• Единицы измерения берутся из колонки «Примечание».
• Повторы позиций в одном разделе суммируются.
• Отмена во время синхронизации безопасна: «Сверить папку» продолжит
  с необработанных файлов.
• Поиск работает и во время синхронизации (по последнему сохранённому
  состоянию базы).
"""


class SyncDialog(tk.Toplevel):
    def __init__(self, master, title, cancel_event):
        super().__init__(master)
        self.title(title); self.geometry("780x460")
        self.cancel_event = cancel_event
        top = ttk.Frame(self); top.pack(fill="x", padx=10, pady=8)
        self.progress = ttk.Progressbar(top, mode="determinate", maximum=1, value=0)
        self.progress.pack(side="left", fill="x", expand=True)
        self.plabel = ttk.Label(top, text="0 / 0", width=14, anchor="e")
        self.plabel.pack(side="left", padx=6)
        self.log = tk.Text(self, wrap="word", state="disabled", font=("Consolas", 9))
        self.log.pack(fill="both", expand=True, padx=10, pady=4)
        btns = ttk.Frame(self); btns.pack(pady=6)
        self.cancel_btn = ttk.Button(btns, text="Отмена", command=self._cancel)
        self.cancel_btn.pack(side="left", padx=4)
        self.close_btn = ttk.Button(btns, text="Закрыть", state="disabled", command=self.destroy)
        self.close_btn.pack(side="left", padx=4)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _cancel(self):
        self.cancel_event.set()
        self.cancel_btn.configure(state="disabled")
        self.append_log("⏹ Отмена… текущий файл будет дочитан")

    def _on_close(self):
        if str(self.close_btn["state"]) == "disabled":
            self.withdraw()
        else:
            self.destroy()

    def set_progress(self, current, total, nested=0):
        self.progress.configure(maximum=max(total, 1), value=current)
        txt = f"{current} / {total}"
        if nested:
            txt += f"  +{nested} влож."
        self.plabel.configure(text=txt)

    def append_log(self, m):
        self.log.configure(state="normal"); self.log.insert("end", m + "\n")
        self.log.see("end"); self.log.configure(state="disabled")

    def finish(self, ok, msg):
        self.cancel_btn.configure(state="disabled")
        self.append_log("")
        self.append_log(("✅ " if ok else "❌ ") + msg)
        self.close_btn.configure(state="normal")
        self.deiconify()


class ToolTip:
    DELAY_MS = 1500
    enabled = True

    def __init__(self, widget, text):
        self.widget = widget
        self.text = text
        self.tip = None
        self._after = None
        widget.bind("<Enter>", self._on_enter, add="+")
        widget.bind("<Leave>", self._on_leave, add="+")

    def _on_enter(self, _):
        if not ToolTip.enabled or self.tip or self._after:
            return
        self._after = self.widget.after(ToolTip.DELAY_MS, self._show)

    def _on_leave(self, _):
        if self._after:
            try:
                self.widget.after_cancel(self._after)
            except Exception:
                pass
            self._after = None
        self._hide()

    def _show(self):
        self._after = None
        if not ToolTip.enabled:
            return
        try:
            if not self.widget.winfo_exists():
                return
        except Exception:
            return
        x = self.widget.winfo_rootx() + 12
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 6
        self.tip = tk.Toplevel(self.widget)
        self.tip.wm_overrideredirect(True)
        self.tip.wm_geometry(f"+{x}+{y}")
        tk.Label(self.tip, text=self.text, justify="left", background="#ffffe0",
                 foreground="#000000", relief="solid", borderwidth=1,
                 padx=6, pady=4, wraplength=360).pack()

    def _hide(self):
        if self.tip:
            try:
                self.tip.destroy()
            except Exception:
                pass
            self.tip = None


class MainWindow(tk.Tk):

    _SCOPE = {"Обозначение + наименование": "both",
              "Обозначение": "designation",
              "Наименование": "name"}
    
    def __init__(self, repo, logger, db_path):
        super().__init__()
        self.repo = repo; self.logger = logger; self.db_path = db_path
        self.settings = load_settings(); self._busy = False
        ToolTip.enabled = bool(self.settings.get("tooltips", True))
        self.ro_repo = SQLiteRepository(db_path)   # отдельное соединение только для чтения (WAL)
        self.title("SpecFinder — поиск деталей по спецификациям")
        self.geometry("1100x680")
        self._cancel_event = None
        self.protocol("WM_DELETE_WINDOW", self._on_main_close)
        self._build(); self._refresh_status()

    def _build(self):
        bar = ttk.Frame(self); bar.pack(fill="x", padx=8, pady=6)
        self.btn_check = ttk.Button(bar, text="Сверить папку", command=lambda: self._run_sync("check"))
        self.btn_full = ttk.Button(bar, text="Полная синхронизация", command=lambda: self._run_sync("full"))
        self.btn_active = ttk.Button(bar, text="Активная спецификация", command=lambda: self._run_sync("active"))
        self.btn_rebuild = ttk.Button(bar, text="Пересоздать БД", command=self._rebuild)
        self.btn_settings = ttk.Button(bar, text="Настройки", command=self._open_settings)
        self.btn_show_sync = ttk.Button(bar, text="Показать синхронизацию",
                                        command=self._show_sync_dialog, state="disabled")
        for b in (self.btn_check, self.btn_full, self.btn_active, self.btn_rebuild,
                  self.btn_settings, self.btn_show_sync):
            b.pack(side="left", padx=3)
        ttk.Button(bar, text="Папка БД", command=self._open_db_folder).pack(side="right")
        ttk.Button(bar, text="Справка", command=self._show_help).pack(side="right", padx=3)

        sf = ttk.Frame(self); sf.pack(fill="x", padx=8, pady=(4, 0))
        ttk.Label(sf, text="Поиск:").pack(side="left")
        self.search_var = tk.StringVar()
        self.search_box = ttk.Combobox(sf, textvariable=self.search_var,
                                       values=self.settings.get("search_history", []))
        self.search_box.pack(side="left", fill="x", expand=True, padx=6)
        self.search_box.bind("<Return>", lambda ev: self._search())
        self.search_box.bind("<<ComboboxSelected>>", lambda ev: self._search())
        ttk.Button(sf, text="Найти", command=self._search).pack(side="left")

        sopt = ttk.Frame(self); sopt.pack(fill="x", padx=8, pady=(0, 4))
        ttk.Label(sopt, text="Где:").pack(side="left")
        self.scope_var = tk.StringVar(value="Обозначение + наименование")
        cb = ttk.Combobox(sopt, textvariable=self.scope_var, width=22, state="readonly",
                          values=("Обозначение + наименование", "Обозначение", "Наименование"))
        cb.pack(side="left", padx=(2, 10))
        self.case_var = tk.BooleanVar(value=False)
        self.word_var = tk.BooleanVar(value=False)
        self.regex_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(sopt, text="Регистр", variable=self.case_var).pack(side="left", padx=4)
        self.word_cb = ttk.Checkbutton(sopt, text="Слово целиком", variable=self.word_var)
        self.word_cb.pack(side="left", padx=4)
        ttk.Checkbutton(sopt, text="Регулярное выражение", variable=self.regex_var,
                        command=self._on_regex_toggle).pack(side="left", padx=4)

        pan = ttk.PanedWindow(self, orient="vertical"); pan.pack(fill="both", expand=True, padx=8, pady=4)

        top = ttk.Frame(pan); pan.add(top, weight=1)
        self.parts = self._make_tree(top, (
            ("num", "№", 40), ("des", "Обозначение", 260),
            ("name", "Наименование", 480), ("cnt", "Использований", 100)))
        self.parts.bind("<<TreeviewSelect>>", self._on_part_select)

        bot = ttk.Frame(pan); pan.add(bot, weight=2)
        nb = ttk.Notebook(bot); nb.pack(fill="both", expand=True)

        tab_used = ttk.Frame(nb); nb.add(tab_used, text="Где используется")
        self.used = self._make_tree(tab_used, (
            ("num", "№", 40), ("parent", "Родитель", 220), ("section", "Раздел", 140),
            ("qty", "Кол-во", 70), ("unit", "Ед.", 60), ("note", "Примечание", 140),
            ("file", "Файл спецификации", 420)))
        self.used.bind("<Double-1>", self._on_used_double)
        self.used.bind("<<TreeviewSelect>>", self._on_used_select)

        tab_hier = ttk.Frame(nb); nb.add(tab_hier, text="Иерархия до заказа")
        self.hier = self._make_tree(tab_hier, (
            ("num", "№", 40), ("order", "Заказ", 220), ("path", "Иерархия (заказ → … → родитель)", 420),
            ("parent", "Родитель", 200), ("sec", "Раздел", 120), ("qty", "Кол-во", 70),
            ("lvl", "Уровень", 70), ("file", "Файл родителя", 380)))
        self.hier.bind("<Double-1>", self._on_hier_double)

        tab_docs = ttk.Frame(nb); nb.add(tab_docs, text="Чертежи / схемы (.cdw)")
        self.docs = self._make_tree(tab_docs, (
            ("num", "№", 40), ("path", "Файл", 860), ("type", "Тип", 70)))
        self.docs.bind("<Double-1>", self._on_doc_double)

        dbtn = ttk.Frame(self); dbtn.pack(fill="x", padx=8, pady=2)
        ttk.Button(dbtn, text="Открыть чертёж", command=self._open_selected_doc).pack(side="left")
        ttk.Button(dbtn, text="Папка в Total Commander", command=self._open_selected_folder).pack(side="left", padx=6)

        self.status = ttk.Label(self, text="", anchor="w"); self.status.pack(fill="x", padx=8, pady=4)

        self.bind("<F1>", lambda ev: self._show_help())
        ToolTip(self.btn_check, "Перечитать только изменённые .spw в папке (сравнение по дате изменения файла). Не менявшиеся файлы пропускаются.")
        ToolTip(self.btn_full, "Перечитать все .spw в папке заново, независимо от даты изменения. Нужно после «Пересоздать БД».")
        ToolTip(self.btn_active, "Внести в базу спецификацию, открытую сейчас в КОМПАС (файл должен быть сохранён на диск). Вложенные спецификации читаются автоматически.")
        ToolTip(self.btn_rebuild, "Удалить все данные и пересоздать пустую базу. После этого нужна полная синхронизация.")
        ToolTip(self.btn_settings, "Папка по умолчанию для синхронизации и путь к Total Commander.")
        ToolTip(self.search_box, "Обозначение, наименование или регулярное выражение. Стрелка — история последних 5 запросов. Enter — поиск.")
        ToolTip(self.scope_var and cb, "Где искать: в обозначении, в наименовании или в обоих полях.")
        ToolTip(self.word_cb, "Искать только целые слова: запрос «6» не найдёт «6463» или «6-1/8».")
        ToolTip(self.parts, "Результат поиска. Клик по строке заполняет вкладки «Где используется» и «Иерархия до заказа».")
        ToolTip(self.used, "Вхождения выбранной позиции в сборки. Двойной клик — папка спецификации в Total Commander; клик — загрузка вкладки «Чертежи».")
        ToolTip(self.hier, "Цепочка от позиции до заказа. Двойной клик — папка спецификации этого уровня в Total Commander.")
        ToolTip(self.docs, "Документы (.cdw/.spw), прикреплённые к выбранной спецификации. Двойной клик — открыть документ.")

    def _on_regex_toggle(self):
        self.word_cb.configure(state="disabled" if self.regex_var.get() else "normal")

    def _show_help(self):
        dlg = getattr(self, "_help_dlg", None)
        if dlg is not None and dlg.winfo_exists():
            dlg.deiconify(); dlg.lift(); dlg.focus_force()
            return
        dlg = tk.Toplevel(self)
        self._help_dlg = dlg
        dlg.title("SpecFinder — справка")
        dlg.geometry("780x560")
        txt = tk.Text(dlg, wrap="word", font=("Segoe UI", 10), padx=10, pady=10)
        sb = ttk.Scrollbar(dlg, orient="vertical", command=txt.yview)
        txt.configure(yscrollcommand=sb.set)
        txt.insert("1.0", HELP_TEXT)
        txt.configure(state="disabled")
        txt.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

    def _refresh_status(self):
        s = self.ro_repo.get_stats()
        self.status.configure(text=f"Позиций: {s['usage']}   Спецификаций: {s['parents']}   Деталей: {s['parts']}   БД: {self.db_path}")

    def _search(self):
        try:
            rows = self.ro_repo.search_parts(
                self.search_var.get(),
                self.settings.get("search_limit", 300),
                case_sensitive=self.case_var.get(),
                whole_word=self.word_var.get(),
                use_regex=self.regex_var.get(),
                scope=self._SCOPE.get(self.scope_var.get(), "both"))
        except re.error as err:
            messagebox.showerror("SpecFinder", f"Некорректное регулярное выражение:\n{err}", parent=self)
            return
        q = self.search_var.get()
        if q.strip():
            self._add_history(q)
        self.parts.delete(*self.parts.get_children())
        for i, (d, n, cnt) in enumerate(rows, 1):
            self.parts.insert("", "end", values=(i, d, n, cnt))
        self.used.delete(*self.used.get_children())
        self.docs.delete(*self.docs.get_children())
        self.hier.delete(*self.hier.get_children())

    def _on_part_select(self, _):
        sel = self.parts.selection()
        if not sel: return
        _num, d, n, _cnt = self.parts.item(sel[0], "values")
        self.used.delete(*self.used.get_children()); self.docs.delete(*self.docs.get_children())
        for i, row in enumerate(self.ro_repo.get_where_used(d, n), 1):
            self.used.insert("", "end", values=(i, *row))
        self.hier.delete(*self.hier.get_children())
        for i, row in enumerate(self.ro_repo.get_part_hierarchy(d, n), 1):
            self.hier.insert("", "end", values=(i, *row))

    def _on_used_select(self, _):
        sel = self.used.selection()
        if not sel: return
        path = self.used.item(sel[0], "values")[self.used["columns"].index("file")]
        self.docs.delete(*self.docs.get_children())
        for i, (p, t) in enumerate(self.ro_repo.get_spec_documents(path), 1):
            self.docs.insert("", "end", values=(i, p, t))

    def _on_hier_double(self, _):
        sel = self.hier.selection()
        if sel:
            self._open_in_tc(self.hier.item(sel[0], "values")[self.hier["columns"].index("file")])

    def _open_selected_folder(self):
        sel = self.used.selection()
        if not sel: return
        self._open_in_tc(self.used.item(sel[0], "values")[self.used["columns"].index("file")])

    def _open_selected_doc(self):
        sel = self.docs.selection()
        if sel:
            path = self.docs.item(sel[0], "values")[self.docs["columns"].index("path")]
        else:
            u = self.used.selection()
            if not u: return
            docs = self.ro_repo.get_spec_documents(
                self.used.item(u[0], "values")[self.used["columns"].index("file")])
            cdw = [p for p, t in docs if t == "cdw"]
            if not cdw:
                messagebox.showinfo("SpecFinder", "У этой спецификации нет прикреплённых .cdw", parent=self); return
            path = cdw[0]
        try: os.startfile(path)
        except Exception as e: messagebox.showerror("SpecFinder", f"Не удалось открыть файл:\n{e}", parent=self)

    def _on_used_double(self, _):
        self._open_selected_folder()

    def _on_doc_double(self, _):
        self._open_selected_doc()

    def _open_in_tc(self, path):
        tc = self.settings.get("tc_path", "")
        try:
            if tc and os.path.isfile(tc):
                subprocess.Popen([tc, "/O", "/T", f"/L={path}"])
            else:
                os.startfile(os.path.dirname(path))
        except Exception as e:
            messagebox.showerror("SpecFinder", f"Не удалось открыть папку:\n{e}", parent=self)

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
            messagebox.showerror("SpecFinder", f"Не удалось открыть папку:\n{e}", parent=self)

    def _make_tree(self, parent, columns):
        tree = ttk.Treeview(parent, columns=[c for c, _, _ in columns],
                            show="headings", selectmode="browse")
        for c, t, w in columns:
            tree.heading(c, text=t)
            tree.column(c, width=w, anchor="w", stretch=False)
        vsb = ttk.Scrollbar(parent, orient="vertical", command=tree.yview)
        hsb = ttk.Scrollbar(parent, orient="horizontal", command=tree.xview)
        tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        parent.grid_rowconfigure(0, weight=1)
        parent.grid_columnconfigure(0, weight=1)
        return tree
    
    def _set_busy(self, busy):
        self._busy = busy
        state = "disabled" if busy else "normal"
        for b in (self.btn_check, self.btn_full, self.btn_active, self.btn_rebuild, self.btn_settings):
            b.configure(state=state)
        self.btn_show_sync.configure(state="normal" if busy else "disabled")

    def _show_sync_dialog(self):
        dlg = getattr(self, "_sync_dlg", None)
        if dlg is not None and dlg.winfo_exists():
            dlg.deiconify(); dlg.lift(); dlg.focus_force()

    def _run_sync(self, kind):
        if self._busy: return
        folder = ""
        if kind in ("check", "full"):
            folder = self.settings.get("default_folder", "") or filedialog.askdirectory(
                title="Выберите папку со спецификациями", parent=self)
            if not folder: return
        titles = {"check": "Сверка папки (изменённые)", "full": "Полная синхронизация",
                  "active": "Активная спецификация"}
        cancel_event = threading.Event()
        self._cancel_event = cancel_event
        dlg = SyncDialog(self, titles[kind], cancel_event)
        self._sync_dlg = dlg
        worker = Worker(self)
        updater = Updater(self.repo, log_cb=worker.log, logger=self.logger,
                          cancel_event=cancel_event, bar_cb=worker.bar)
        if kind == "active":
            task = lambda cb: updater.update_active(cb)
        elif kind == "check":
            task = lambda cb: updater.update_folder(folder, cb, force=False)
        else:
            task = lambda cb: updater.update_folder(folder, cb, force=True)
        self._set_busy(True)
        self.status.configure(text="Синхронизация выполняется… вернуть окно: «Показать синхронизацию»")
        def on_finish(ok, msg):
            try:
                dlg.finish(ok, msg)
            except Exception:
                pass
            finally:
                self._set_busy(False)
                self._refresh_status()
        worker.run(task=task, on_finish=on_finish, window=dlg)

    def _rebuild(self):
        if self._busy: return
        if messagebox.askyesno("SpecFinder", "Пересоздать базу данных?\nВсе данные будут удалены.", parent=self):
            self.repo.rebuild()
            self.parts.delete(*self.parts.get_children())
            self.used.delete(*self.used.get_children()); self.docs.delete(*self.docs.get_children())
            self._refresh_status()

    def _on_main_close(self):
        if not self._busy:
            self.destroy()
            return
        if not messagebox.askyesno(
                "SpecFinder",
                "Идёт синхронизация.\n\nОтменить её и закрыть программу?\n"
                "Текущий файл будет дочитан, база останется целостной.",
                parent=self):
            return
        if self._cancel_event is not None:
            self._cancel_event.set()
        self._wait_and_close()

    def _wait_and_close(self):
        if self._busy:
            self.after(200, self._wait_and_close)
        else:
            self.destroy()

    def _open_settings(self):
        dlg = getattr(self, "_settings_dlg", None)
        if dlg is not None and dlg.winfo_exists():
            dlg.deiconify(); dlg.lift(); dlg.focus_force()
            return
        dlg = tk.Toplevel(self); dlg.title("Настройки"); dlg.geometry("620x220"); dlg.transient(self)
        self._settings_dlg = dlg
        ttk.Label(dlg, text="Папка по умолчанию:").grid(row=0, column=0, sticky="w", padx=8, pady=6)
        fv = tk.StringVar(value=self.settings.get("default_folder", ""))
        ttk.Entry(dlg, textvariable=fv, width=60).grid(row=0, column=1, padx=4)
        ttk.Button(dlg, text="…", width=3, command=lambda: fv.set(
            filedialog.askdirectory(parent=dlg) or fv.get())).grid(row=0, column=2)
        ttk.Label(dlg, text="Total Commander (exe):").grid(row=1, column=0, sticky="w", padx=8, pady=6)
        tv = tk.StringVar(value=self.settings.get("tc_path", ""))
        ttk.Entry(dlg, textvariable=tv, width=60).grid(row=1, column=1, padx=4)
        ttk.Button(dlg, text="…", width=3, command=lambda: tv.set(
            filedialog.askopenfilename(parent=dlg, filetypes=[("Total Commander", "TOTALCMD*.EXE"),
                                                              ("Все файлы", "*.*")]) or tv.get())).grid(row=1, column=2)
        tipv = tk.BooleanVar(value=ToolTip.enabled)
        ttk.Checkbutton(dlg, text="Показывать подсказки", variable=tipv).grid(
            row=2, column=0, columnspan=2, sticky="w", padx=8, pady=4)
        def save():
            self.settings["default_folder"] = fv.get().strip()
            self.settings["tc_path"] = tv.get().strip()
            ToolTip.enabled = bool(tipv.get())
            self.settings["tooltips"] = ToolTip.enabled
            save_settings(self.settings)
            dlg.destroy()
        ttk.Button(dlg, text="Сохранить", command=save).grid(row=3, column=1, sticky="e", pady=10)

    def _add_history(self, q):
        hist = [h for h in self.settings.get("search_history", []) if h != q]
        hist.insert(0, q)
        hist = hist[:5]
        self.settings["search_history"] = hist
        self.search_box.configure(values=hist)
        save_settings(self.settings)