import flet as ft

from project.application.layers.statistics import create_statistics_layer
from project.application.addition.colors import color_mode


def building_the_application(application_page: ft.Page):
    """
    Настраивает основное окно приложения, добавляет необходимые вкладки.
    Параметры: основное окно приложения application_page - flet.Page.
    """
    # Настройка окна приложения
    application_page.window_width = 1920
    application_page.window_height = 1080
    application_page.window_maximized = True

    application_page.title = "Управление системой"
    application_page.vertical_alignment = ft.MainAxisAlignment.CENTER
    application_page.horizontal_alignment = ft.CrossAxisAlignment.CENTER

    # Русская локаль: штатные диалоги (выбор файла и т. п.) и любые
    # встроенные виджеты показывают месяцы/дни недели по-русски.
    # Календари дат при этом — свои (russian_calendar.py): у ft.DatePicker
    # нет параметра подписей дней недели, а нужна точная нотация «Пн … Вс».
    application_page.locale_configuration = ft.LocaleConfiguration(
        supported_locales=[ft.Locale("ru", "RU")],
        current_locale=ft.Locale("ru", "RU"),
    )

    # Настройка цветовой гаммы приложения
    app_colors = color_mode()
    application_page.bgcolor = app_colors["background"]
    application_page.theme = ft.Theme(
        slider_theme=ft.SliderTheme(disabled_thumb_color=app_colors["active"]),
    )

    # Пока False, слой не вызывает page.update(): в flet 0.25 update и add
    # берут один lock, и окно не появляется, пока идёт первичное чтение.
    application_page._statistics_layer_mounted = False
    application_content = create_statistics_layer(application_page)
    application_page.add(application_content)
    application_page._statistics_layer_mounted = True
    # Пока шёл page.add, фоновая загрузка уже могла посчитать цифры,
    # но не имела права вызвать page.update(). Показываем их сейчас.
    application_page.update()
