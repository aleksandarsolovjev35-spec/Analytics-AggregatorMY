"""
Отложенная запись состояния.

Частые изменения одного и того же ключа состояния не должны переписывать `state.json`
на каждое событие (атомарная запись с `fsync` — реальный дисковый ввод-вывод).
Дебаунс объединяет серию изменений в одну запись, не меняя ни содержимого файла, ни его формата.

Поведение:
* `save(key, value)` — запоминает значение и (пере)взводит таймер;
* по истечении `delay` секунд без новых изменений все накопленные ключи записываются одним вызовом;
* `flush()` — записать немедленно (например, перед выходом);
* ошибки записи не теряются: они попадают в журнал.

Модуль не зависит от Flet — его можно тестировать без графической среды.
"""

from __future__ import annotations

import logging
import threading
from typing import Any, Callable

logger = logging.getLogger(__name__)

DEFAULT_DELAY = 0.6


class DebouncedSaver:
    """Объединяет частые изменения состояния в одну отложенную запись."""

    def __init__(
        self,
        write: Callable[[str, Any], None],
        *,
        delay: float = DEFAULT_DELAY,
    ) -> None:
        self._write = write
        self._delay = delay
        self._lock = threading.Lock()
        self._pending: dict[str, Any] = {}
        self._timer: threading.Timer | None = None

    def save(self, key: str, value: Any) -> None:
        """Запомнить изменение и перевзвести таймер."""
        with self._lock:
            self._pending[key] = value
            if self._timer is not None:
                self._timer.cancel()
            self._timer = threading.Timer(self._delay, self.flush)
            self._timer.daemon = True
            self._timer.start()

    def flush(self) -> None:
        """Записать всё накопленное немедленно (по таймеру или вручную)."""
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            pending, self._pending = self._pending, {}
        for key, value in pending.items():
            try:
                self._write(key, value)
            except Exception as exc:                    # noqa: BLE001 - сохранение не должно ронять UI
                logger.warning("Не удалось сохранить %s: %s", key, exc)