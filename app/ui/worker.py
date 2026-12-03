# -*- coding: utf-8 -*-
"""Фоновый воркер с COM-инициализацией в потоке."""
import queue
import threading
import traceback
import pythoncom


class Worker:
    def __init__(self, root_widget):
        self.root = root_widget
        self.q = queue.Queue()

    def run(self, task, on_finish, window):
        """
        task: callable(progress_cb) -> str
        on_finish: callable(success: bool, message: str)
        window: объект с методом append_log(str)
        """
        def _runner():
            pythoncom.CoInitialize()
            try:
                result = task(progress_cb=lambda m: self.q.put(("progress", m)))
                self.q.put(("done", result))
            except Exception as e:
                self.q.put(("error", e, traceback.format_exc()))
            finally:
                pythoncom.CoUninitialize()

        threading.Thread(target=_runner, daemon=True).start()

        def _poll():
            try:
                while True:
                    msg = self.q.get_nowait()
                    if msg[0] == "progress":
                        window.append_log(msg[1])
                    elif msg[0] == "done":
                        on_finish(True, msg[1])
                        return
                    elif msg[0] == "error":
                        window.append_log(f"❌ {msg[1]}")
                        for line in msg[2].splitlines():
                            window.append_log("   " + line)
                        on_finish(False, str(msg[1]))
                        return
            except queue.Empty:
                pass
            self.root.after(100, _poll)

        self.root.after(100, _poll)

    def log(self, msg):
        self.q.put(("progress", msg))