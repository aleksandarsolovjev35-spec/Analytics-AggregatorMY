"""
Работа с путями: единая точка построения и проверки.

Любой путь, собранный из внешних данных (`state.json`, значения UI, имена файлов),
обязан остаться внутри разрешённого каталога. Это не сужает круг читаемых файлов —
все легитимные имена по-прежнему доступны, — но исключает выход за пределы каталога.
"""

from __future__ import annotations

import os
from pathlib import Path

from project.core.errors import ValidationError

# Небезопасные символы в одном сегменте пути (имени файла/каталога).
_FORBIDDEN_IN_SEGMENT = ("\x00", "/", "\\")


def app_root() -> Path:
    """Корень проекта — каталог, содержащий пакет `project`."""
    return Path(__file__).resolve().parents[3]


def _default_location(name: str) -> Path:
    """
    Каталог по умолчанию: сначала рядом с текущим рабочим каталогом,
    если его там нет — рядом с приложением.
    """
    nearby = Path(name)
    if nearby.exists():
        return nearby
    return app_root() / name


def data_root() -> Path:
    """
    Каталог с протоколами инспекции.

    По умолчанию — `json_protocols` относительно текущего рабочего каталога.
    Может быть переопределён переменной окружения `ANALYTICS_DATA_DIR` —
    это нужно тестам и настройке развёртывания, а не изменению форматов.
    """
    override = os.environ.get("ANALYTICS_DATA_DIR")
    if override:
        return Path(override)
    return _default_location("json_protocols")


def validate_segment(value: object, *, field_name: str = "значение") -> str:
    """
    Проверяет, что значение пригодно для использования как один сегмент пути.

    Не требует соответствия справочникам, запрещает только то, что позволяет
    выйти за пределы каталога: разделители пути, нулевой байт, `..`, пустую строку.
    """
    text = "" if value is None else str(value)
    if not text.strip():
        raise ValidationError(f"{field_name}: пустое значение недопустимо в пути")
    if any(ch in text for ch in _FORBIDDEN_IN_SEGMENT):
        raise ValidationError(f"{field_name}: недопустимые символы в имени: {text!r}")
    if text in (".", ".."):
        raise ValidationError(f"{field_name}: недопустимое имя: {text!r}")
    return text


def resolve_inside(base: Path | str, *segments: object) -> Path:
    """
    Собирает путь внутри `base` и проверяет, что он не выходит наружу.

    Бросает ValidationError вместо "тихого" чтения произвольного файла.
    """
    base_path = Path(base)
    checked = [validate_segment(segment, field_name=f"сегмент пути #{index}")
               for index, segment in enumerate(segments)]
    candidate = base_path.joinpath(*checked)

    # Проверка "на выход" работает и для несуществующих путей, поэтому
    # resolve() вызывается в строгом режиме только при возможности.
    base_resolved = base_path.resolve() if base_path.exists() else base_path.absolute()
    candidate_resolved = candidate.resolve() if candidate.exists() else candidate.absolute()

    if base_resolved != candidate_resolved and base_resolved not in candidate_resolved.parents:
        raise ValidationError(
            f"Путь выходит за пределы рабочего каталога: {candidate_resolved}")
    return candidate


def iter_child_dirs(base: Path) -> list[Path]:
    """Подкаталоги `base` (без скрытых), отсортированные по имени."""
    if not base.is_dir():
        return []
    return sorted(
        (child for child in base.iterdir() if child.is_dir() and not child.name.startswith(".")),
        key=lambda path: path.name)


def iter_files(base: Path, *, suffix: str = ".json") -> list[Path]:
    """Файлы `base` с указанным расширением, отсортированные по имени."""
    if not base.is_dir():
        return []
    return sorted(
        (child for child in base.iterdir() if child.is_file() and child.suffix.lower() == suffix),
        key=lambda path: path.name)
