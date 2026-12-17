"""
Тесты фиксируют:

* каждому каноническому типу дефекта назначен свой цвет;
* цвета рабочих мест не переписаны;
* в легенде нет серых квадратов;
* тип вне палитры получает цвет брака;
* подписи в легенде — русские для любого рабочего места.
"""

from __future__ import annotations

import flet as ft
import pytest

from conftest import install_com_stubs
from project.constants import CATEGORY_COLORS, DEFECT_ALIASES, get_russian_names

install_com_stubs()

from project.application.addition.chart_builder import (  # noqa: E402
    COMMON_DEFECT_NAMES,
    DEFECT_COLORS,
    DEFAULT_DEFECT_COLOR,
    update_pie_chart,
)
from project.application.addition.colors import color_mode  # noqa: E402

GREY = ft.colors.GREY  # type: ignore[attr-defined]

# Цвета, назначенные для конкретных рабочих мест.
MAIN_WORKPLACE_COLORS = {
    "ПЛАНАР-5-1": {
        "glass": ft.colors.BLUE_200,            # type: ignore[attr-defined]
        "flatness": ft.colors.INDIGO,           # type: ignore[attr-defined]
        "sinks": ft.colors.YELLOW_200,          # type: ignore[attr-defined]
        "welding": ft.colors.AMBER,             # type: ignore[attr-defined]
        "contacts": ft.colors.DEEP_ORANGE,      # type: ignore[attr-defined]
        "unknown": GREY,
    },
    "КОНВЕЙЕР-3-1": {
        "glass": "#f07832",
        "flatness": "#c89b00",
        "sinks": "#0096ff",
        "welding": ft.colors.AMBER,             # type: ignore[attr-defined]
        "unknown": GREY,                        # основной палитрой не задан
    },
    "ТИР-017-1": {
        "glass": "#f07832",
        "flatness": "#c89b00",
        "sinks": "#0096ff",
    },
}


def _walk(control):
    yield control
    for child in getattr(control, "controls", None) or []:
        yield from _walk(child)
    content = getattr(control, "content", None)
    if content is not None:
        yield from _walk(content)


def _legend(workplace: str, defects: dict[str, int]) -> list[tuple[str, str]]:
    """Строки легенды круговой диаграммы: (подпись, цвет квадрата)."""
    column = ft.Column()
    update_pie_chart(column, ft.PieChart(), 5, defects, list(defects), workplace,
                     color_mode(), ft.Container(), ft.Text(), ft.Text(), ft.Text(),
                     cleanup=0)
    rows = [control for control in _walk(column)
            if isinstance(control, ft.Row) and len(control.controls) == 2
            and isinstance(control.controls[0], ft.Container)
            and isinstance(control.controls[1], ft.Text)
            and control.controls[1].value and "%" in control.controls[1].value]
    result = []
    for row in rows:
        color = row.controls[0].bgcolor
        result.append((row.controls[1].value, getattr(color, "value", color)))
    return result


def _colors_by_defect(workplace: str, defects: dict[str, int]) -> dict[str, str]:
    """
    Цвета легенды по типам дефектов.

    В легенде подписи русские, поэтому они переводятся обратно по тому же справочнику,
    что использует диаграмма; строка "Годные" пропускается — это не дефект.
    """
    names = {**COMMON_DEFECT_NAMES, **get_russian_names(workplace)}
    names.setdefault("good", "Годные")
    reverse: dict[str, str] = {}
    for key, label in names.items():
        reverse.setdefault(label, key)          # первое (каноническое) имя важнее

    result: dict[str, str] = {}
    for label, color in _legend(workplace, defects):
        text = label.rsplit(":", 1)[0]
        if text == "Годные":
            continue
        result[reverse.get(text, text)] = color
    return result


# Палитра

def test_every_canonical_type_has_a_color_from_main():
    """Каждый тип, в который объединяют алиасы, получает свой цвет."""
    for canonical in set(DEFECT_ALIASES.values()) | {"good", "general_defect"}:
        assert canonical in DEFECT_COLORS, f"нет цвета для {canonical}"


def test_grey_is_only_where_main_set_it():
    """Серый назначен только типу брака «Неизвестный»."""
    grey_types = {name for name, color in DEFECT_COLORS.items() if color == GREY}
    assert grey_types == {"unknown"}


def test_workplace_palettes_are_taken_from_main_unchanged():
    """Цвета рабочих мест"""
    for workplace, expected in MAIN_WORKPLACE_COLORS.items():
        actual = _colors_by_defect(workplace, {name: 1 for name in expected})
        for defect, color in expected.items():
            assert actual[defect] == color, (
                f"{workplace}: {defect} — {actual[defect]!r}, ожидался {color!r} (значение из main)")


def test_aliased_variants_get_the_color_of_their_category():
    """Вариант написания показывается цветом своей категории (не серым)."""
    from project.alghorithms.data_parsing import canonical_defect_name

    for variant, canonical in DEFECT_ALIASES.items():
        if variant == canonical:
            continue
        assert DEFECT_COLORS[canonical_defect_name(variant)] == DEFECT_COLORS[canonical]


def test_unknown_type_gets_bad_color_not_grey():
    """Тип, которого нет в палитре, получает цвет брака, а не серый."""
    colors = _colors_by_defect("ТИР-017-1", {"совершенно_новый_тип": 1})

    assert colors["совершенно_новый_тип"] == CATEGORY_COLORS["bad"]
    assert DEFAULT_DEFECT_COLOR == CATEGORY_COLORS["bad"]


def test_tir_category_is_not_grey():
    """"Брак расстояний" (категория ТИР) больше не выводится серым."""
    colors = _colors_by_defect("ТИР-017-1", {"Брак расстояний": 2})

    assert colors["Брак расстояний"] == CATEGORY_COLORS["bad"]


# Легенда целиком

CANONICAL_DEFECTS = {
    "contacts": 1,
    "omission": 1,
    "omission_short": 1,
    "platform": 1,
    "glass": 1,
    "flatness": 1,
    "sinks": 1,
    "glass_on_contacts": 1,
    "mechanics": 1,
    "uneven_heights": 1,
    "black_spots_omission": 1,
    "platform_contacts_overlap": 1,
    "Брак расстояний": 1,
}


@pytest.mark.parametrize(
    "workplace", ["ПЛАНАР-5-1", "ПЛАНАР-3-1", "КОНВЕЙЕР-3-1", "КОНВЕЙЕР-7-1", "ТИР-017-1"])
def test_legend_has_no_grey_for_known_defects(workplace):
    """Для известных типов дефектов серых квадратов в легенде не остаётся."""
    colors = _colors_by_defect(workplace, CANONICAL_DEFECTS)

    assert set(colors) == set(CANONICAL_DEFECTS)
    grey = {name for name, color in colors.items() if color == GREY}
    assert grey == set(), f"{workplace}: серые квадраты у {sorted(grey)}"


@pytest.mark.parametrize("workplace", ["ПЛАНАР-5-1", "КОНВЕЙЕР-3-1", "ТИР-017-1"])
def test_legend_labels_are_russian(workplace):
    """В легенде нет английских ключей, если для типа есть русская подпись."""
    labels = [label.rsplit(":", 1)[0] for label, _color in _legend(workplace, CANONICAL_DEFECTS)
              if not label.startswith("Годные")]

    assert not [label for label in labels if label in DEFECT_ALIASES]


def test_labels_fall_back_to_the_full_dictionary():
    """
    Даже для рабочего места с коротким справочником (КАТАМАРАН/БКВП) подписи
    берутся из полного набора — английских имён в легенде не появляется.
    """
    assert COMMON_DEFECT_NAMES["contacts"] == "Залив контактов"

    labels = [label.rsplit(":", 1)[0]
              for label, _color in _legend("КАТАМАРАН-1", {"contacts": 1, "glass": 1})
              if not label.startswith("Годные")]

    assert sorted(labels) == ["Залив контактов", "Стекло"]
