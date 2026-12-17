"""
Слой сервисов: расчёты, не зависящие от UI.

UI вызывает сервисы, сервисы — ядро (`project.core`) и чтение данных.
Обратного потока зависимостей нет: сервисы не знают про Flet.
"""

__all__ = ["aggregation"]


def __getattr__(name: str) -> object:  # pragma: no cover - удобный доступ к подмодулям
    if name == "aggregation":
        from project.services import aggregation

        return aggregation
    raise AttributeError(name)
