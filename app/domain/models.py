# -*- coding: utf-8 -*-
"""Доменные модели и правила разбора текста спецификации."""
import re
from dataclasses import dataclass, field
from typing import List

@dataclass
class SpecRow:
    designation: str
    name: str
    quantity_raw: str
    note: str
    section: str

@dataclass
class Specification:
    parent_designation: str
    source_file: str
    rows: List[SpecRow] = field(default_factory=list)
    nested_files: List[str] = field(default_factory=list)
    attached_docs: List[str] = field(default_factory=list)

def norm_name(n: str) -> str:
    return " ".join((n or "").split())

def parse_qty(q: str):
    s = (q or "").strip()
    if not s:
        return None, ""
    m = re.match(r"^([0-9]*\.?[0-9]+)\s*(.*)$", s.replace(",", "."))
    if not m:
        return None, s
    return float(m.group(1)), m.group(2).strip()

def aggregate_rows(rows):
    """(designation, name_raw, quantity_raw, note, section) -> суммированные строки.
    Единица берётся из примечания; ключ (designation, name, section) — без единицы."""
    groups = {}
    for d, n, q, note, sec in rows:
        key = (d, norm_name(n), sec)
        g = groups.setdefault(key, {"raws": [], "notes": [], "vals": [], "units": set(), "has_null": False})
        g["raws"].append(q or ""); g["notes"].append((note or "").strip())
        v, tu = parse_qty(q)
        u = (note or "").strip() or tu
        if v is None:
            g["has_null"] = True
        else:
            g["vals"].append(v); g["units"].add(u)
    out = []
    for (d, n, sec), g in groups.items():
        note_out = "; ".join(dict.fromkeys(g["notes"]))
        if len(g["raws"]) == 1:
            v, tu = parse_qty(g["raws"][0]); u = g["notes"][0] or tu
            raw = g["raws"][0]; warn = None
        elif not g["has_null"] and len(g["units"]) <= 1:
            v = round(sum(g["vals"]), 6); u = next(iter(g["units"]), "")
            raw = "; ".join(g["raws"]); warn = None
        else:
            v = None; u = ""; raw = "; ".join(g["raws"])
            warn = "разные единицы/пустое количество"
        out.append((d, n, v, u, raw, note_out, sec, warn))
    return out