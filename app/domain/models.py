# -*- coding: utf-8 -*-
"""Доменные модели. Не зависят ни от GUI, ни от БД, ни от КОМПАС."""
from dataclasses import dataclass, field
from typing import List


@dataclass
class SpecRow:
    designation: str   # Обозначение (может быть пустым, например для материалов)
    name: str          # Наименование
    quantity: str      # Количество (строка: "1", "2", "1.5 кг")
    section: str       # Раздел спецификации (Детали, Материалы и т.д.)


@dataclass
class Specification:
    parent_designation: str
    source_file: str
    rows: List[SpecRow] = field(default_factory=list)
    nested_files: List[str] = field(default_factory=list)  # пути вложенных .spw