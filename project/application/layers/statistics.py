import logging
import threading
from datetime import date, datetime

import flet as ft

# Расчёты — через слой сервисов (PLAN §7.1): UI не зависит от места
# реализации обхода данных.
from project.services.aggregation import (
    collect_operator_names,
    get_all_defect_counts,
    get_statistics_for_period,
)
from project.alghorithms.report_generator import generate_excel_report, save_report
from project.application.addition.chart_builder import (
    PRIMARY_CHART_TITLE,
    RETURN_CHART_TITLE,
    create_defect_rate_charts,
    update_pie_chart,
)
from project.application.addition.russian_calendar import RussianCalendarPicker
from project.application.addition.colors import color_mode
from project.application.addition.error_message import show_error
from project.configuration.worker import read_from_json, write_to_json
from project.constants import (
    PRODUCT_TYPES,
    WORKPLACES_BY_PRODUCT,
    get_russian_names,
    normalize_defect_name,
)
from project.core.diagnostics import Diagnostics

logger = logging.getLogger(__name__)


def _page_is_mounted(page) -> bool:
    """
    Слой уже добавлен на страницу.

    Пока флаг не выставлен, page.update() брать нельзя: в flet 0.25 он делит lock с page.add,
    и первичная загрузка не даёт окну появиться. Страница без флага (тесты, сохранение отчёта)
    считается готовой.
    """
    return bool(page) and getattr(page, "_statistics_layer_mounted", True)


def _notify(page, message: str, *, duration: int = 4000) -> None:
    """
    Показывает короткое уведомление (SnackBar).

    Используется рекомендованный в flet 0.25 способ (`page.overlay`).
    """
    if not page:
        return
    try:
        snack = ft.SnackBar(content=ft.Text(message), duration=duration)
        page.overlay.append(snack)
        snack.open = True
        if _page_is_mounted(page):
            page.update()
    except Exception as exc:                    # noqa: BLE001 - уведомление не должно ронять UI
        logger.warning("Не удалось показать уведомление: %s", exc)


def _parse_date_field(raw_value: str | None, field_label: str):
    """
    Разбирает дату из поля фильтра.

    Возвращает (date | None, сообщение_об_ошибке | None).
    Ошибка в случае неверной даты видна и пересчёт не выполняется.
    """
    if not raw_value:
        return None, None
    try:
        return datetime.strptime(raw_value, "%Y-%m-%d").date(), None
    except ValueError:
        return None, (f"Поле «{field_label}»: не удалось разобрать дату "
                      f"«{raw_value}» (ожидается формат ГГГГ-ММ-ДД).")


# Чекбоксы типов дефектов раскладываются по колонкам: по 5 в каждой.
# Колонок столько, сколько нужно, чтобы показать все типы: ничего не скрывается.
DEFECT_TYPES_PER_COLUMN = 5

# Значение выпадающего списка "Технолог", при котором подпись отчёта — "все".
ALL_TECHNOLOGISTS = "Все"


def inverted_period_message(start_date, end_date) -> str | None:
    """Текст ошибки, если начало периода позже окончания. Иначе None."""
    if start_date and end_date and start_date > end_date:
        return (f"Дата начала периода ({start_date:%d.%m.%Y}) позже даты "
                f"окончания ({end_date:%d.%m.%Y}).")
    return None


def apply_selected_date(
    selected_day: date,
    *,
    is_start: bool,
    start_value: str | None,
    end_value: str | None,
) -> tuple[str | None, str | None]:
    """
    Решает, можно ли записать дату, выбранную в календаре.

    Возвращает (новое_значение_поля, сообщение_об_ошибке). Если сообщение задано,
    дату применять нельзя: поле и `state.json` остаются такими, какими были до выбора.
    """
    if not isinstance(selected_day, date):
        return None, "Не удалось разобрать выбранную дату."
    start_raw = selected_day.strftime("%Y-%m-%d") if is_start else start_value
    end_raw = end_value if is_start else selected_day.strftime("%Y-%m-%d")
    start_date, _start_error = _parse_date_field(start_raw, "Дата от")
    end_date, _end_error = _parse_date_field(end_raw, "Дата до")
    message = inverted_period_message(start_date, end_date)
    if message:
        return None, message
    return selected_day.strftime("%Y-%m-%d"), None


def technologist_options(saved: str | None, names: list[str]) -> tuple[list[str], str]:
    """
    Пункты списка "Технолог" и выбранное значение.

    Первым всегда идёт "Все". Остальные — уникальные `operator` из JSON. Сохранённое имя,
    которого сейчас нет в данных, остаётся в списке, чтобы выбор не сбрасывался молча.
    """
    selected = (saved or "").strip() or ALL_TECHNOLOGISTS
    options = [ALL_TECHNOLOGISTS]
    for name in names:
        text = name.strip() if isinstance(name, str) else ""
        if text and text not in options:
            options.append(text)
    if selected not in options:
        options.append(selected)
    return options, selected


def split_columns(items, per_column=DEFECT_TYPES_PER_COLUMN):
    """Раскладывает список по колонкам: по `per_column` элементов, без потерь."""
    return [list(items[i:i + per_column]) for i in range(0, len(items), per_column)]


def canonical_selected_types(saved):
    """
    Приводит сохранённый в `state.json` набор типов дефектов к каноническим именам.

    Формат состояния не меняется (решение владельца: `state.json` используется в исходном виде) —
    меняется только сопоставление: если в файле остались прежние варианты написания (`window_geometry`),
    нужный чекбокс всё равно окажется отмеченным.
    """
    if not isinstance(saved, list):
        return []
    return [normalize_defect_name(name) for name in saved if isinstance(name, str)]


def create_statistics_layer(page=None):
    """
    Собирает и возвращает слой (ft.Column) со всей вкладкой "Статистика":
      - фильтры сверху (тип изделия, рабочие места, даты, технолог, типы дефектов);
      - сводные поля (проверено / брак / годные);
      - круговую диаграмму и легенду;
      - два линейных графика (абсолютные количества по дням: годные, брак
        выбранного типа, зачистка; левый — после возврата, правый — первичная
        проверка);
      - кнопки "Обновить", "Сохранить отчёт", "Обнулить", "Распечатать".

    Параметры:
        page — объект ft.Page (может быть None, если слой создаётся без страницы;
               в этом случае часть действий, требующих page, будет пропущена).

    Возвращает:
        ft.Column — готовый слой для вставки в интерфейс.
    """
    app_colors = color_mode()

    # Загрузка конфигурации из state.json
    saved_product_type = read_from_json("project/configuration/state.json", "product_type")
    saved_workplaces = read_from_json("project/configuration/state.json", "selected_workplaces")
    saved_start_date = read_from_json("project/configuration/state.json", "start_date")
    saved_end_date = read_from_json("project/configuration/state.json", "end_date")
    saved_technologist = read_from_json("project/configuration/state.json", "technologist_name")
    # Сохранённые типы приводятся к каноническим именам (варианты написания
    # из старых состояний продолжают отмечать нужные чекбоксы).
    saved_defect_types = canonical_selected_types(
        read_from_json("project/configuration/state.json", "selected_defect_types"))

    # Элементы управления фильтрами
    # Выбор типа изделия
    type_dropdown = ft.Dropdown(
        label="Тип изделия", label_style=ft.TextStyle(color=app_colors["text"], size=18),
        options=[ft.dropdown.Option(p) for p in PRODUCT_TYPES],
        value=saved_product_type,
        width=304, height=52, text_size=16,
        text_style=ft.TextStyle(weight=ft.FontWeight.W_500),
        color=app_colors["text"], bgcolor=app_colors["inactive"],
        border_color=app_colors["text"], focused_border_color=app_colors["active"],
        border_radius=12, elevation=4, select_icon_enabled_color=app_colors["text"]
    )

    # Контейнер для чекбоксов рабочих мест
    # Слой ещё не на странице. Флаг нужен до первой перестройки чекбоксов:
    # её page.update() иначе берёт lock раньше, чем page.add успеет нарисовать окно.
    if page is not None:
        page._statistics_layer_mounted = False

    workplaces_row = ft.Row(spacing=32, wrap=False)

    def update_workplaces_checkboxes(product_type):
        """
        Перестраивает список чекбоксов рабочих мест в соответствии с выбранным типом изделия.
        Рабочие места раскладываются по колонкам по 3 штуки.
        Значения чекбоксов берутся из saved_workplaces.
        """
        workplaces_row.controls.clear()
        # Список рабочих мест для данного типа изделия
        workplaces_list = WORKPLACES_BY_PRODUCT.get(product_type, [])
        for i in range(0, len(workplaces_list), 3):  # По 3 чекбокса в столбец
            column_controls = []
            for w in workplaces_list[i:i + 3]:
                chk = ft.Checkbox(
                    label_style=ft.TextStyle(
                        color=app_colors["text"], size=16, weight=ft.FontWeight.W_500),
                    fill_color=app_colors["active"],
                    check_color=app_colors["background"],
                    label=w,
                    value=w in saved_workplaces,
                    on_change=lambda e: save_selected_workplaces()
                )
                column_controls.append(chk)
            workplaces_row.controls.append(ft.Column(controls=column_controls, spacing=0))
        if page and getattr(page, "_statistics_layer_mounted", True):
            page.update()

    # Первичное наполнение чекбоксов рабочих мест
    update_workplaces_checkboxes(saved_product_type)

    # Поля дат "от" и "до"
    # Только для чтения, дата выбирается через календарь
    start_date_field = ft.TextField(
        label="Дата от (ГГГГ-ММ-ДД)", label_style=ft.TextStyle(color=app_colors["text"], size=18),
        border_color=app_colors["text"], border_radius=12, width=256, height=52, text_size=16,
        read_only=True, bgcolor=app_colors["inactive"], value=saved_start_date,
        color=app_colors["text"], text_style=ft.TextStyle(weight=ft.FontWeight.W_500))
    end_date_field = ft.TextField(
        label="Дата до (ГГГГ-ММ-ДД)", label_style=ft.TextStyle(color=app_colors["text"], size=18),
        border_color=app_colors["text"], border_radius=12, width=256, height=52, text_size=16,
        read_only=True, bgcolor=app_colors["inactive"], value=saved_end_date,
        color=app_colors["text"], text_style=ft.TextStyle(weight=ft.FontWeight.W_500))

    # Календари в российской нотации ("Пн Вт Ср Чт Пт Сб Вс", неделя с понедельника).
    # Штатный ft.DatePicker подписей дней недели не задаёт, поэтому используется
    # свой календарь (см. russian_calendar.py). Минимум — 2026-01-01, максимум — сегодня.
    _first_date = datetime(year=2026, month=1, day=1)
    _last_date = datetime.now()
    start_date_picker = RussianCalendarPicker(
        page, app_colors, first_date=_first_date, last_date=_last_date,
        initial_date=saved_start_date, title="Дата от",
        on_select=lambda day: on_date_selected(day, start_date_field, is_start=True))
    end_date_picker = RussianCalendarPicker(
        page, app_colors, first_date=_first_date, last_date=_last_date,
        initial_date=saved_end_date, title="Дата до",
        on_select=lambda day: on_date_selected(day, end_date_field, is_start=False))

    def on_date_selected(selected_day, field, is_start):
        """
        Обработчик выбора даты в календаре.

        Некорректный период (начало позже окончания) не записывается ни в поле, ни в state.json:
        остаётся прежняя пара дат, пользователю показывается окно ошибки.
        Календарь к этому моменту уже отметил новый день — выбор возвращается назад.
        """
        if not selected_day:
            return
        new_value, error = apply_selected_date(
            selected_day,
            is_start=is_start,
            start_value=start_date_field.value,
            end_value=end_date_field.value,
        )
        if error:
            picker = start_date_picker if is_start else end_date_picker
            picker.restore_selection(field.value)
            logger.warning("%s", error)
            show_error("Некорректный период", error, page)
            return
        field.value = new_value
        key = "start_date" if is_start else "end_date"
        write_to_json("project/configuration/state.json", key, field.value)
        update_charts_and_statistics()

    def selected_technologist() -> str | None:
        """
        Технолог из списка для фильтра данных.

        "Все" и пустое значение не ограничивают выборку.
        """
        value = (technologist_dropdown.value or "").strip()
        if not value or value == ALL_TECHNOLOGISTS:
            return None
        return value

    def on_technologist_change(e):
        """Сохраняет выбранного технолога и пересчитывает сводку и графики."""
        write_to_json(
            "project/configuration/state.json", "technologist_name",
            e.control.value or ALL_TECHNOLOGISTS)
        update_charts_and_statistics()

    # Технолог: выпадающий список. "Все" — сразу, чтобы окно появилось,
    # не дожидаясь обхода json_protocols. Имена из полей operator подтягиваются
    # вместе с первой загрузкой графиков (см. _refresh_technologist_options).
    technologist_choices, technologist_value = technologist_options(
        saved_technologist, [])
    technologist_dropdown = ft.Dropdown(
        label="Технолог",
        label_style=ft.TextStyle(color=app_colors["text"], size=18),
        options=[ft.dropdown.Option(name) for name in technologist_choices],
        value=technologist_value,
        width=304, height=52, text_size=16,
        text_style=ft.TextStyle(weight=ft.FontWeight.W_500),
        color=app_colors["text"], bgcolor=app_colors["inactive"],
        border_color=app_colors["text"], focused_border_color=app_colors["active"],
        border_radius=12, elevation=4, select_icon_enabled_color=app_colors["text"],
        on_change=on_technologist_change,
    )

    # Контейнер для чекбоксов типов дефектов
    defect_types_row = ft.Row(spacing=16, wrap=False)

    def update_defect_types_list(defect_counts, russian_names):
        """
        Перестраивает список чекбоксов типов дефектов на основе словаря
        встретившихся дефектов и карты русских названий.
        Чекбоксы раскладываются по 5 в колонку (`DEFECT_TYPES_PER_COLUMN`).
        """
        nonlocal saved_defect_types

        available_types = list(defect_counts.keys())
        # Если ничего нет, показывает "general_defect"
        if not available_types:
            available_types = ["general_defect"]

        # Устранят возможные дубликаты и сортирует типы брака
        available_types = sorted(set(available_types))

        defect_types_row.controls.clear()
        # И шаг, и срез равны пяти: по 5 чекбоксов в колонке, все типы видны.
        for column_types in split_columns(available_types):
            col_controls = []
            for dt in column_types:
                display_label = russian_names.get(dt, dt) if russian_names else dt  # название дефекта
                chk = ft.Checkbox(
                    label_style=ft.TextStyle(
                        color=app_colors["text"], size=16, weight=ft.FontWeight.W_500),
                    fill_color=app_colors["active"],
                    check_color=app_colors["background"],
                    label=display_label,
                    data=dt,
                    value=dt in saved_defect_types,
                    on_change=lambda e: save_selected_defect_types()
                )
                col_controls.append(chk)
            defect_types_row.controls.append(ft.Column(controls=col_controls, spacing=0))

        # Если доступен только "general_defect" и он не выбран, выбирается автоматически
        if len(available_types) == 1 and available_types[0] == "general_defect":
            if "general_defect" not in saved_defect_types:
                for col in defect_types_row.controls:
                    for chk in col.controls:
                        if chk.data == "general_defect":
                            chk.value = True
                            break
                save_selected_defect_types()
        if _page_is_mounted(page):
            page.update()

    def save_selected_workplaces():
        """
        Собирает выбранные рабочие места из чекбоксов и сохраняет
        их в state.json, затем пересчитывает статистику и графики.
        """
        selected = []
        for col in workplaces_row.controls:
            for chk in col.controls:
                if chk.value:
                    selected.append(chk.label)
        write_to_json("project/configuration/state.json", "selected_workplaces", selected)
        update_charts_and_statistics()

    def save_selected_defect_types():
        """
        Собирает выбранные типы дефектов (по .data чекбокса) и
        сохраняет их в state.json, затем пересчитывает статистику.
        """
        nonlocal saved_defect_types
        selected = []
        for col in defect_types_row.controls:
            for chk in col.controls:
                if chk.value:
                    selected.append(chk.data)
        write_to_json("project/configuration/state.json", "selected_defect_types", selected)
        saved_defect_types = selected
        update_charts_and_statistics()

    # Поля сводной статистики (проверенные, бракованные, годные)
    checked_schemes = ft.TextField(
        label="Проверено изделий", border_color=app_colors["text"], read_only=True, width=192,
        text_style=ft.TextStyle(size=16, color=app_colors["text"], weight=ft.FontWeight.W_500),
        border_radius=12, value="0", bgcolor=app_colors["inactive"], height=52,
        label_style=ft.TextStyle(color=app_colors["text"], size=18))
    defective_schemes = ft.TextField(
        label="Бракованных изделий", border_color=app_colors["text"], read_only=True, width=192,
        text_style=ft.TextStyle(size=16, color=app_colors["text"], weight=ft.FontWeight.W_500),
        border_radius=12, value="0", bgcolor=app_colors["inactive"], height=52,
        label_style=ft.TextStyle(color=app_colors["text"], size=18))
    good_schemes = ft.TextField(
        label="Годных изделий", border_color=app_colors["text"], read_only=True, width=192,
        text_style=ft.TextStyle(size=16, color=app_colors["text"], weight=ft.FontWeight.W_500),
        border_radius=12, value="0", bgcolor=app_colors["inactive"], height=52,
        label_style=ft.TextStyle(color=app_colors["text"], size=18))
    cleanup_schemes = ft.TextField(
        label="Зачистка", border_color=app_colors["text"], read_only=True, width=192,
        text_style=ft.TextStyle(size=16, color=app_colors["text"], weight=ft.FontWeight.W_500),
        border_radius=12, value="0", bgcolor=app_colors["inactive"], height=52,
        label_style=ft.TextStyle(color=app_colors["text"], size=18))

    # Круговая диаграмма
    reason_chart = ft.PieChart(sections=[], sections_space=1, center_space_radius=32)

    # Контейнер для диаграммы и обозначений дефектов
    center_column_right = ft.Column(controls=[], spacing=0)

    # Контейнеры под линейные графики
    right_chart_container = ft.Container(
        content=ft.Column(
            controls=[
                ft.Text(
                    value=PRIMARY_CHART_TITLE, color=app_colors["text"],
                    weight=ft.FontWeight.BOLD, size=16),
                ft.Text(value="Загрузка...", color=app_colors["text"]),
                ft.Container(height=400, width=850)
            ],
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            spacing=10
        ),
        padding=10,
        border=ft.border.all(2, app_colors["text"]),
        border_radius=10,
        width=900
    )
    left_chart_container = ft.Container(
        content=ft.Column(
            controls=[
                ft.Text(
                    value=RETURN_CHART_TITLE, color=app_colors["text"],
                    weight=ft.FontWeight.BOLD, size=16),
                ft.Text(value="Загрузка...", color=app_colors["text"]),
                ft.Container(height=400, width=850)
            ],
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            spacing=10
        ),
        padding=10,
        border=ft.border.all(2, app_colors["text"]),
        border_radius=10,
        width=900
    )

    # Индикатор занятости: показывается, пока идёт чтение и расчёт.
    progress_ring = ft.ProgressRing(width=18, height=18, stroke_width=2,
                                    color=app_colors["text"], visible=False)
    # Пересчёт не запускается повторно, пока предыдущий не завершён: иначе
    # быстрые клики по фильтрам порождают параллельные проходы по данным.
    recalculation_lock = threading.Lock()

    def _set_busy(is_busy: bool) -> None:
        try:
            progress_ring.visible = is_busy
            if _page_is_mounted(page):
                page.update()
        except Exception as exc:                    # noqa: BLE001 - индикатор не должен ронять UI
            logger.debug("Индикатор занятости не обновлён: %s", exc)

    def _refresh_technologist_options() -> None:
        """Подтягивает новые имена технологов, не сбрасывая текущий выбор."""
        try:
            choices, _selected = technologist_options(
                technologist_dropdown.value, collect_operator_names())
        except Exception as exc:                    # noqa: BLE001 - список не должен ронять пересчёт
            logger.warning("Не удалось обновить список технологов: %s", exc)
            return
        technologist_dropdown.options = [ft.dropdown.Option(name) for name in choices]
        if technologist_dropdown.value not in choices:
            technologist_dropdown.value = ALL_TECHNOLOGISTS

    def _recalculate(e=None):
        """
        Собирает фильтры, читает данные, обновляет все поля статистики, графики и круговую диаграмму.
        Вызывается при изменении любого фильтра и по кнопке "Обновить".
        """
        # Сбор выбранных рабочих мест
        selected_workplaces = []
        for col in workplaces_row.controls:
            for chk in col.controls:
                if chk.value:
                    selected_workplaces.append(chk.label)

        # Если ничего не выбрано, отображает уведомление
        if not selected_workplaces:
            _notify(page, "Выберите хотя бы одно рабочее место")
            return

        # Разбор дат: некорректная дата больше не "выключает" фильтр молча
        start_date, start_error = _parse_date_field(start_date_field.value, "Дата от")
        if start_error:
            logger.warning("%s", start_error)
            show_error("Некорректная дата", start_error, page)
            return
        end_date, end_error = _parse_date_field(end_date_field.value, "Дата до")
        if end_error:
            logger.warning("%s", end_error)
            show_error("Некорректная дата", end_error, page)
            return
        period_error = inverted_period_message(start_date, end_date)
        if period_error:
            # Даты в полях уже стоят (сохранённое состояние или "Обновить").
            # Пересчёт не запускаем и значения полей не меняем.
            logger.warning("%s", period_error)
            show_error("Некорректный период", period_error, page)
            return

        _refresh_technologist_options()

        # Диагностика чтения заполняется ядром: пропущенные файлы, аномалии формата
        diagnostics = Diagnostics()

        # Обновление списка доступных типов дефектов
        operator = selected_technologist()
        all_defect_counts = get_all_defect_counts(
            selected_workplaces, start_date, end_date, diagnostics, operator)
        # Список рабочих мест непуст (проверено выше), поэтому подстановка
        # несуществующего "КОНВЕЙЕР-3" больше не нужна.
        primary_workplace = selected_workplaces[0]
        russian_names = get_russian_names(primary_workplace)
        update_defect_types_list(all_defect_counts, russian_names)

        # Сбор выбранных типов дефектов
        selected_defect_types = []
        for col in defect_types_row.controls:
            for chk in col.controls:
                if chk.value:
                    selected_defect_types.append(chk.data)

        # Если ни один тип не выбран
        if not selected_defect_types:
            _notify(page, "Выберите хотя бы один тип дефекта")
            right_chart_container.content = ft.Column(
                controls=[
                    ft.Text(
                        value=PRIMARY_CHART_TITLE, color=app_colors["text"],
                        weight=ft.FontWeight.BOLD, size=16),
                    ft.Text(value="Нет данных (не выбран тип дефекта)", color=app_colors["text"]),
                    ft.Container(height=400, width=850)
                ],
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=10
            )
            left_chart_container.content = ft.Column(
                controls=[
                    ft.Text(
                        value=RETURN_CHART_TITLE,
                        color=app_colors["text"], weight=ft.FontWeight.BOLD, size=16),
                    ft.Text(value="Нет данных (не выбран тип дефекта)", color=app_colors["text"]),
                    ft.Container(height=400, width=850)
                ],
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=10
            )
            # Диаграмма скрывается
            center_column_right.controls = []
            if _page_is_mounted(page):
                page.update()
            return

        # Агрегированная статистика за период
        total, good, defective, cleanup, defect_counts = get_statistics_for_period(
            selected_workplaces, start_date, end_date, selected_defect_types, diagnostics, operator)

        checked_schemes.value = str(total)
        defective_schemes.value = str(defective)
        good_schemes.value = str(good)
        cleanup_schemes.value = str(cleanup)

        # Построение линейных графиков
        charts = create_defect_rate_charts(
            selected_workplaces, start_date, end_date, selected_defect_types, diagnostics, operator)
        if len(charts) == 2:
            # charts[0] — левый график (после возврата)
            # charts[1] — правый график (первичная проверка)
            left_chart_container.content = charts[0].content
            right_chart_container.content = charts[1].content

        # Круговая диаграмма и обозначения
        update_pie_chart(
            center_column_right, reason_chart, good, defect_counts, selected_defect_types,
            primary_workplace, app_colors, checked_schemes, defective_schemes, good_schemes,
            cleanup_schemes, cleanup)

        # Проблемы чтения попадают в лог и в уведомление, чтобы цифры не выглядели "просто нулями".
        if diagnostics.has_issues:
            logger.warning("Чтение данных завершено с замечаниями: %s", diagnostics.summary())
            _notify(page, f"Внимание: {diagnostics.summary()}", duration=7000)
        else:
            logger.debug("Чтение данных без замечаний: %s", diagnostics.summary())

        if _page_is_mounted(page):
            page.update()

    def update_charts_and_statistics(e=None):
        """
        Обёртка над пересчётом: защита от наложения и индикатор занятости.

        Второй запуск во время первого игнорируется, пользователь видит индикатор.
        """
        if not recalculation_lock.acquire(blocking=False):
            logger.info("Пересчёт уже выполняется — повторный запуск пропущен")
            _notify(page, "Пересчёт уже выполняется…", duration=1500)
            return
        logger.info("Пересчёт статистики")
        _set_busy(True)
        try:
            _recalculate(e)
            logger.info("Пересчёт статистики завершён")
        except Exception:
            logger.exception("Пересчёт статистики прерван")
            raise
        finally:
            _set_busy(False)
            recalculation_lock.release()

    def on_type_change(e):
        """
        Обработчик смены типа изделия. Сбрасывает выбранные типы дефектов,
        перестраивает чекбоксы рабочих мест и инициирует пересчёт статистики.
        """
        nonlocal saved_defect_types

        write_to_json("project/configuration/state.json", "product_type", e.control.value)
        update_workplaces_checkboxes(e.control.value)
        saved_defect_types = []
        write_to_json("project/configuration/state.json", "selected_defect_types", saved_defect_types)
        update_charts_and_statistics()

    # Открытие календарей по клику на поле
    def on_open_start_calendar(e):
        start_date_picker.open()
    def on_open_end_calendar(e):
        end_date_picker.open()

    # Привязывает обработчики к элементам управления
    type_dropdown.on_change = on_type_change
    start_date_field.on_click = on_open_start_calendar
    end_date_field.on_click = on_open_end_calendar

    # Стили для группы кнопок внизу
    button_styles = [
        ft.ButtonStyle(
            shape=ft.RoundedRectangleBorder(radius=ft.BorderRadius(
                top_left=12, top_right=0, bottom_right=0, bottom_left=12)),
            overlay_color=app_colors["hover"], bgcolor=app_colors["inactive"],
            color=app_colors["text"], animation_duration=300,
            text_style=ft.TextStyle(size=20, weight=ft.FontWeight.BOLD)),
        ft.ButtonStyle(
            shape=ft.RoundedRectangleBorder(radius=0), overlay_color=app_colors["hover"],
            bgcolor=app_colors["inactive"], color=app_colors["text"],
            text_style=ft.TextStyle(size=20, weight=ft.FontWeight.BOLD), animation_duration=300),
        ft.ButtonStyle(
            shape=ft.RoundedRectangleBorder(radius=ft.BorderRadius(
                top_left=0, top_right=12, bottom_right=12, bottom_left=0)),
            overlay_color=app_colors["hover"], bgcolor=app_colors["inactive"],
            color=app_colors["text"], animation_duration=300,
            text_style=ft.TextStyle(size=20, weight=ft.FontWeight.BOLD))
    ]

    # Левый блок с фильтрами
    left_controls = ft.Column(
        controls=[
            # Тип изделия + технолог
            ft.Row(
                controls=[type_dropdown, technologist_dropdown]
            ),
            # Рабочие места
            ft.Row(
                controls=[
                    ft.Text(value="Рабочие места:", size=16, color=app_colors["text"]),
                    workplaces_row
                ]
            ),
            # Даты "от" и "до" с кнопками календаря
            ft.Row(
                controls=[
                    ft.Row(
                        controls=[
                            start_date_field,
                            ft.IconButton(
                                icon=ft.icons.CALENDAR_MONTH, icon_color=app_colors["active"],
                                on_click=on_open_start_calendar)
                        ]
                    ),
                    ft.Row(
                        controls=[
                            end_date_field,
                            ft.IconButton(
                                icon=ft.icons.CALENDAR_MONTH, icon_color=app_colors["active"],
                                on_click=on_open_end_calendar)
                        ]
                    )
                ]
            ),
            # Типы дефектов
            ft.Row(
                controls=[
                    ft.Text(
                        value="Типы дефектов:", size=16, color=app_colors["text"]),
                    defect_types_row
                ]
            )
        ],
        spacing=12
    )

    # Верхний блок: фильтры слева и круговая диаграмма справа
    center_upper_row = ft.Row(
        controls=[
            ft.Container(width=4),
            ft.Container(content=left_controls),
            center_column_right,
            ft.Container(width=4)
        ]
    )

    # Обработчики нижних кнопок
    def on_print_button_click(e):
        """Открывает окно печати Excel-файла"""
        from project.alghorithms.excel_processing import excel_processing
        excel_processing()

    def reset_fields(e):
        """Сбрасывает поля сводной статистики в "0"."""
        good_schemes.value = "0"
        defective_schemes.value = "0"
        checked_schemes.value = "0"
        cleanup_schemes.value = "0"
        if _page_is_mounted(page):
            page.update()

    def on_save_report_button_click(e):
        """
        Формирует Excel-отчёт с текущими фильтрами и открывает
        диалог сохранения файла. После выбора пути — запускает сохранение.
        """
        # Разбор выбранных рабочих мест
        selected_workplaces = []
        for col in workplaces_row.controls:
            for chk in col.controls:
                if chk.value:
                    selected_workplaces.append(chk.label)
        if not selected_workplaces:
            return

        # Разбор выбранных типов дефектов
        selected_defect_types = []
        for col in defect_types_row.controls:
            for chk in col.controls:
                if chk.value:
                    selected_defect_types.append(chk.data)
        if not selected_defect_types:
            return

        # Разбор дат тем же валидатором, что и при обновлении графиков:
        # при ошибке выгрузка не выполняется, пользователь видит причину
        start_date, date_error = _parse_date_field(start_date_field.value, "Дата от")
        end_date, end_error = _parse_date_field(end_date_field.value, "Дата до")
        if date_error or end_error:
            message = date_error or end_error
            logger.warning("Выгрузка отчёта отменена: %s", message)
            show_error("Некорректная дата", message, page)
            return
        period_error = inverted_period_message(start_date, end_date)
        if period_error:
            logger.warning("Выгрузка отчёта отменена: %s", period_error)
            show_error("Некорректный период", period_error, page)
            return

        product_type = type_dropdown.value
        technologist = technologist_dropdown.value or ALL_TECHNOLOGISTS

        # Генерация книги Excel с отчётом.
        # Ошибки формирования отчёта показываются пользователю, а не теряются
        # в консоли (содержимое отчёта при этом не меняется).
        try:
            wb = generate_excel_report(
                selected_workplaces, start_date, end_date, selected_defect_types, product_type, technologist)
        except Exception as exc:                          # noqa: BLE001
            logger.exception("Не удалось сформировать отчёт")
            show_error("Не удалось сформировать отчёт",
                       f"{type(exc).__name__}: {exc}", page)
            return

        def on_save_result(e: ft.FilePickerResultEvent):
            """
            Обратный вызов, вызываемый после того, как пользователь выбрал путь в диалоге
            сохранения. Сохраняет XLSX и (асинхронно) запускает конвертацию в PDF.
            """
            if not e.path:
                return
            save_report(wb, e.path)
            _notify(page, f"Отчет сохранен: {e.path}")

        # FilePicker добавляется в page.overlay
        save_dialog = ft.FilePicker(on_result=on_save_result)
        if page:
            page.overlay.append(save_dialog)
            page.update()
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")  # "Отчет_<изделие>_<timestamp>.xlsx"
            save_dialog.save_file(
                allowed_extensions=["xlsx"],
                file_name=f"Отчет_{product_type}_{timestamp}.xlsx"
            )

    # Итоговая композиция вкладки
    result = ft.Column(
        controls=[
            # Заголовок, фильтры, диаграмма и графики
            ft.Container(
                content=ft.Column(
                    controls=[
                        # Заголовок вкладки
                        ft.Row(
                            controls=[
                                ft.Container(width=700),
                                ft.Text(
                                    value="Система анализа результатов инспекции", size=20,
                                    weight=ft.FontWeight.BOLD, color=app_colors["text"]),
                                ft.Container(width=700)
                            ]
                        ),
                        center_upper_row,
                        # Линейные графики
                        ft.Row(
                            controls=[left_chart_container, right_chart_container],
                            alignment=ft.MainAxisAlignment.CENTER, spacing=4)
                    ]
                ),
                padding=4,
                border=ft.border.all(3, app_colors["text"]),
                border_radius=10,
                width=1920,
                margin=ft.margin.only(left=10, top=0, right=10, bottom=4)
            ),
            # Нижний ряд кнопок
            ft.Row(
                controls=[
                    progress_ring,
                    ft.ElevatedButton(
                        text="Обновить", style=button_styles[0], width=196,
                        height=40, on_click=update_charts_and_statistics),
                    ft.ElevatedButton(
                        text="Сохранить отчёт", style=button_styles[1], width=196,
                        height=40, on_click=on_save_report_button_click),
                    ft.ElevatedButton(
                        text="Обнулить", style=button_styles[1], width=196,
                        height=40, on_click=reset_fields),
                    ft.ElevatedButton(
                        text="Распечатать", style=button_styles[2], width=196,
                        height=40, on_click=on_print_button_click)
                ],
                alignment=ft.MainAxisAlignment.CENTER,
                spacing=8
            )
        ],
        spacing=0,
        horizontal_alignment=ft.CrossAxisAlignment.CENTER
    )

    # Чтение json_protocols не должно занимать поток, который ещё не вернул
    # слой в page.add: иначе окно не появляется, пока не прочитан каталог.
    # page.update() до добавления слоя в flet 0.25 берёт тот же lock, что и
    # page.add, поэтому до монтирования обновления пропускаются.
    if page:
        # Монтирование выставляет building_the_application после page.add.
        # До этого page.update() пропускается: иначе он берёт тот же lock,
        # что и добавление слоя, и окно не появляется.
        def _load_after_page_is_ready() -> None:
            # Строка пишется до обхода каталога: иначе при схеме версии 3
            # консоль молчит всё время чтения, что неотличимо от зависания.
            logger.info("Загрузка данных начата")
            # Имена технологов собирает сам пересчёт — один проход по каталогу.
            # Повторный обход на тысячах файлов держит колесо без новой пользы.
            update_charts_and_statistics()

        try:
            page.run_thread(_load_after_page_is_ready)
        except Exception as exc:                    # noqa: BLE001 - запуск не должен ронять UI
            logger.warning("Не удалось запустить первичную загрузку: %s", exc)
            page._statistics_layer_mounted = True
    return result
