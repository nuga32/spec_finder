# -*- coding: utf-8 -*-
"""Настройка логирования с ротацией."""
import logging
from logging.handlers import RotatingFileHandler


def setup_logging(log_path: str) -> logging.Logger:
    logger = logging.getLogger("specfinder")
    logger.setLevel(logging.INFO)
    if logger.handlers:
        return logger

    handler = RotatingFileHandler(
        log_path, maxBytes=1_000_000, backupCount=5, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
    ))
    logger.addHandler(handler)
    return logger