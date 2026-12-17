"""
Календарь в российской нотации для выбора даты.

Штатный `ft.DatePicker` (Flet 0.25) не позволяет задать подписи дней недели:
они берутся из локали Flutter, а параметра вроде `weekday_labels` у виджета нет.
Поэтому календарь написан свой — на обычных контролах Flet:

* неделя начинается с понедельника, заголовки — «Пн Вт Ср Чт Пт Сб Вс» (`WEEKDAY_NAMES_RU` из `project.constants`);
* месяцы — по-русски ("Август 2026");
* доступны только даты в `[first_date, last_date]`, остальные дни затемнены и не выбираются;
* листание по месяцам кнопками "‹" / "›";
* календарь всегда в светлой теме (светлый фон диалога, тёмный текст) независимо от тёмной темы основного окна.

Чистая логика (`month_grid`, `shift_month`) не зависит
от страницы и покрыта тестами; виджет лишь рисует её и зовёт `on_select`.
"""

from __future__ import annotations

import calendar
import logging
from datetime import date, datetime

import flet as ft

from project.application.addition.colors import light_color_mode
from project.constants import MONTH_NAMES_RU, WEEKDAY_NAMES_RU

logger = logging.getLogger(__name__)

__all__ = [
    "WEEKDAY_NAMES_RU",
    "MONTH_NAMES_RU",
    "month_grid",
    "shift_month",
    "RussianCalendarPicker",
    "CALENDAR_DIALOG_BG",
    "CALENDAR_SELECTED_TEXT",
]

_CELL = 36

# Календарь — всегда светлый: фон диалога белый, текст и акценты —
# из светлой палитры (`light_color_mode`), а не из тёмной темы приложения.
CALENDAR_DIALOG_BG = "#ffffff"
CALENDAR_SELECTED_TEXT = "#ffffff"


def month_grid(year: int, month: int) -> list[list[date | None]]:
    """
    Сетка месяца: недели по 7 дней, первая колонка — понедельник.

    Пустые клетки в начале/конце месяца — `None`.
    """
    first_weekday, days_in_month = calendar.monthrange(year, month)
    cells: list[date | None] = [None] * first_weekday
    cells.extend(date(year, month, day) for day in range(1, days_in_month + 1))
    while len(cells) % 7:
        cells.append(None)
    return [cells[i:i + 7] for i in range(0, len(cells), 7)]


def shift_month(year: int, month: int, delta: int) -> tuple[int, int]:
    """Сдвигает месяц на `delta` (например, -1 / +1) с переходом через год."""
    index = (year * 12 + (month - 1)) + delta
    return index // 12, index % 12 + 1


def _as_date(value) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return datetime.strptime(value, "%Y-%m-%d").date()
        except ValueError:
            return None
    return None


class RussianCalendarPicker:
    """
    Диалог календаря на русском.

    Параметры:
        page         — ft.Page (может быть None: диалог просто строится);
        app_colors   — игнорируется для оформления: календарь всегда в светлой теме (см. `CALENDAR_DIALOG_BG`);
        first_date, last_date — границы выбора (включительно);
        initial_date — выбранная дата / месяц, с которого открыть календарь;
        on_select    — callable(date), вызывается при выборе дня;
        title        — заголовок диалога.

    Открывается методом `open()`. Выбранная дата — в `selected_date`.
    """

    def __init__(self, page=None, app_colors=None, *, first_date=None, last_date=None,
                 initial_date=None, on_select=None, title="Выберите дату"):
        self.page = page
        # Светлая тема всегда
        self.app_colors = light_color_mode()
        self.first_date = _as_date(first_date)
        self.last_date = _as_date(last_date)
        self.selected_date = _as_date(initial_date)
        self.on_select = on_select

        anchor = self.selected_date or self.last_date or date.today()
        self._year, self._month = anchor.year, anchor.month

        self._month_label = ft.Text(
            "", size=18, weight=ft.FontWeight.BOLD, color=self.app_colors["text"])
        self._grid = ft.Column(spacing=2)
        self._prev_button = ft.IconButton(
            icon=ft.icons.ARROW_BACK_IOS, icon_color=self.app_colors["active"],
            on_click=lambda e: self._shift(-1))
        self._next_button = ft.IconButton(
            icon=ft.icons.ARROW_FORWARD_IOS, icon_color=self.app_colors["active"],
            on_click=lambda e: self._shift(1))

        self.dialog = ft.AlertDialog(
            modal=True,
            bgcolor=CALENDAR_DIALOG_BG,
            title=ft.Text(
                title, color=self.app_colors["text"], weight=ft.FontWeight.BOLD, size=18),
            content=ft.Column(
                controls=[
                    ft.Row(
                        controls=[self._prev_button, self._month_label, self._next_button],
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
                    ft.Row(
                        controls=[
                            ft.Text(
                                name, width=_CELL, text_align=ft.TextAlign.CENTER, size=13,
                                weight=ft.FontWeight.BOLD, color=self.app_colors["text"])
                            for name in WEEKDAY_NAMES_RU
                        ],
                        spacing=2),
                    self._grid,
                ],
                spacing=6, tight=True),
            actions=[
                ft.TextButton(
                    "Отмена",
                    style=ft.ButtonStyle(color=self.app_colors["text"]),
                    on_click=lambda e: self._close()),
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        self._rebuild()

    def _can_shift(self, delta: int) -> bool:
        year, month = shift_month(self._year, self._month, delta)
        first = date(year, month, 1)
        last = date(year, month, calendar.monthrange(year, month)[1])
        if self.first_date and last < self.first_date:
            return False
        if self.last_date and first > self.last_date:
            return False
        return True

    def _shift(self, delta: int) -> None:
        if not self._can_shift(delta):
            return
        self._year, self._month = shift_month(self._year, self._month, delta)
        self._rebuild()
        self._refresh()

    def _is_selectable(self, day: date) -> bool:
        if self.first_date and day < self.first_date:
            return False
        if self.last_date and day > self.last_date:
            return False
        return True

    # построение

    def _rebuild(self) -> None:
        self._month_label.value = f"{MONTH_NAMES_RU[self._month - 1]} {self._year}"
        self._prev_button.disabled = not self._can_shift(-1)
        self._next_button.disabled = not self._can_shift(1)
        self._grid.controls = [
            ft.Row(controls=[self._cell(day) for day in week], spacing=2)
            for week in month_grid(self._year, self._month)
        ]

    def _cell(self, day: date | None) -> ft.Container:
        if day is None:
            return ft.Container(width=_CELL, height=_CELL)
        selectable = self._is_selectable(day)
        is_selected = day == self.selected_date
        is_today = day == date.today()
        text_color = CALENDAR_SELECTED_TEXT if is_selected else (
            self.app_colors["text"] if selectable else self.app_colors["unclickable"])
        return ft.Container(
            width=_CELL, height=_CELL,
            alignment=ft.alignment.center,
            bgcolor=self.app_colors["active"] if is_selected else None,
            border=ft.border.all(1, self.app_colors["active"]) if is_today and not is_selected else None,
            border_radius=18,
            content=ft.Text(str(day.day), size=14, text_align=ft.TextAlign.CENTER,
                            color=text_color,
                            weight=ft.FontWeight.BOLD if is_selected else ft.FontWeight.NORMAL),
            data=day,
            on_click=(lambda e, d=day: self._on_day_selected(d)) if selectable else None,
        )

    # действия

    def _on_day_selected(self, day: date) -> None:
        if not self._is_selectable(day):
            return
        self.selected_date = day
        self._rebuild()
        self._refresh()
        self._close()
        if self.on_select is not None:
            try:
                self.on_select(day)
            except Exception as exc:                    # noqa: BLE001 - выбор не должен ронять UI
                logger.warning("Обработчик выбора даты не сработал: %s", exc)

    def restore_selection(self, value) -> None:
        """
        Возвращает прежнюю выбранную дату, не вызывая `on_select`.

        Нужно, когда выбранный день отвергнут (например, начало периода позже окончания):
        календарь уже отметил день до вызова обработчика.
        """
        self.selected_date = _as_date(value)
        anchor = self.selected_date or self.last_date or date.today()
        self._year, self._month = anchor.year, anchor.month
        self._rebuild()
        self._refresh()

    def _close(self) -> None:
        try:
            if self.page:
                self.page.close(self.dialog)
            else:
                self.dialog.open = False
        except Exception as exc:                    # noqa: BLE001 - закрытие не должно ронять UI
            logger.debug("Диалог календаря не закрыт: %s", exc)

    def _refresh(self) -> None:
        try:
            # До page.add обновление берёт тот же lock, что и добавление слоя,
            # и окно при запуске не появляется.
            if self.page and getattr(self.page, "_statistics_layer_mounted", True):
                self.page.update()
        except Exception as exc:                    # noqa: BLE001 - обновление не должно ронять UI
            logger.debug("Календарь не обновлён: %s", exc)

    def open(self) -> None:
        """Открывает диалог календаря на странице."""
        if self.page is None:
            self.dialog.open = True
            return
        try:
            self.page.open(self.dialog)
        except Exception as exc:                    # noqa: BLE001 - открытие не должно ронять UI
            logger.warning("Не удалось открыть календарь: %s", exc)
            self.dialog.open = True
            if getattr(self.page, "_statistics_layer_mounted", True):
                self.page.update()
