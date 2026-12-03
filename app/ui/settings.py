# -*- coding: utf-8 -*-
"""Настройки GUI SpecFinder (JSON в %LOCALAPPDATA%\\SpecFinder)."""
import json
import os
from app.paths import get_data_dir

DEFAULTS = {"default_folder": "", "tc_path": "", "search_limit": 300}

def settings_path():
    return os.path.join(get_data_dir(), "settings.json")

def load_settings():
    data = dict(DEFAULTS)
    try:
        with open(settings_path(), "r", encoding="utf-8") as f:
            data.update(json.load(f))
    except (OSError, ValueError):
        pass
    return data

def save_settings(data):
    with open(settings_path(), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)