"""
Точка входа приложения «Система анализа результатов инспекции изделий».

Что добавлено:

* настройка логирования — раньше все ошибки писались в `print()`, которого
  в GUI-сборке (`pythonw.exe`) попросту нет, поэтому диагностика терялась;
* перехват непредвиденных исключений: они попадают в лог с трейсбеком,
  а не остаются «молчаливым» падением окна.
"""

from __future__ import annotations

import logging
import sys

import flet as ft

from project.application.build import building_the_application
from project.core.logging_setup import setup_logging

logger = logging.getLogger(__name__)


def _handle_unexpected_exception(exc_type, exc_value, exc_traceback) -> None:
    """Пишет непредвиденную ошибку в лог (Ctrl+C — обычное поведение)."""
    if issubclass(exc_type, KeyboardInterrupt):
        sys.__excepthook__(exc_type, exc_value, exc_traceback)
        return
    logger.critical("Непредвиденная ошибка", exc_info=(exc_type, exc_value, exc_traceback))


def main() -> None:
    """Запускает логирование и графическое приложение."""
    log_file = setup_logging()
    sys.excepthook = _handle_unexpected_exception
    logger.info("Запуск приложения. Файл журнала: %s", log_file or "недоступен")
    ft.app(target=building_the_application)


if __name__ == "__main__":
    main()
