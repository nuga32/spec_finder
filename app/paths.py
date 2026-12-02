# -*- coding: utf-8 -*-
"""Определение путей к данным и логам SpecFinder."""
import os

APP_NAME = "SpecFinder"
DB_FILENAME = "specfinder.db"
LOG_FILENAME = "specfinder.log"


def get_data_dir() -> str:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    path = os.path.join(base, APP_NAME)
    os.makedirs(path, exist_ok=True)
    return path


def get_db_path() -> str:
    return os.path.join(get_data_dir(), DB_FILENAME)


def get_log_path() -> str:
    return os.path.join(get_data_dir(), LOG_FILENAME)