"""
excel_parser.py — Парсинг Excel-файлов с товарными позициями.
Формат: A=Номер, B=Наименование, C=Производитель, D=Количество, E=Стоимость
"""

import openpyxl
from typing import Optional


def parse_excel(file_path: str) -> list[dict]:
    """
    Парсит Excel-файл и возвращает список товаров.

    Каждый товар — словарь:
        article:      str   — артикул / номер
        name:         str   — наименование
        manufacturer: str   — производитель
        quantity:     int   — количество на складе
        base_price:   float | None — цена (None если не указана)
    """
    wb = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
    ws = wb.active
    products = []

    for row_idx, row in enumerate(ws.iter_rows(min_row=1, values_only=True), start=1):
        # Пропускаем заголовок
        if row_idx == 1:
            # Проверяем, что первая строка — заголовок
            first_val = str(row[0]).strip().upper() if row[0] else ""
            if first_val in ("НОМЕР", "АРТИКУЛ", "NUMBER", "ARTICLE", "№"):
                continue
            # Если первая строка не заголовок — обрабатываем как данные

        # Извлекаем значения
        article = str(row[0]).strip() if row[0] is not None else None
        name = str(row[1]).strip() if len(row) > 1 and row[1] is not None else None
        manufacturer = str(row[2]).strip() if len(row) > 2 and row[2] is not None else ""
        quantity_raw = row[3] if len(row) > 3 else 0
        price_raw = row[4] if len(row) > 4 else None

        # Пропускаем строки без артикула или наименования
        if not article or not name:
            continue

        # Парсинг количества
        try:
            quantity = int(quantity_raw) if quantity_raw is not None else 0
        except (ValueError, TypeError):
            quantity = 0

        # Парсинг цены
        base_price: Optional[float] = None
        if price_raw is not None:
            try:
                base_price = float(price_raw)
            except (ValueError, TypeError):
                base_price = None

        products.append({
            "article": article,
            "name": name,
            "manufacturer": manufacturer,
            "quantity": quantity,
            "base_price": base_price,
        })

    wb.close()
    return products


def parse_media_excel(file_path: str) -> dict[str, list[str]]:
    """
    Парсит Excel-файл с медиафайлами.
    Ожидаемый формат: A=Артикул, B=Ссылка/путь к файлу

    Возвращает dict: article → [url1, url2, ...]
    """
    wb = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
    ws = wb.active
    media_map: dict[str, list[str]] = {}

    for row_idx, row in enumerate(ws.iter_rows(min_row=1, values_only=True), start=1):
        # Пропускаем заголовок
        if row_idx == 1:
            first_val = str(row[0]).strip().upper() if row[0] else ""
            if first_val in ("НОМЕР", "АРТИКУЛ", "ARTICLE", "NUMBER", "№"):
                continue

        article = str(row[0]).strip() if row[0] is not None else None
        if not article:
            continue

        # Собираем все непустые ячейки начиная с B
        urls = []
        for cell in row[1:]:
            if cell is not None:
                url = str(cell).strip()
                if url:
                    urls.append(url)

        if urls:
            if article not in media_map:
                media_map[article] = []
            media_map[article].extend(urls)

    wb.close()
    return media_map
