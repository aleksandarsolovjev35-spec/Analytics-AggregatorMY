"""
Настройка логирования приложения.

Ошибки уходят в `print()`, которого в GUI-сборке (`pythonw.exe`) просто не существует —
диагностика теряется полностью. Здесь создаётся единая точка настройки:
файл в каталоге логов + консоль (если есть).

Путь к логам настраивается переменной окружения `ANALYTICS_LOG_DIR`;
по умолчанию — `logs/` рядом с корнем проекта.
"""

from __future__ import annotations

import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

DEFAULT_LEVEL = os.environ.get("ANALYTICS_LOG_LEVEL", "INFO").upper()
LOG_FORMAT = "%(asctime)s %(levelname)-8s %(name)s: %(message)s"
MAX_BYTES = 2 * 1024 * 1024
BACKUP_COUNT = 5

_configured = False


def log_dir() -> Path:
    """
    Каталог логов (создаётся при необходимости).

    По умолчанию — `logs` рядом с рабочим каталогом, если его там нет — рядом
    с приложением; переопределяется переменной `ANALYTICS_LOG_DIR`.
    """
    override = os.environ.get("ANALYTICS_LOG_DIR")
    if override:
        path = Path(override)
    else:
        from project.core.io.paths import _default_location
        path = _default_location("logs")
    path.mkdir(parents=True, exist_ok=True)
    return path


def setup_logging(level: str | int | None = None) -> Path | None:
    """
    Идемпотентно настраивает корневой объект управления журналированием.

    Возвращает путь к файлу лога либо None, если файл создать не удалось
    (например, нет прав) — приложение продолжит работать с консольным логом.
    """
    global _configured
    root = logging.getLogger()
    if _configured:
        return getattr(root, "_analytics_log_file", None)

    root.setLevel(level or DEFAULT_LEVEL)

    # Без построчного сброса лог загрузки копится в буфере stderr и
    # "очень долго не пишется", пока идёт чтение json_protocols.
    for stream in (sys.stderr, sys.stdout):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(line_buffering=True)
            except (OSError, ValueError):
                pass

    formatter = logging.Formatter(LOG_FORMAT)

    console = logging.StreamHandler(stream=sys.stderr)
    console.setFormatter(formatter)
    root.addHandler(console)

    log_file: Path | None = None
    try:
        log_file = log_dir() / "app.log"
        file_handler = RotatingFileHandler(
            log_file, maxBytes=MAX_BYTES, backupCount=BACKUP_COUNT, encoding="utf-8")
        file_handler.setFormatter(formatter)
        root.addHandler(file_handler)
    except OSError as exc:                      # нет прав/диска — не роняем приложение
        root.warning("Не удалось создать файл лога: %s", exc)

    _configured = True
    root._analytics_log_file = log_file         # type: ignore[attr-defined]
    return log_file
