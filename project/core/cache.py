"""
Кэш разбора JSON-файлов данных.

Одно обновление экрана читает одни и те же файлы трижды
(`get_all_defect_counts` + `get_statistics_for_period` +`parse_protocols_for_charts`).
На объёме 3000 файлов по 200 записей это 22,5 секунды на обновление (замер до внедрения кэша).
Кэш по `(путь, mtime_ns, размер)` убирает повторное чтение и разбор JSON.

Правила безопасности:

* ключ включает `mtime_ns` и размер файла — изменённый файл читается заново;
* кэшируются только успешно разобранные данные: пустой или битый файл
  будет перечитан (пропуски видны в диагностике, как и раньше);
* данные считаются неизменяемыми: приложение их только читает.
  Класс, меняющий содержимое после получения, обязан копировать его;
* ограниченное число записей (`max_entries`), при переполнении вытесняются самые старые;
* доступ из нескольких потоков защищён блокировкой (обновление идёт в рабочем потоке).

Кэш можно отключить переменной окружения `ANALYTICS_CACHE=0`.
"""

from __future__ import annotations

import logging
import os
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger(__name__)

DEFAULT_MAX_ENTRIES = 20_000


def cache_enabled() -> bool:
    """Кэш включён, если `ANALYTICS_CACHE` не равен 0/false/no."""
    return os.environ.get("ANALYTICS_CACHE", "1").strip().lower() not in ("0", "false", "no", "off")


class JsonFileCache:
    """
    Кэш имеет вид "файл -> разобранные данные" с проверкой актуальности по `mtime` и размеру.

    Использование:
        cache = JsonFileCache()
        payload = cache.get_or_load(path, read_json)

    `loader` вызывается только при промахе и может бросать свои исключения —
    они проходят наружу без изменений.
    """

    def __init__(self, max_entries: int = DEFAULT_MAX_ENTRIES) -> None:
        if max_entries <= 0:
            raise ValueError("max_entries должен быть положительным")
        self._max_entries = max_entries
        self._lock = threading.Lock()
        # path -> (mtime_ns, size, payload)
        self._entries: OrderedDict[str, tuple[int, int, Any]] = OrderedDict()

    # публичный интерфейс

    def get_or_load(
        self,
        path: str | Path,
        loader: Callable[[str | Path], Any],
        *,
        key_suffix: str = "",
    ) -> Any:
        """
        Возвращает данные из кэша, при промахе - читает через `loader`.

        `key_suffix` позволяет хранить по одному файлу несколько вариантов результата
        (например, разбор под разные наборы выбранных дефектов), не теряя проверку
        актуальности по `mtime` и размеру.
        """
        if not cache_enabled():
            return loader(path)

        key = str(path) if not key_suffix else f"{path}\x00{key_suffix}"
        stat = self._stat(path)
        if stat is None:
            # Файл недоступен: пусть решает загрузчик (он сформирует диагностику).
            return loader(path)

        mtime_ns, size = stat
        cached = self._lookup(key, mtime_ns, size)
        if cached is not None:
            return cached

        payload = loader(path)
        self._store(key, mtime_ns, size, payload)
        return payload

    def clear(self) -> None:
        """Полная очистка кэша."""
        with self._lock:
            self._entries.clear()

    # внутреннее

    @staticmethod
    def _stat(path: str | Path) -> tuple[int, int] | None:
        try:
            info = os.stat(path)
        except OSError:
            return None
        return info.st_mtime_ns, info.st_size

    def _lookup(self, key: str, mtime_ns: int, size: int) -> Any | None:
        with self._lock:
            entry = self._entries.get(key)
            if entry is None or entry[0] != mtime_ns or entry[1] != size:
                return None
            self._entries.move_to_end(key)
            return entry[2]

    def _store(self, key: str, mtime_ns: int, size: int, payload: Any) -> None:
        with self._lock:
            self._entries[key] = (mtime_ns, size, payload)
            self._entries.move_to_end(key)
            while len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)


# Общий кэш приложения: один на процесс, чтобы все вызовы чтения данных
# пользовались одними и теми же разобранными файлами.
_shared_cache = JsonFileCache()


def shared_cache() -> JsonFileCache:
    """Кэш по умолчанию (используется чтением данных)."""
    return _shared_cache
