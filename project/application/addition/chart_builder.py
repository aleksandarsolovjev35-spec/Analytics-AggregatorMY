import logging
import math

import flet as ft

from project.alghorithms.data_parsing import chart_series_by_return
from project.application.addition.colors import color_mode
from project.constants import (
    CATEGORY_NAMES, CATEGORY_COLORS, WEEKDAY_NAMES_RU, get_russian_names,
)
from project.core.diagnostics import Diagnostics

logger = logging.getLogger(__name__)

# Каждый тип имеет свой цвет, а палитры рабочих мест ниже лишь уточняют его.
# Серый остаётся только для типа браков "Неизвестный".
DEFECT_COLORS: dict[str, str] = {
    "good": ft.colors.GREEN,
    "glass": "#f07832",                        # оранжевый
    "flatness": "#c89b00",                     # тёмно-жёлтый
    "sinks": "#0096ff",                        # голубой
    "welding": ft.colors.AMBER,                # расширенный набор `main`
    "omission": ft.colors.CYAN,
    "omission_short": ft.colors.CYAN,          # тот же цвет, что у omission
    "platform": ft.colors.DEEP_PURPLE,
    "platform_contacts_overlap": ft.colors.DEEP_PURPLE,
    "contacts": ft.colors.DEEP_ORANGE,
    "glass_on_contacts": ft.colors.BLUE_200,
    "mechanics": ft.colors.PURPLE,
    "black_spots_omission": ft.colors.BLACK,
    "uneven_heights": ft.colors.BROWN,
    "unknown": ft.colors.GREY,
    "general_defect": ft.colors.ORANGE,
    "Брак расстояний": CATEGORY_COLORS["bad"],
}

DEFAULT_DEFECT_COLOR = CATEGORY_COLORS["bad"]

# Оба линейных графика — абсолютные количества по дням с одинаковыми рядами.
# Правый строится по JSON, где returned отсутствует или false (первичная проверка).
# Левый — по JSON, где returned равен true (после возврата).
PRIMARY_CHART_TITLE = "Количество деталей по категориям · Первичная проверка"
RETURN_CHART_TITLE = "Количество деталей по категориям · После возврата"

# Полный справочник подписей.
# `get_russian_names` возвращает два набора: расширенный (ТИР/ПЛАНАР/КОНВЕЙЕР)
# и общий (КАТАМАРАН/БКВП — только "Брак"). Объединяет их.
COMMON_DEFECT_NAMES: dict[str, str] = {
    **get_russian_names("ПЛАНАР-5-1"),       # расширенный набор
    **get_russian_names("КАТАМАРАН-1"),      # {'general_defect': 'Брак'}
}

# Рабочие места, у которых в `main` была своя палитра (первые пять типов).
LINE_WORKPLACES = (
    "КОНВЕЙЕР-3-1", "КОНВЕЙЕР-3-2", "КОНВЕЙЕР-3-3", "КОНВЕЙЕР-3-4",
    "КОНВЕЙЕР-7-1", "КОНВЕЙЕР-7-2", "КОНВЕЙЕР-7-3", "КОНВЕЙЕР-7-4",
    "ПЛАНАР-3-1",
)


def _message_container(title: str, message: str, app_colors) -> ft.Container:
    """Контейнер для случая, когда данных нет."""
    return ft.Container(
        content=ft.Column(
            controls=[
                ft.Text(title, text_align=ft.TextAlign.CENTER,
                        color=app_colors["text"], weight=ft.FontWeight.BOLD, size=16),
                ft.Container(height=150),
                ft.Text(message, text_align=ft.TextAlign.CENTER,
                        color=app_colors["text"], size=14),
                ft.Container(height=150),
            ],
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            spacing=10,
        ),
        padding=10, border=ft.border.all(2, app_colors["text"]),
        border_radius=10, width=900,
    )


# Максимальное число подписей на оси
MAX_Y_LABELS = 40


def y_axis_step(max_abs: float) -> int:
    """Шаг подписей оси Y. Для обычных графиков совпадает с прежним."""
    if max_abs <= 10:
        step = 1
    elif max_abs <= 50:
        step = 5
    elif max_abs <= 200:
        step = 10
    else:
        step = 50
    span = max(int(max_abs), 1)
    if span // step + 1 <= MAX_Y_LABELS:
        return step
    # +1 в числителе: иначе floor(span/step) + 1 на единицу больше предела.
    return max(step, math.ceil((span + 1) / MAX_Y_LABELS))


def _day_labels(timestamps) -> list[str]:
    """
    Подписи оси X по дням: "Пн" + дата ("Пн\n01.08").

    При большом числе точек подпись ставится не на каждую, чтобы ось
    не зашумилась, но всегда — на последнюю.
    """
    count = len(timestamps)
    step = 1 if count <= 15 else 2 if count <= 30 else 3
    labels = []
    for x, ts in enumerate(timestamps):
        if x % step == 0 or x == count - 1:
            labels.append(f"{WEEKDAY_NAMES_RU[ts.weekday()]}\n{ts.strftime('%d.%m')}")
        else:
            labels.append("")
    return labels


def _absolute_chart_container(timestamps, good_counts, bad_counts, cleanup_counts,
                              app_colors, title: str) -> ft.Container:
    """
    Контейнер графика абсолютных количеств по дням.

    Линии на обоих графиках одни и те же: годные, брак выбранных типов, зачистка.
    Отличаются только заголовок и набор записей, из которых посчитаны ряды.
    """
    time_labels = _day_labels(timestamps)

    good_points = [ft.LineChartDataPoint(x, float(v)) for x, v in enumerate(good_counts)]
    bad_points = [ft.LineChartDataPoint(x, float(v)) for x, v in enumerate(bad_counts)]
    cleanup_points = [ft.LineChartDataPoint(x, float(v)) for x, v in enumerate(cleanup_counts)]

    scaled = good_counts + bad_counts + cleanup_counts
    max_abs = max(scaled + [1]) * 1.1
    step = y_axis_step(max_abs)

    y_labels_abs = [ft.ChartAxisLabel(value=i, label=ft.Text(str(i), size=12,
                weight=ft.FontWeight.BOLD, color=app_colors["text"]))
                    for i in range(0, int(max_abs) + step, step)]

    data_series = [
        ft.LineChartData(
            data_points=good_points, color=CATEGORY_COLORS['good'], stroke_width=3, point=True),
        ft.LineChartData(
            data_points=bad_points, color=CATEGORY_COLORS['bad'], stroke_width=3, point=True),
        ft.LineChartData(
            data_points=cleanup_points, color=CATEGORY_COLORS['cleanup'],
            stroke_width=3, point=True),
    ]

    chart = ft.LineChart(
        data_series=data_series,
        border=ft.border.only(
            left=ft.BorderSide(2, ft.Colors.with_opacity(0.5, ft.Colors.ON_SURFACE)),
            bottom=ft.BorderSide(2, ft.Colors.with_opacity(0.5, ft.Colors.ON_SURFACE)),
        ),
        horizontal_grid_lines=ft.ChartGridLines(
            interval=step, color=ft.Colors.with_opacity(0.2, ft.Colors.ON_SURFACE)),
        vertical_grid_lines=ft.ChartGridLines(
            interval=1, color=ft.Colors.with_opacity(0.2, ft.Colors.ON_SURFACE)),
        left_axis=ft.ChartAxis(labels=y_labels_abs, labels_size=40),
        bottom_axis=ft.ChartAxis(
            labels=[ft.ChartAxisLabel(
                value=x, label=ft.Text(label, size=10,
                weight=ft.FontWeight.BOLD, color=app_colors["text"]))
                    for x, label in enumerate(time_labels)],
            labels_size=60, labels_interval=1
        ),
        width=850, height=400, max_y=max_abs, min_y=0, expand=True,
    )

    legend = [
        ft.Text(f"● {CATEGORY_NAMES['good']}", color=CATEGORY_COLORS['good'], size=14),
        ft.Text(f"● {CATEGORY_NAMES['bad']}", color=CATEGORY_COLORS['bad'], size=14),
        ft.Text(f"● {CATEGORY_NAMES['cleanup']}", color=CATEGORY_COLORS['cleanup'], size=14),
    ]

    return ft.Container(
        content=ft.Column(
            controls=[
                ft.Text(title, text_align=ft.TextAlign.CENTER,
                        color=app_colors["text"], weight=ft.FontWeight.BOLD, size=16),
                ft.Row(controls=legend, alignment=ft.MainAxisAlignment.CENTER, spacing=20),
                chart
            ],
            horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=10
        ),
        padding=10, border=ft.border.all(2, app_colors["text"]), border_radius=10, width=900,
    )


def _chart_or_message(series, title: str, app_colors, empty_message: str) -> ft.Container:
    timestamps, good_counts, bad_counts, cleanup_counts = series
    if not timestamps:
        return _message_container(title, empty_message, app_colors)
    return _absolute_chart_container(
        timestamps, good_counts, bad_counts, cleanup_counts, app_colors, title)


def create_defect_rate_charts(workplaces, start_date, end_date, selected_defect_types,
                              diagnostics=None, operator=None):
    """
    Создаёт два контейнера с графиками по статистике дефектов.

    Оба графика — абсолютные количества по дням (годные, брак выбранных типов, зачистка),
    данные сгруппированы по дням. Правый — первичная проверка (`returned` нет или false).
    Левый — после возврата (`returned` true). Если на одной из сторон точек нет,
    вместо линий показывается сообщение об отсутствии данных.

    Параметры:
        workplaces            — список выбранных рабочих мест;
        start_date, end_date  — диапазон дат (date или None);
        selected_defect_types — множество/список выбранных типов дефектов.

    Возвращает:
        [left_container, right_container] — список из двух ft.Container,
        которые затем помещаются в UI.
    """
    app_colors = color_mode()
    diagnostics = diagnostics or Diagnostics()

    primary, after_return = chart_series_by_return(
        workplaces, start_date, end_date, selected_defect_types,
        diagnostics=diagnostics, operator=operator)

    if not primary[0] and not after_return[0] and diagnostics.has_issues:
        message = ("Не удалось прочитать данные за выбранный период.\n"
                   f"{diagnostics.summary()}\n"
                   "Подробности — в журнале приложения.")
        logger.warning("Графики не построены: %s", diagnostics.summary())
    else:
        message = "Данные за выбранный период отсутствуют."

    return [
        _chart_or_message(after_return, RETURN_CHART_TITLE, app_colors, message),
        _chart_or_message(primary, PRIMARY_CHART_TITLE, app_colors, message),
    ]


def update_pie_chart(center_column_right, reason_chart, good,
                     defect_counts, selected_defect_types, workplace,
                     app_colors, checked_schemes, defective_schemes, good_schemes,
                     cleanup_schemes, cleanup=0):
    """
    Обновляет круговую диаграмму и легенду под неё на основе выбранных типов дефектов.

    Параметры:
        center_column_right   — ft.Column-контейнер, содержимое которого нужно заменить;
        reason_chart          — ft.PieChart, который нужно обновить (секции);
        good                  — количество годных изделий;
        defect_counts         — словарь {тип дефекта: количество} (без фильтрации);
        selected_defect_types — множество/список выбранных типов дефектов;
        workplace             — название рабочего места (влияет на цвета и переводы);
        app_colors            — текущая палитра;
        checked_schemes, defective_schemes, good_schemes, cleanup_schemes
          - готовые виджеты-схемы, которые нужно вставить под диаграммой.
    """
    # Только выбранные типы дефектов
    filtered_defects = {k: v for k, v in defect_counts.items() if k in selected_defect_types}
    # Общее количество дефектов выбранных типов
    total_selected_defects = sum(filtered_defects.values())

    base = good + total_selected_defects + cleanup  # База для расчёта процентов:
    if base == 0:  # Защита от деления на ноль
        base = 1

    # Процент годных и процент каждого типа дефекта
    good_percent = (good / base) * 100
    defect_percents = {k: (v / base) * 100 for k, v in filtered_defects.items()}

    # Цвета: общая палитра (см. `DEFECT_COLORS`) плюс уточнения выбранного рабочего места.
    color_map = dict(DEFECT_COLORS)
    if workplace in LINE_WORKPLACES:
        color_map.update({
            'good': ft.colors.GREEN,
            'glass': "#f07832",       # оранжевый
            'flatness': "#c89b00",    # тёмно-жёлтый
            'sinks': "#0096ff",       # голубой
        })
        russian_names = {
            'good': 'Годные',
            'glass': 'Стекло',
            'flatness': 'Неплоскостность',
            'sinks': 'Раковины',
            'welding': 'Брак сварки'
        }
    elif workplace == "ПЛАНАР-5-1":
        # Расширенный набор для ПЛАНАР-5-1
        color_map.update({
            'good': ft.colors.GREEN,
            'omission': ft.colors.CYAN,
            'omission_short': ft.colors.CYAN,  # тот же цвет, что у omission
            'platform': ft.colors.DEEP_PURPLE,
            'platform_contacts_overlap': ft.colors.DEEP_PURPLE,
            'sinks': ft.colors.YELLOW_200,
            'contacts': ft.colors.DEEP_ORANGE,
            'glass': ft.colors.BLUE_200,
            'glass_on_contacts': ft.colors.BLUE_200,
            'mechanics': ft.colors.PURPLE,
            'flatness': ft.colors.INDIGO,
            'welding': ft.colors.AMBER,
            'black_spots_omission': ft.colors.BLACK,
            'uneven_heights': ft.colors.BROWN,
            'unknown': ft.colors.GREY
        })
        russian_names = {
            'good': 'Годные',
            'omission': 'Опущение',
            'omission_short': 'Опущение по боковой стороне',
            'platform': 'Залив монтажки',
            'sinks': 'Раковины',
            'contacts': 'Залив контактов',
            'glass': 'Стекло',
            'glass_on_contacts': 'Стекло на контактах',
            'mechanics': 'Механика ободка',
            'flatness': 'Неплоскостность',
            'welding': 'Брак сварки',
            'black_spots_omission': 'Пятна окисления',
            'platform_contacts_overlap': 'Нависание контактных площадок',
            'uneven_heights': 'Разновысотность',
            'unknown': 'Неизвестный'
        }
    else:
        # Общий случай: палитра `DEFECT_COLORS` уже включает
        # 'good' и 'general_defect'; ниже — общие подписи.
        russian_names = {'good': 'Годные', 'general_defect': 'Брак'}

    # Общий справочник русских названий: страховка от технических имён,
    # если набор рабочего места не описывает встретившийся тип
    # (типы приходят уже каноническими — см. `canonical_defect_name`).
    common_names = {**COMMON_DEFECT_NAMES, **get_russian_names(workplace)}

    # Секции круговой диаграммы и строки легенды
    sections = []
    legend_rows = []

    # Секция "Годные"
    if good > 0:
        sections.append(ft.PieChartSection(
            value=good_percent,
            color=color_map.get('good', ft.colors.GREEN),
            radius=96,
            title=f"{good_percent:.1f}%",
            # Белый текст поверх секции
            title_style=ft.TextStyle(size=14, weight=ft.FontWeight.BOLD, color=ft.colors.WHITE)
        ))
        # Строка легенды: цветной квадрат и текст с процентом и количеством
        legend_rows.append(
            ft.Row(
                controls=[
                    ft.Container(
                        bgcolor=color_map.get('good', ft.colors.GREEN),
                        width=20, height=20, border_radius=4),
                    ft.Text(
                        value=f"Годные: {good_percent:.2f}% ({good} шт.)",
                        size=14, color=app_colors["text"])
                ],
                alignment=ft.MainAxisAlignment.START,
                spacing=8
            )
        )

    # Секции по каждому дефекту
    for dtype, count in filtered_defects.items():
        pct = defect_percents[dtype]
        # Пропуск нулевых значений
        if pct <= 0:
            continue
        # Цвет секции — из палитры; для типа, которого там нет, используется цвет брака.
        color = color_map.get(dtype, DEFAULT_DEFECT_COLOR)
        sections.append(ft.PieChartSection(
            value=pct,
            color=color,
            radius=96,
            title=f"{pct:.1f}%",
            title_style=ft.TextStyle(size=14, weight=ft.FontWeight.BOLD, color=ft.colors.WHITE)
        ))
        # Обозначение дефекта
        legend_rows.append(
            ft.Row(
                controls=[
                    ft.Container(bgcolor=color, width=20, height=20, border_radius=4),
                    ft.Text(
                        value=(f"{russian_names.get(dtype, common_names.get(dtype, dtype))}: "
                               f"{pct:.2f}% ({count} деф.)"),
                        size=14, color=app_colors["text"])
                ],
                alignment=ft.MainAxisAlignment.START,
                spacing=8
            )
        )

    # Раскладка легенды по колонкам
    # Максимум 5 строк в одной колонке легенды
    max_rows_per_column = 5
    legend_columns = []
    for i in range(0, len(legend_rows), max_rows_per_column):
        column_items = legend_rows[i:i+max_rows_per_column]
        legend_columns.append(
            ft.Column(
                controls=column_items, spacing=12, width=300))

    # Горизонтальный ряд из колонок легенды;
    # wrap=True позволяет переносить колонки на новую строку
    legend_row = ft.Row(
        controls=legend_columns,
        wrap=True,
        vertical_alignment=ft.CrossAxisAlignment.START,
        expand=True
    )

    # Строка "Всего выбранных дефектов"
    total_info = None
    if total_selected_defects > 0:
        total_info = ft.Text(
            value=f"Всего изделий с дефектами выбранных типов: {total_selected_defects}",
            size=14, color=app_colors["text"], italic=True)

    # Контейнер с заголовком "Анализ категорий брака", легендой и итогом
    legend_container = ft.Container(
        content=ft.Column(
            controls=[
                ft.Text(
                    value="Анализ категорий брака", size=18,
                    weight=ft.FontWeight.BOLD, color=app_colors["text"]),
                legend_row,
                total_info if total_info else ft.Container(),
            ],
            horizontal_alignment=ft.CrossAxisAlignment.START
        ),
        width=650,
        padding=4
    )

    # Обновляет секции переданной круговой диаграммы
    reason_chart.sections = sections

    # Формирует новое содержимое для center_column_right вида:
    #   1) диаграмма + легенда
    #   2) под ними — готовые виджеты-схемы (checked/defective/good)
    new_center_column_right = ft.Column(
        controls=[
            ft.Row(
                controls=[
                    ft.Container(content=reason_chart, width=320, height=320),
                    ft.Container(width=8),  # небольшой горизонтальный отступ
                    legend_container,
                ],
                alignment=ft.MainAxisAlignment.CENTER
            ),
            ft.Row(
                controls=[
                    ft.Container(width=128),  # левый отступ
                    checked_schemes,
                    defective_schemes,
                    good_schemes,
                    cleanup_schemes,
                    ft.Container(width=128)   # правый отступ
                ],
                alignment=ft.MainAxisAlignment.CENTER
            )
        ]
    )
    # Обновляет содержимое виджета
    center_column_right.controls = new_center_column_right.controls
