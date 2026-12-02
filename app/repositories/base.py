# -*- coding: utf-8 -*-
"""Абстрактный интерфейс репозитория. Позволяет заменить SQLite на MySQL без правки сервисов."""
from abc import ABC, abstractmethod
from typing import Dict
from app.domain.models import Specification


class InventoryRepository(ABC):
    @abstractmethod
    def init_schema(self) -> None: ...

    @abstractmethod
    def save_specification(self, spec: Specification) -> int: ...

    @abstractmethod
    def log_sync(self, source_file: str, mode: str, rows: int, status: str) -> None: ...

    @abstractmethod
    def get_stats(self) -> Dict[str, int]: ...

    @abstractmethod
    def close(self) -> None: ...