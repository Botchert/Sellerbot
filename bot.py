"""
bot.py — Основной файл Telegram-бота для выгрузки прайс-листа в канал.

Команды:
    /start              — Приветствие и инструкция
    /margin             — Показать все наценки
    /margin <число>     — Изменить наценку по умолчанию
    /margin <число> <компания> — Изменить наценку для компании
    /stats              — Статистика канала
    /recalc             — Пересчитать все цены и обновить посты
    /find <артикул>     — Найти товар по артикулу
    /companies          — Список компаний
    Отправка .xlsx      — Парсинг и публикация/обновление постов
                          (подпись = название компании)
    Фото с подписью     — Привязка медиа к артикулу
"""

import json
import os
import sys
import time
import logging
import tempfile

import telebot
from telebot import types

import database as db
import excel_parser
import formatter

# ─── Логирование ───────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(
            os.path.join(os.path.dirname(os.path.abspath(__file__)), "bot.log"),
            encoding="utf-8"
        ),
    ]
)
logger = logging.getLogger(__name__)


# ─── Конфигурация ──────────────────────────────────────────────
CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")


def load_config() -> dict:
    """Загрузить конфигурацию из config.json."""
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    # Миграция: если margin_percent — число, конвертируем в dict
    if isinstance(cfg.get("margin_percent"), (int, float)):
        cfg["margins"] = {"default": cfg.pop("margin_percent")}
        save_config(cfg)
    elif "margins" not in cfg:
        cfg["margins"] = {"default": cfg.pop("margin_percent", 5)}
        save_config(cfg)
    return cfg


def save_config(config: dict):
    """Сохранить конфигурацию в config.json."""
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(config, f, ensure_ascii=False, indent=4)


config = load_config()

# Проверка наличия токена
if config.get("bot_token", "YOUR_BOT_TOKEN_HERE") == "YOUR_BOT_TOKEN_HERE":
    logger.error("❌ Укажите токен бота в config.json (поле bot_token)")
    sys.exit(1)

if config.get("channel_id", "YOUR_CHANNEL_ID_HERE") == "YOUR_CHANNEL_ID_HERE":
    logger.error("❌ Укажите ID канала в config.json (поле channel_id)")
    sys.exit(1)

bot = telebot.TeleBot(config["bot_token"], parse_mode="HTML")

CHANNEL_ID = config["channel_id"]
DELAY = config.get("delay_between_messages", 0.1)


def get_margins() -> dict:
    """Получить маржи из конфига."""
    return config.get("margins", {"default": 5})


def is_admin(user_id: int) -> bool:
    """Проверить, является ли пользователь администратором."""
    admin_ids = config.get("admin_ids", [])
    if not admin_ids:
        return True
    return user_id in admin_ids


# ─── /chatid — узнать ID канала ────────────────────────────────
@bot.message_handler(commands=["chatid"])
def cmd_chatid(message: types.Message):
    bot.reply_to(
        message,
        "📌 Перешлите мне любое сообщение из вашего канала, "
        "и я покажу его ID."
    )


@bot.message_handler(func=lambda m: m.forward_from_chat is not None)
def handle_forwarded(message: types.Message):
    """Когда пересылают сообщение из канала — показать его ID."""
    chat = message.forward_from_chat
    bot.reply_to(
        message,
        f"📺 <b>Информация о чате:</b>\n"
        f"Название: <b>{chat.title}</b>\n"
        f"ID: <code>{chat.id}</code>\n"
        f"Тип: {chat.type}\n\n"
        f"Чтобы использовать этот канал, обновите config.json:\n"
        f'<code>"channel_id": "{chat.id}"</code>'
    )


# ─── /start ────────────────────────────────────────────────────
@bot.message_handler(commands=["start", "help"])
def cmd_start(message: types.Message):
    if not is_admin(message.from_user.id):
        return

    margins = get_margins()
    default_m = margins.get("default", 5)

    text = (
        "🤖 <b>Бот управления прайс-листом</b>\n"
        "━━━━━━━━━━━━━━━━\n\n"
        "📋 <b>Команды:</b>\n"
        "/margin — Показать все наценки\n"
        "/margin <i>число</i> — Наценка по умолчанию\n"
        "/margin <i>число компания</i> — Наценка для компании\n"
        "/stats — Статистика канала\n"
        "/recalc — Пересчитать все цены\n"
        "/find <i>артикул</i> — Найти товар\n"
        "/companies — Список компаний\n\n"
        "📤 <b>Загрузка прайса:</b>\n"
        "Отправьте <code>.xlsx</code> — компания определяется:\n"
        "• По <b>подписи</b> к файлу (caption)\n"
        "• Или по <b>имени файла</b> (напр. <code>АвтоПитер.xlsx</code>)\n\n"
        "📸 <b>Медиафайлы:</b>\n"
        "Фото/видео с подписью = артикул товара.\n\n"
        f"💹 Наценка по умолчанию: <b>{default_m}%</b>\n"
        f"📺 Канал: <code>{CHANNEL_ID}</code>"
    )
    bot.reply_to(message, text)


# ─── /margin ───────────────────────────────────────────────────
@bot.message_handler(commands=["margin"])
def cmd_margin(message: types.Message):
    if not is_admin(message.from_user.id):
        return

    parts = message.text.strip().split()
    margins = get_margins()

    if len(parts) == 1:
        # Показать все маржи
        lines = ["💹 <b>Текущие наценки:</b>\n"]
        default_m = margins.get("default", 5)
        lines.append(f"  По умолчанию: <b>{default_m}%</b>")
        for company, m in sorted(margins.items()):
            if company != "default":
                lines.append(f"  🏢 {company}: <b>{m}%</b>")
        lines.append(f"\nИзменить: <code>/margin 10</code>")
        lines.append(f"Для компании: <code>/margin 10 КомпанияА</code>")
        bot.reply_to(message, "\n".join(lines))
        return

    try:
        new_margin = float(parts[1])
        if new_margin < 0 or new_margin > 1000:
            raise ValueError("Наценка вне диапазона")
    except ValueError:
        bot.reply_to(message, "⚠️ Укажите число от 0 до 1000.\n"
                              "Пример: <code>/margin 7.5</code>\n"
                              "Для компании: <code>/margin 10 МояКомпания</code>")
        return

    if len(parts) >= 3:
        # Маржа для конкретной компании
        company = " ".join(parts[2:])
        old_margin = margins.get(company, margins.get("default", 5))
        margins[company] = new_margin
        config["margins"] = margins
        save_config(config)
        bot.reply_to(
            message,
            f"✅ Наценка для <b>{company}</b>: "
            f"<b>{old_margin}%</b> → <b>{new_margin}%</b>\n\n"
            f"Для обновления цен: /recalc"
        )
    else:
        # Дефолтная маржа
        old_margin = margins.get("default", 5)
        margins["default"] = new_margin
        config["margins"] = margins
        save_config(config)
        bot.reply_to(
            message,
            f"✅ Наценка по умолчанию: <b>{old_margin}%</b> → <b>{new_margin}%</b>\n\n"
            f"Для обновления цен: /recalc"
        )


# ─── /companies ────────────────────────────────────────────────
@bot.message_handler(commands=["companies"])
def cmd_companies(message: types.Message):
    if not is_admin(message.from_user.id):
        return

    companies = db.get_companies()
    margins = get_margins()

    if not companies:
        bot.reply_to(message, "📭 Компаний пока нет. Загрузите прайс с подписью — названием компании.")
        return

    lines = ["🏢 <b>Компании в базе:</b>\n"]
    for c in companies:
        m = margins.get(c, margins.get("default", 5))
        count_all = len(db.get_all_products(company=c))
        lines.append(f"  • <b>{c}</b> — {count_all} позиций, наценка {m}%")

    # Компании без метки
    no_company = db.get_all_products(company="")
    if no_company:
        m = margins.get("default", 5)
        lines.append(f"  • <i>(без компании)</i> — {len(no_company)} позиций, наценка {m}%")

    bot.reply_to(message, "\n".join(lines))


# ─── /stats ────────────────────────────────────────────────────
@bot.message_handler(commands=["stats"])
def cmd_stats(message: types.Message):
    if not is_admin(message.from_user.id):
        return

    stats = db.get_stats()
    text = formatter.format_stats(stats, get_margins())
    bot.reply_to(message, text)


# ─── /find ─────────────────────────────────────────────────────
@bot.message_handler(commands=["find"])
def cmd_find(message: types.Message):
    if not is_admin(message.from_user.id):
        return

    parts = message.text.strip().split(maxsplit=1)
    if len(parts) < 2:
        bot.reply_to(message, "⚠️ Укажите артикул: <code>/find 12851</code>")
        return

    query = parts[1].strip()
    products = db.get_products_by_article(query)

    if not products:
        bot.reply_to(message, f"❌ Товар с артикулом <code>{query}</code> не найден.")
        return

    margins = get_margins()
    for product in products:
        text = formatter.format_product_post(
            product, margins,
            config.get("no_price_text", "Цена по запросу")
        )
        company = product.get("company", "")
        if company:
            text += f"\n\n🏢 Компания: <b>{company}</b>"
        msg_id = product.get("channel_message_id")
        if msg_id:
            text += f"\n🔗 message_id: {msg_id}"
        bot.reply_to(message, text)


# ─── /recalc ───────────────────────────────────────────────────
@bot.message_handler(commands=["recalc"])
def cmd_recalc(message: types.Message):
    if not is_admin(message.from_user.id):
        return

    products = db.get_all_products()
    published = [p for p in products if p.get("channel_message_id")]

    if not published:
        bot.reply_to(message, "📭 Нет опубликованных позиций для пересчёта.")
        return

    margins = get_margins()
    status_msg = bot.reply_to(
        message,
        f"🔄 Пересчёт <b>{len(published)}</b> позиций..."
    )

    updated = 0
    skipped = 0
    errors = 0

    for i, product in enumerate(published):
        try:
            new_text = formatter.format_product_post(
                product, margins,
                config.get("no_price_text", "Цена по запросу")
            )

            article = product["article"]
            company = product.get("company", "")
            media_list = db.get_media(article, company)

            if media_list:
                bot.edit_message_caption(
                    caption=new_text,
                    chat_id=CHANNEL_ID,
                    message_id=product["channel_message_id"],
                    parse_mode="HTML"
                )
            else:
                bot.edit_message_text(
                    text=new_text,
                    chat_id=CHANNEL_ID,
                    message_id=product["channel_message_id"],
                    parse_mode="HTML"
                )

            updated += 1
        except telebot.apihelper.ApiTelegramException as api_err:
            if "message is not modified" in str(api_err):
                skipped += 1
            else:
                logger.warning(f"Ошибка обновления {product['article']}: {api_err}")
                errors += 1
        except Exception as e:
            logger.warning(f"Ошибка обновления {product['article']}: {e}")
            errors += 1

        if (i + 1) % 50 == 0:
            try:
                bot.edit_message_text(
                    text=f"🔄 Обновлено {i+1}/{len(published)}...",
                    chat_id=status_msg.chat.id,
                    message_id=status_msg.message_id
                )
            except Exception:
                pass

        time.sleep(DELAY)

    report_lines = [
        "✅ Пересчёт завершён!",
        f"🔄 Обновлено: <b>{updated}</b>",
    ]
    if skipped:
        report_lines.append(f"⏭ Без изменений: <b>{skipped}</b>")
    if errors:
        report_lines.append(f"⚠️ Ошибок: <b>{errors}</b>")

    bot.edit_message_text(
        text="\n".join(report_lines),
        chat_id=status_msg.chat.id,
        message_id=status_msg.message_id
    )


# ─── Обработка Excel-файла ─────────────────────────────────────
@bot.message_handler(content_types=["document"])
def handle_document(message: types.Message):
    if not is_admin(message.from_user.id):
        return

    doc = message.document
    if not doc.file_name.lower().endswith(".xlsx"):
        bot.reply_to(message, "⚠️ Поддерживаются только файлы <code>.xlsx</code>")
        return

    # Проверяем, это медиа-файл или прайс-лист
    is_media_file = "media" in doc.file_name.lower()

    # Определяем компанию:
    # 1) Из подписи (caption) к файлу
    # 2) Из имени файла (без .xlsx)
    company = ""
    if not is_media_file:
        if message.caption:
            company = message.caption.strip()
        else:
            # Имя файла без расширения = компания
            fname = doc.file_name
            if fname.lower().endswith(".xlsx"):
                fname = fname[:-5]
            # Не используем дефолтные имена как компанию
            skip_names = ["пример", "прайс", "price", "data", "file",
                          "document", "книга", "лист", "sheet"]
            if fname.lower().strip() not in skip_names:
                company = fname.strip()

    status_msg = bot.reply_to(message, "⏳ Скачиваю и обрабатываю файл...")

    try:
        file_info = bot.get_file(doc.file_id)
        downloaded = bot.download_file(file_info.file_path)

        with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tmp:
            tmp.write(downloaded)
            tmp_path = tmp.name

        if is_media_file:
            _handle_media_excel(message, tmp_path, status_msg)
        else:
            _handle_price_excel(message, tmp_path, status_msg, company)

    except Exception as e:
        logger.error(f"Ошибка обработки файла: {e}", exc_info=True)
        bot.edit_message_text(
            text=f"❌ Ошибка обработки файла:\n<code>{e}</code>",
            chat_id=status_msg.chat.id,
            message_id=status_msg.message_id
        )
    finally:
        try:
            os.unlink(tmp_path)
        except Exception:
            pass


def _handle_price_excel(message: types.Message, file_path: str,
                        status_msg: types.Message, company: str = ""):
    """Обработка прайс-листа: парсинг → публикация/обновление постов."""
    products = excel_parser.parse_excel(file_path)

    if not products:
        bot.edit_message_text(
            text="⚠️ Файл пуст или не содержит корректных данных.",
            chat_id=status_msg.chat.id,
            message_id=status_msg.message_id
        )
        return

    company_info = f" (🏢 {company})" if company else ""
    bot.edit_message_text(
        text=f"📋 Найдено <b>{len(products)}</b> позиций{company_info}. Начинаю выгрузку...",
        chat_id=status_msg.chat.id,
        message_id=status_msg.message_id
    )

    margins = get_margins()
    # Получаем существующие посты для этой компании
    existing = db.get_products_with_messages(company=company if company else None)

    added = 0
    updated = 0
    skipped = 0
    errors = 0

    for i, product in enumerate(products):
        article = product["article"]
        product["company"] = company  # добавляем компанию в данные
        key = (article, company)

        try:
            post_text = formatter.format_product_post(
                product, margins,
                config.get("no_price_text", "Цена по запросу")
            )

            if key in existing and existing[key] is not None:
                # Пост уже есть — проверяем, нужно ли обновлять
                old_product = db.get_product(article, company)
                needs_update = (
                    old_product is None
                    or old_product["quantity"] != product["quantity"]
                    or old_product["base_price"] != product["base_price"]
                    or old_product["name"] != product["name"]
                    or old_product["manufacturer"] != product["manufacturer"]
                )

                if needs_update:
                    msg_id = existing[key]
                    try:
                        media_list = db.get_media(article, company)
                        if media_list:
                            bot.edit_message_caption(
                                caption=post_text,
                                chat_id=CHANNEL_ID,
                                message_id=msg_id,
                                parse_mode="HTML"
                            )
                        else:
                            bot.edit_message_text(
                                text=post_text,
                                chat_id=CHANNEL_ID,
                                message_id=msg_id,
                                parse_mode="HTML"
                            )
                        updated += 1
                    except telebot.apihelper.ApiTelegramException as api_err:
                        if "message is not modified" in str(api_err):
                            skipped += 1
                        elif "message to edit not found" in str(api_err):
                            sent = bot.send_message(
                                CHANNEL_ID, post_text, parse_mode="HTML"
                            )
                            db.set_message_id(article, sent.message_id, company)
                            added += 1
                        else:
                            raise
                else:
                    skipped += 1

                db.upsert_product(
                    article, product["name"], product["manufacturer"],
                    product["quantity"], product["base_price"],
                    company=company
                )
            else:
                # Новая позиция — отправляем пост
                media_list = db.get_media(article, company)

                if media_list:
                    sent = bot.send_photo(
                        CHANNEL_ID,
                        photo=media_list[0]["file_id"],
                        caption=post_text,
                        parse_mode="HTML"
                    )
                else:
                    sent = bot.send_message(
                        CHANNEL_ID, post_text, parse_mode="HTML"
                    )

                db.upsert_product(
                    article, product["name"], product["manufacturer"],
                    product["quantity"], product["base_price"],
                    company=company,
                    message_id=sent.message_id
                )
                added += 1

        except Exception as e:
            logger.warning(f"Ошибка для {article}: {e}")
            errors += 1
            db.upsert_product(
                article, product["name"], product["manufacturer"],
                product["quantity"], product["base_price"],
                company=company
            )

        if (i + 1) % 50 == 0:
            try:
                bot.edit_message_text(
                    text=f"⏳ Обработано {i+1}/{len(products)}...\n"
                         f"🆕 {added} | 🔄 {updated} | ⏭ {skipped} | ⚠️ {errors}",
                    chat_id=status_msg.chat.id,
                    message_id=status_msg.message_id
                )
            except Exception:
                pass

        time.sleep(DELAY)

    report = formatter.format_upload_report(added, updated, errors, skipped, company)
    bot.edit_message_text(
        text=report,
        chat_id=status_msg.chat.id,
        message_id=status_msg.message_id
    )


def _handle_media_excel(message: types.Message, file_path: str,
                        status_msg: types.Message):
    """Обработка Excel с медиафайлами."""
    media_map = excel_parser.parse_media_excel(file_path)

    if not media_map:
        bot.edit_message_text(
            text="⚠️ Файл не содержит данных о медиафайлах.",
            chat_id=status_msg.chat.id,
            message_id=status_msg.message_id
        )
        return

    linked = 0
    not_found = 0

    for article, urls in media_map.items():
        product = db.get_product(article)
        if not product:
            not_found += 1
            continue

        company = product.get("company", "")
        db.clear_media(article, company)
        for url in urls:
            db.add_media(article, url, "photo", company)
        linked += 1

    bot.edit_message_text(
        text=f"📸 <b>Медиафайлы обработаны</b>\n"
             f"✅ Привязано к товарам: <b>{linked}</b>\n"
             f"❌ Артикулов не найдено: <b>{not_found}</b>",
        chat_id=status_msg.chat.id,
        message_id=status_msg.message_id
    )


# ─── Обработка фото/видео с подписью ──────────────────────────
@bot.message_handler(content_types=["photo"])
def handle_photo(message: types.Message):
    if not is_admin(message.from_user.id):
        return

    caption = message.caption
    if not caption:
        bot.reply_to(
            message,
            "⚠️ Отправьте фото с подписью — артикулом товара.\n"
            "Пример: подпись <code>12851</code>"
        )
        return

    article = caption.strip()
    product = db.get_product(article)

    if not product:
        bot.reply_to(
            message,
            f"❌ Товар <code>{article}</code> не найден в базе.\n"
            "Сначала загрузите прайс-лист."
        )
        return

    company = product.get("company", "")
    file_id = message.photo[-1].file_id
    db.add_media(article, file_id, "photo", company)

    msg_id = product.get("channel_message_id")
    if msg_id:
        try:
            margins = get_margins()
            post_text = formatter.format_product_post(
                product, margins,
                config.get("no_price_text", "Цена по запросу")
            )

            try:
                bot.delete_message(CHANNEL_ID, msg_id)
            except Exception:
                pass

            sent = bot.send_photo(
                CHANNEL_ID,
                photo=file_id,
                caption=post_text,
                parse_mode="HTML"
            )
            db.set_message_id(article, sent.message_id, company)

            bot.reply_to(
                message,
                f"✅ Фото привязано к <code>{article}</code> и пост обновлён!"
            )
        except Exception as e:
            logger.error(f"Ошибка обновления поста с фото: {e}")
            bot.reply_to(message, f"✅ Фото сохранено, но ошибка обновления: {e}")
    else:
        bot.reply_to(
            message,
            f"✅ Фото привязано к <code>{article}</code>.\n"
            f"Пост будет создан с фото при следующей загрузке прайса."
        )


@bot.message_handler(content_types=["video"])
def handle_video(message: types.Message):
    if not is_admin(message.from_user.id):
        return

    caption = message.caption
    if not caption:
        bot.reply_to(message, "⚠️ Отправьте видео с подписью — артикулом товара.")
        return

    article = caption.strip()
    product = db.get_product(article)

    if not product:
        bot.reply_to(message, f"❌ Товар <code>{article}</code> не найден в базе.")
        return

    company = product.get("company", "")
    file_id = message.video.file_id
    db.add_media(article, file_id, "video", company)
    bot.reply_to(message, f"✅ Видео привязано к <code>{article}</code>.")


# ─── Запуск ────────────────────────────────────────────────────
if __name__ == "__main__":
    margins = get_margins()
    logger.info("🚀 Бот запущен!")
    logger.info(f"📺 Канал: {CHANNEL_ID}")
    logger.info(f"💹 Наценки: {margins}")

    bot.infinity_polling(
        timeout=60,
        long_polling_timeout=60,
        logger_level=logging.INFO
    )
