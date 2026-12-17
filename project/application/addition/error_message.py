"""
Модальное окно сообщения об ошибке.

`show_error` подключён в UI-слое.

Показ выполняется через `page.open` / `page.close` (flet 0.25): `page.dialog`
устарел, а ручное `overlay.append` + `open=True` вместе с закрытием другого
диалога оставляло модальный барьер и "замораживало" окно.
Диалог ставится в очередь на следующий цикл событий, чтобы не открываться
в том же обработчике, который только что закрыл календарь.
"""

import logging
import flet as ft

from project.application.addition.colors import color_mode

logger = logging.getLogger(__name__)


def show_error(title, message, page):
    """
    Выводит на экран модальное диалоговое окно с сообщением об ошибке.

    :param title: Заголовок сообщения
    :param message: Тело сообщения
    :param page: Страница приложения, на которой будет нарисовано окно
    :return: None
    """
    if page is None:
        logger.error("%s: %s", title, message)
        return

    # Не открывает диалог внутри обработчика, который только что закрыл другой
    # (календарь): в flet 0.25 это оставляет модальный барьер и окно "виснет".
    run_task = getattr(page, "run_task", None)
    if callable(run_task):
        async def _open_later():
            _open_error_dialog(title, message, page)

        try:
            run_task(_open_later)
            return
        except Exception as exc:                    # noqa: BLE001
            logger.debug("Отложенный показ диалога недоступен: %s", exc)

    _open_error_dialog(title, message, page)


def _open_error_dialog(title, message, page) -> None:
    """Строит диалог и открывает его через `page.open`."""

    def close_dialog(e):
        """Закрывает диалог тем же способом, которым он был открыт."""
        dialog_page = getattr(e, "page", None) or getattr(e.control, "page", None) or page
        try:
            dialog_page.close(error_dialog)
        except Exception as exc:                    # noqa: BLE001
            logger.debug("page.close недоступен, закрываем флагом open: %s", exc)
            error_dialog.open = False
            try:
                dialog_page.update()
            except Exception as update_exc:         # noqa: BLE001
                logger.debug("Страница не обновлена после закрытия диалога: %s", update_exc)

    application_colors = color_mode()

    error_dialog = ft.AlertDialog(
        title=ft.Text(
            title,
            size=24,
            font_family="Montserrat",
            weight=ft.FontWeight.W_600,
            color=application_colors["red"],
            text_align=ft.TextAlign.CENTER
        ),
        content=ft.Text(
            message,
            size=20,
            font_family="Montserrat",
            weight=ft.FontWeight.W_400,
            color=application_colors["text"],
            text_align=ft.TextAlign.CENTER
        ),
        actions=[
            ft.Container(
                content=ft.TextButton(
                    content=ft.Text(
                        "Продолжить",
                        size=24,
                        font_family="Montserrat",
                        weight=ft.FontWeight.W_600,
                        color=application_colors["background"]
                    ),
                    width=172,
                    height=48,
                    on_click=close_dialog,
                    style=ft.ButtonStyle(
                        bgcolor=application_colors["active"],
                        color=application_colors["text"],
                        overlay_color=application_colors["hover"],
                        shape=ft.RoundedRectangleBorder(radius=8)
                    )
                ),
                alignment=ft.alignment.center
            )
        ],
        modal=True,
        bgcolor=application_colors["background"]
    )

    try:
        if callable(getattr(page, "open", None)):
            page.open(error_dialog)
            return
        page.overlay.append(error_dialog)
        error_dialog.open = True
        page.update()
    except Exception as exc:                        # noqa: BLE001
        # Отсутствие возможности показать диалог не должно превращать
        # сообщение об ошибке в новую ошибку.
        logger.error("Не удалось показать диалог «%s»: %s (%s)", title, message, exc)
