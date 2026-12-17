"""
Сбор диагностики при чтении данных.

Файлы не отвергаются, но программа обязана знать и показывать,
что именно было прочитано, что пропущено и почему. Каждый пропуск попадает в счётчик и пример.
"""

from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

# Ограничение на количество сохраняемых примеров, чтобы не расти в памяти
# на больших каталогах.
MAX_EXAMPLES = 20


@dataclass
class Diagnostics:
    """Счётчики и примеры проблем, встреченных при чтении данных."""

    files_read: int = 0
    files_skipped: int = 0
    items_skipped: int = 0
    notes: int = 0
    reasons: Counter[str] = field(default_factory=Counter)
    examples: list[tuple[str, str]] = field(default_factory=list)

    # регистрация событий
    def read(self) -> None:
        """Успешно прочитанный файл."""
        self.files_read += 1

    def skip_file(self, path: object, reason: str) -> None:
        """Файл пропущен целиком."""
        self.files_skipped += 1
        self._remember(str(path), reason)

    def skip_item(self, path: object, reason: str) -> None:
        """Пропущен отдельный элемент внутри файла (файл прочитан)."""
        self.items_skipped += 1
        self._remember(str(path), reason)

    def note(self, reason: str) -> None:
        """Замечание без привязки к файлу (например, особенность формата)."""
        self.notes += 1
        self.reasons[reason] += 1

    # служебное
    def _remember(self, source: str, reason: str) -> None:
        self.reasons[reason] += 1
        if len(self.examples) < MAX_EXAMPLES:
            self.examples.append((source, reason))
            logger.warning("Пропущено: %s (%s)", source, reason)
        else:
            logger.debug("Пропущено: %s (%s)", source, reason)

    def merge(self, other: "Diagnostics") -> None:
        """Сливает диагностику дочернего прохода в текущую."""
        self.files_read += other.files_read
        self.files_skipped += other.files_skipped
        self.items_skipped += other.items_skipped
        self.notes += other.notes
        self.reasons.update(other.reasons)
        for item in other.examples:
            if len(self.examples) >= MAX_EXAMPLES:
                break
            self.examples.append(item)

    @property
    def has_issues(self) -> bool:
        return bool(self.files_skipped or self.items_skipped or self.reasons)

    def summary(self) -> str:
        """Короткая человекочитаемая сводка для логов и уведомлений в UI."""
        if not self.has_issues:
            return f"Обработано файлов: {self.files_read}"
        parts = [
            f"Обработано файлов: {self.files_read}",
            f"пропущено файлов: {self.files_skipped}",
            f"пропущено записей: {self.items_skipped}",
        ]
        top = ", ".join(f"{reason} ×{count}" for reason, count in self.reasons.most_common(5))
        if top:
            parts.append(f"причины: {top}")
        return "; ".join(parts)
