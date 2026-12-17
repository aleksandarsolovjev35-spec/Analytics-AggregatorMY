"""
Единый сервис агрегации.

Одна точка входа для всех расчётов сводки и списка типов дефектов.
Реализация — в `project.alghorithms.data_parsing`, здесь — стабильный интерфейс слоя сервисов.
"""

from __future__ import annotations

from project.alghorithms.data_parsing import (
    StatisticsEntry,
    collect_operator_names,
    get_all_defect_counts,
    get_statistics_for_period,
    iter_statistics_entries,
    summarize_statistics,
)

__all__ = [
    "StatisticsEntry",
    "collect_operator_names",
    "get_all_defect_counts",
    "get_statistics_for_period",
    "iter_statistics_entries",
    "summarize_statistics",
]
