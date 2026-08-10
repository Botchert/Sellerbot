"""
formatter.py — Форматирование постов для Telegram-канала.
"""

import re
import math


def sanitize_hashtag(text: str) -> str:
    """Превращает строку в валидный хэштег Telegram."""
    # Заменяем спецсимволы на подчёркивания
    tag = re.sub(r'[^a-zA-Zа-яА-ЯёЁ0-9_]', '_', text)
    # Убираем множественные подчёркивания
    tag = re.sub(r'_+', '_', tag).strip('_')
    return tag if tag else ""


def format_price(price: float) -> str:
    """Форматирует цену с разделителями тысяч: 26775 → '26 775'."""
    # Округляем до целых рублей
    rounded = math.ceil(price)
    return f"{rounded:,}".replace(",", " ")


def calculate_price_with_margin(base_price: float, margin_percent: float) -> float:
    """Рассчитать цену с наценкой."""
    return base_price * (1 + margin_percent / 100)


def get_margin_for_product(product: dict, margins: dict) -> float:
    """
    Получить маржу для конкретного товара.
    Приоритет: маржа компании → дефолтная маржа.
    
    margins: {"default": 5, "КомпанияА": 10, ...}
    """
    company = product.get("company", "")
    if company and company in margins:
        return margins[company]
    return margins.get("default", 5)


def format_product_post(product: dict, margins,
                        no_price_text: str = "Цена по запросу") -> str:
    """
    Форматирует пост товара для Telegram (HTML разметка).

    Args:
        product: dict с ключами article, name, manufacturer, quantity, base_price, company
        margins: float (единая маржа) или dict (маржа по компаниям)
        no_price_text: текст для позиций без цены

    Returns:
        Отформатированный HTML-текст поста
    """
    article = product["article"]
    name = product["name"]
    manufacturer = product.get("manufacturer", "")
    quantity = product.get("quantity", 0)
    base_price = product.get("base_price")

    # Определяем маржу
    if isinstance(margins, dict):
        margin_percent = get_margin_for_product(product, margins)
    else:
        margin_percent = float(margins)

    # Цена
    if base_price is not None and base_price > 0:
        final_price = calculate_price_with_margin(base_price, margin_percent)
        price_str = f"{format_price(final_price)} ₽"
    else:
        price_str = no_price_text

    # Наличие
    if quantity > 0:
        stock_str = f"✅ {quantity} шт."
    else:
        stock_str = "❌ Нет в наличии"

    # Хэштеги для навигации
    tags = []
    if manufacturer:
        tag_mfr = sanitize_hashtag(manufacturer)
        if tag_mfr:
            tags.append(f"#{tag_mfr}")
    tag_art = sanitize_hashtag(article)
    if tag_art:
        tags.append(f"#{tag_art}")

    tags_str = " ".join(tags)

    # Собираем пост
    lines = [
        f"🔧 <b>{name}</b>",
        "━━━━━━━━━━━━━━━━",
        f"📦 Артикул: <code>{article}</code>",
    ]

    if manufacturer:
        lines.append(f"🏭 Производитель: {manufacturer}")

    lines.extend([
        f"📊 Наличие в РФ 🇷🇺: {stock_str}",
        f"💰 Цена: <b>{price_str}</b>",
        "━━━━━━━━━━━━━━━━",
    ])

    if tags_str:
        lines.append(tags_str)

    return "\n".join(lines)


def format_stats(stats: dict, margins) -> str:
    """Форматирует статистику для ответа админу."""
    # Формируем строку маржи
    if isinstance(margins, dict):
        margin_lines = []
        default_m = margins.get("default", 5)
        margin_lines.append(f"  По умолчанию: <b>{default_m}%</b>")
        for company, m in sorted(margins.items()):
            if company != "default":
                margin_lines.append(f"  {company}: <b>{m}%</b>")
        margin_str = "\n".join(margin_lines)
    else:
        margin_str = f"  <b>{margins}%</b>"

    companies = stats.get("companies", [])
    companies_str = ", ".join(companies) if companies else "—"

    return (
        "📊 <b>Статистика канала</b>\n"
        "━━━━━━━━━━━━━━━━\n"
        f"📦 Всего позиций: <b>{stats['total']}</b>\n"
        f"📤 Опубликовано: <b>{stats['published']}</b>\n"
        f"🏭 Производителей: <b>{stats['manufacturers']}</b>\n"
        f"🏢 Компании: {companies_str}\n"
        f"💹 Наценки:\n{margin_str}\n"
        f"🕐 Последнее обновление: {stats['last_updated']}"
    )


def format_upload_report(added: int, updated: int, errors: int,
                         skipped: int = 0, company: str = "") -> str:
    """Форматирует отчёт о загрузке."""
    lines = [
        "✅ <b>Загрузка завершена</b>",
        "━━━━━━━━━━━━━━━━",
    ]
    if company:
        lines.append(f"🏢 Компания: <b>{company}</b>")
    lines.extend([
        f"🆕 Новых позиций: <b>{added}</b>",
        f"🔄 Обновлено: <b>{updated}</b>",
    ])
    if skipped:
        lines.append(f"⏭ Без изменений: <b>{skipped}</b>")
    if errors:
        lines.append(f"⚠️ Ошибок: <b>{errors}</b>")

    return "\n".join(lines)
