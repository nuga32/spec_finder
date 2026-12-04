# -*- coding: utf-8 -*-
"""Чтение спецификаций КОМПАС через COM API. Единственный модуль, зависящий от КОМПАС."""
import os
import pythoncom
from win32com.client import Dispatch, gencache

from app.domain.models import Specification, SpecRow, norm_name


GUID_API7 = "{69AC2981-37C0-4379-84FD-5DD2F3C0A520}"
GUID_CONSTANTS = "{75C9F5D0-B5B8-4526-8681-9903C567D2ED}"


class KompasReader:
    def __init__(self, progress_cb=None):
        self._progress = progress_cb or (lambda m: None)
        self._api7 = None
        self._constants = None
        self._app = None
        self._original_hide = None

    # --- Подключение ---
    def connect(self):
        self._api7 = gencache.EnsureModule(GUID_API7, 0, 1, 0)
        self._constants = gencache.EnsureModule(GUID_CONSTANTS, 0, 1, 0).constants
        obj = self._api7.IKompasAPIObject(
            Dispatch("Kompas.Application.7")._oleobj_.QueryInterface(
                self._api7.IKompasAPIObject.CLSID, pythoncom.IID_IDispatch
            )
        )
        self._app = obj.Application

        try:
            self._original_hide = self._app.HideMessage
            self._app.HideMessage = self._constants.ksHideMessageNo
        except Exception:
            self._original_hide = None

    def disconnect(self):
        try:
            if self._original_hide is not None and self._app is not None:
                self._app.HideMessage = self._original_hide
        except Exception:
            pass

    # --- Чтение активного документа (НЕ закрывает его) ---
    def read_active_specification(self) -> Specification:
        doc = self._app.ActiveDocument
        if doc is None:
            raise RuntimeError("В КОМПАС нет активного документа")
        abs_path = getattr(doc, "PathName", "") or ""
        if not abs_path:
            raise RuntimeError("У активного документа нет пути на диске (не сохранён?)")
        if not abs_path.lower().endswith(".spw"):
            raise RuntimeError(f"Активный документ не является спецификацией: {abs_path}")
        if not os.path.isfile(abs_path):
            raise FileNotFoundError(abs_path)
        return self._read_doc(doc, abs_path)

    # --- Чтение файла (открывает read-only, закрывает без сохранения) ---
    def read_specification(self, file_path: str) -> Specification:
        abs_path = os.path.abspath(file_path)
        if not os.path.isfile(abs_path):
            raise FileNotFoundError(abs_path)
        doc = self._app.Documents.Open(abs_path, False, True)  # Visible=False, ReadOnly=True
        if doc is None:
            raise RuntimeError(f"Не удалось открыть {abs_path}")
        try:
            return self._read_doc(doc, abs_path)
        finally:
            try:
                doc.Close(0)  # kdDoNotSaveChanges
            except Exception:
                pass

    # --- Общая логика чтения ---
    def _read_doc(self, doc, abs_path: str) -> Specification:
        spec_desc = doc.SpecificationDescriptions.Active
        if spec_desc is None:
            raise RuntimeError(f"Нет описания спецификации в {abs_path}")

        parent = os.path.splitext(os.path.basename(abs_path))[0].strip()
        result = Specification(parent_designation=parent, source_file=abs_path)

        cm = self._constants.ksSColumnMark
        cn = self._constants.ksSColumnName
        cc = self._constants.ksSColumnCount

        cnote = getattr(self._constants, "ksSColumnNote", 9)

        current_section = ""

        for obj in self._items(spec_desc.Objects):
            cols = getattr(obj, "Columns", None)
            if cols is None:
                continue

            d = n = q = ""
            for col in self._items(cols):
                note = ""
                ct = getattr(col, "ColumnType", None)
                txt = self._col_text(col)
                if ct == cm:
                    d = txt.strip()
                elif ct == cn:
                    n = txt.strip()
                elif ct == cc:
                    q = txt.strip()
                elif ct == cnote:
                    note = txt.strip()

            # Заголовок раздела
            if getattr(obj, "ObjectType", 0) == 3 and not d and not q and n:
                current_section = n
                self._progress(f"  [Раздел] {n}")
                continue

            if not d and not n:
                continue

            result.rows.append(SpecRow(d, norm_name(n), q, note, current_section))

            # Вложения: .spw (для обхода) и .cdw (для вкладки «Чертежи»)
            try:
                for att in self._items(getattr(obj, "AttachedDocuments", None)):
                    p = (getattr(att, "Name", "") or "").strip()
                    if not p:
                        continue
                    if p not in result.attached_docs:
                        result.attached_docs.append(p)
                    if p.lower().endswith(".spw"):
                        if os.path.isfile(p):
                            if p not in result.nested_files:
                                result.nested_files.append(p)
                        else:
                            self._progress(f"  ⚠️ Вложенный файл не найден: {p}")
            except Exception:
                pass

        return result

    # --- Утилиты ---
    @staticmethod
    def _items(coll):
        if coll is None:
            return []
        if isinstance(coll, (tuple, list)):
            return list(coll)
        try:
            return [coll.Item(i) for i in range(coll.Count)]
        except (AttributeError, TypeError):
            return [coll]

    @staticmethod
    def _col_text(col) -> str:
        t = getattr(col, "Text", None)
        if t is None:
            return ""
        try:
            return t.Str or ""
        except AttributeError:
            try:
                return t.ConvertToString() or ""
            except Exception:
                return ""