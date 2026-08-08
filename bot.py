"""
bot.py — Основной файл Telegram-бота для выгрузки прайс-листа в канал.

Команды:
    /start              — Приветствие и инструкция
    /margin <число>     — Изменить наценку (напр. /margin 10)
    /margin             — Показать текущую наценку
    /stats              — Статистика канала
    /recalc             — Пересчитать все цены и обновить посты
    Отправка .xlsx      — Парсинг и публикация/обновление постов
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
        return json.load(f)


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


def is_admin(user_id: int) -> bool:
    """Проверить, является ли пользователь администратором."""
    admin_ids = config.get("admin_ids", [])
    # Если список пуст — пропускаем всех (для удобства первой настройки)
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



@bot.message_handler(commands=["start", "help"])
def cmd_start(message: types.Message):
    if not is_admin(message.from_user.id):
        return

    text = (
        "🤖 <b>Бот управления прайс-листом</b>\n"
        "━━━━━━━━━━━━━━━━\n\n"
        "📋 <b>Команды:</b>\n"
        "/margin — Показать текущую наценку\n"
        "/margin <i>число</i> — Изменить наценку (напр. <code>/margin 10</code>)\n"
        "/stats — Статистика канала\n"
        "/recalc — Пересчитать все цены и обновить посты\n"
        "/find <i>артикул</i> — Найти товар по артикулу\n\n"
        "📤 <b>Загрузка прайса:</b>\n"
        "Отправьте файл <code>.xlsx</code> с товарами.\n\n"
        "📸 <b>Медиафайлы:</b>\n"
        "Отправьте фото/видео с подписью — артикулом товара.\n"
        "Или загрузите Excel-файл с именем <code>media.xlsx</code> "
        "(колонки: Артикул, Ссылки на фото).\n\n"
        f"💹 Текущая наценка: <b>{config.get('margin_percent', 5)}%</b>\n"
        f"📺 Канал: <code>{CHANNEL_ID}</code>"
    )
    bot.reply_to(message, text)


# ─── /margin ───────────────────────────────────────────────────
@bot.message_handler(commands=["margin"])
def cmd_margin(message: types.Message):
    if not is_admin(message.from_user.id):
        return

    parts = message.text.strip().split()

    if len(parts) == 1:
        # Показать текущую маржу
        bot.reply_to(
            message,
            f"💹 Текущая наценка: <b>{config['margin_percent']}%</b>\n"
            f"Для изменения: <code>/margin 10</code>"
        )
        return

    try:
        new_margin = float(parts[1])
        if new_margin < 0 or new_margin > 1000:
            raise ValueError("Наценка вне диапазона")
    except ValueError:
        bot.reply_to(message, "⚠️ Укажите число от 0 до 1000. Пример: <code>/margin 7.5</code>")
        return

    old_margin = config["margin_percent"]
    config["margin_percent"] = new_margin
    save_config(config)
    bot.reply_to(
        message,
        f"✅ Наценка изменена: <b>{old_margin}%</b> → <b>{new_margin}%</b>\n\n"
        f"Для обновления цен в канале используйте /recalc"
    )


# ─── /stats ────────────────────────────────────────────────────
@bot.message_handler(commands=["stats"])
def cmd_stats(message: types.Message):
    if not is_admin(message.from_user.id):
        return

    stats = db.get_stats()
    text = formatter.format_stats(stats, config["margin_percent"])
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
    product = db.get_product(query)

    if not product:
        bot.reply_to(message, f"❌ Товар с артикулом <code>{query}</code> не найден в базе.")
        return

    text = formatter.format_product_post(product, config["margin_percent"],
                                         config.get("no_price_text", "Цена по запросу"))
    msg_id = product.get("channel_message_id")
    if msg_id:
        text += f"\n\n🔗 Пост в канале: message_id={msg_id}"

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

    status_msg = bot.reply_to(
        message,
        f"🔄 Пересчёт <b>{len(published)}</b> позиций с наценкой "
        f"<b>{config['margin_percent']}%</b>..."
    )

    updated = 0
    skipped = 0
    errors = 0

    for i, product in enumerate(published):
        try:
            new_text = formatter.format_product_post(
                product, config["margin_percent"],
                config.get("no_price_text", "Цена по запросу")
            )

            # Проверяем, есть ли медиа у товара
            media_list = db.get_media(product["article"])

            if media_list:
                # Если пост с медиа — редактируем подпись
                bot.edit_message_caption(
                    caption=new_text,
                    chat_id=CHANNEL_ID,
                    message_id=product["channel_message_id"],
                    parse_mode="HTML"
                )
            else:
                # Обычный текстовый пост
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

        # Обновляем статус каждые 50 позиций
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

    status_msg = bot.reply_to(message, "⏳ Скачиваю и обрабатываю файл...")

    try:
        # Скачиваем файл
        file_info = bot.get_file(doc.file_id)
        downloaded = bot.download_file(file_info.file_path)

        with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tmp:
            tmp.write(downloaded)
            tmp_path = tmp.name

        if is_media_file:
            _handle_media_excel(message, tmp_path, status_msg)
        else:
            _handle_price_excel(message, tmp_path, status_msg)

    except Exception as e:
        logger.error(f"Ошибка обработки файла: {e}", exc_info=True)
        bot.edit_message_text(
            text=f"❌ Ошибка обработки файла:\n<code>{e}</code>",
            chat_id=status_msg.chat.id,
            message_id=status_msg.message_id
        )
    finally:
        # Удаляем временный файл
        try:
            os.unlink(tmp_path)
        except Exception:
            pass


def _handle_price_excel(message: types.Message, file_path: str,
                        status_msg: types.Message):
    """Обработка прайс-листа: парсинг → публикация/обновление постов."""
    products = excel_parser.parse_excel(file_path)

    if not products:
        bot.edit_message_text(
            text="⚠️ Файл пуст или не содержит корректных данных.",
            chat_id=status_msg.chat.id,
            message_id=status_msg.message_id
        )
        return

    bot.edit_message_text(
        text=f"📋 Найдено <b>{len(products)}</b> позиций. Начинаю выгрузку...",
        chat_id=status_msg.chat.id,
        message_id=status_msg.message_id
    )

    # Получаем существующие посты
    existing = db.get_products_with_messages()

    added = 0
    updated = 0
    skipped = 0
    errors = 0

    for i, product in enumerate(products):
        article = product["article"]

        try:
            # Формируем текст поста
            post_text = formatter.format_product_post(
                product, config["margin_percent"],
                config.get("no_price_text", "Цена по запросу")
            )

            if article in existing and existing[article] is not None:
                # Пост уже есть — проверяем, нужно ли обновлять
                old_product = db.get_product(article)
                needs_update = (
                    old_product is None
                    or old_product["quantity"] != product["quantity"]
                    or old_product["base_price"] != product["base_price"]
                    or old_product["name"] != product["name"]
                    or old_product["manufacturer"] != product["manufacturer"]
                )

                if needs_update:
                    msg_id = existing[article]
                    try:
                        # Проверяем, есть ли медиа
                        media_list = db.get_media(article)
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
                            # Пост удалён — создаём заново
                            sent = bot.send_message(
                                CHANNEL_ID, post_text, parse_mode="HTML"
                            )
                            db.set_message_id(article, sent.message_id)
                            added += 1
                        else:
                            raise
                else:
                    skipped += 1

                # Обновляем данные в БД
                db.upsert_product(
                    article, product["name"], product["manufacturer"],
                    product["quantity"], product["base_price"]
                )
            else:
                # Новая позиция — отправляем пост
                media_list = db.get_media(article)

                if media_list:
                    # Отправляем с фото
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

                # Сохраняем в БД
                db.upsert_product(
                    article, product["name"], product["manufacturer"],
                    product["quantity"], product["base_price"],
                    message_id=sent.message_id
                )
                added += 1

        except Exception as e:
            logger.warning(f"Ошибка для {article}: {e}")
            errors += 1
            # Всё равно сохраняем в БД (без message_id)
            db.upsert_product(
                article, product["name"], product["manufacturer"],
                product["quantity"], product["base_price"]
            )

        # Прогресс каждые 50 позиций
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

    # Итоговый отчёт
    report = formatter.format_upload_report(added, updated, errors, skipped)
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

        # Сохраняем URL-ы как file_id (потом можно загружать)
        db.clear_media(article)
        for url in urls:
            db.add_media(article, url, "photo")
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
            "Пример: отправьте фото с подписью <code>12851</code>"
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

    # Берём фото наибольшего размера
    file_id = message.photo[-1].file_id
    db.add_media(article, file_id, "photo")

    # Если товар опубликован — обновляем пост с фото
    msg_id = product.get("channel_message_id")
    if msg_id:
        try:
            post_text = formatter.format_product_post(
                product, config["margin_percent"],
                config.get("no_price_text", "Цена по запросу")
            )

            # Удаляем старый пост и создаём новый с фото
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
            db.set_message_id(article, sent.message_id)

            bot.reply_to(
                message,
                f"✅ Фото привязано к <code>{article}</code> и пост обновлён!"
            )
        except Exception as e:
            logger.error(f"Ошибка обновления поста с фото: {e}")
            bot.reply_to(message, f"✅ Фото сохранено, но ошибка обновления поста: {e}")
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
        bot.reply_to(
            message,
            "⚠️ Отправьте видео с подписью — артикулом товара."
        )
        return

    article = caption.strip()
    product = db.get_product(article)

    if not product:
        bot.reply_to(message, f"❌ Товар <code>{article}</code> не найден в базе.")
        return

    file_id = message.video.file_id
    db.add_media(article, file_id, "video")
    bot.reply_to(message, f"✅ Видео привязано к <code>{article}</code>.")


# ─── Группа медиа (media group) ───────────────────────────────
@bot.message_handler(content_types=["media_group"])
def handle_media_group(message: types.Message):
    """Обработка группы медиа (альбом)."""
    # pyTelegramBotAPI может не поддерживать media_group напрямую,
    # но фото из группы приходят как отдельные сообщения с media_group_id
    pass


# ─── Запуск ────────────────────────────────────────────────────
if __name__ == "__main__":
    logger.info("🚀 Бот запущен!")
    logger.info(f"📺 Канал: {CHANNEL_ID}")
    logger.info(f"💹 Наценка: {config['margin_percent']}%")

    # Запускаем polling
    bot.infinity_polling(
        timeout=60,
        long_polling_timeout=60,
        logger_level=logging.INFO
    )
