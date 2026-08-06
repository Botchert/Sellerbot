"""
database.py — Модуль работы с SQLite.
Хранит маппинг товаров → message_id в канале, а также медиафайлы.
"""

import sqlite3
import os
from typing import Optional


DB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
DB_PATH = os.path.join(DB_DIR, "products.db")


def get_connection() -> sqlite3.Connection:
    """Создать/получить соединение с БД."""
    os.makedirs(DB_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db():
    """Инициализация таблиц БД."""
    conn = get_connection()
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS products (
            article         TEXT PRIMARY KEY,
            name            TEXT NOT NULL,
            manufacturer    TEXT,
            quantity         INTEGER DEFAULT 0,
            base_price       REAL,
            channel_message_id  INTEGER,
            last_updated     TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS media (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            article         TEXT NOT NULL,
            file_id         TEXT NOT NULL,
            media_type      TEXT DEFAULT 'photo',
            FOREIGN KEY (article) REFERENCES products(article) ON DELETE CASCADE
        );

        CREATE INDEX IF NOT EXISTS idx_products_manufacturer
            ON products(manufacturer);

        CREATE INDEX IF NOT EXISTS idx_media_article
            ON media(article);
    """)
    conn.commit()
    conn.close()


def upsert_product(article: str, name: str, manufacturer: str,
                   quantity: int, base_price: Optional[float],
                   message_id: Optional[int] = None):
    """Вставить или обновить товар в БД."""
    conn = get_connection()
    existing = conn.execute(
        "SELECT channel_message_id FROM products WHERE article = ?",
        (article,)
    ).fetchone()

    if existing:
        # Обновляем, но сохраняем message_id если новый не передан
        if message_id is None:
            message_id = existing["channel_message_id"]
        conn.execute("""
            UPDATE products
            SET name = ?, manufacturer = ?, quantity = ?, base_price = ?,
                channel_message_id = ?, last_updated = CURRENT_TIMESTAMP
            WHERE article = ?
        """, (name, manufacturer, quantity, base_price, message_id, article))
    else:
        conn.execute("""
            INSERT INTO products (article, name, manufacturer, quantity,
                                  base_price, channel_message_id)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (article, name, manufacturer, quantity, base_price, message_id))

    conn.commit()
    conn.close()


def set_message_id(article: str, message_id: int):
    """Установить message_id для товара после публикации."""
    conn = get_connection()
    conn.execute(
        "UPDATE products SET channel_message_id = ? WHERE article = ?",
        (message_id, article)
    )
    conn.commit()
    conn.close()


def get_product(article: str) -> Optional[dict]:
    """Получить товар по артикулу."""
    conn = get_connection()
    row = conn.execute(
        "SELECT * FROM products WHERE article = ?", (article,)
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def get_all_products() -> list[dict]:
    """Получить все товары."""
    conn = get_connection()
    rows = conn.execute("SELECT * FROM products ORDER BY manufacturer, article").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_products_with_messages() -> dict[str, int]:
    """Вернуть маппинг article → message_id для товаров с постами."""
    conn = get_connection()
    rows = conn.execute(
        "SELECT article, channel_message_id FROM products WHERE channel_message_id IS NOT NULL"
    ).fetchall()
    conn.close()
    return {row["article"]: row["channel_message_id"] for row in rows}


def get_stats() -> dict:
    """Статистика: всего товаров, опубликовано, последнее обновление."""
    conn = get_connection()
    total = conn.execute("SELECT COUNT(*) as c FROM products").fetchone()["c"]
    published = conn.execute(
        "SELECT COUNT(*) as c FROM products WHERE channel_message_id IS NOT NULL"
    ).fetchone()["c"]
    last = conn.execute(
        "SELECT MAX(last_updated) as lu FROM products"
    ).fetchone()["lu"]
    manufacturers = conn.execute(
        "SELECT COUNT(DISTINCT manufacturer) as c FROM products"
    ).fetchone()["c"]
    conn.close()
    return {
        "total": total,
        "published": published,
        "last_updated": last or "—",
        "manufacturers": manufacturers,
    }


# --- Медиа ---

def add_media(article: str, file_id: str, media_type: str = "photo"):
    """Добавить медиафайл к товару."""
    conn = get_connection()
    conn.execute(
        "INSERT INTO media (article, file_id, media_type) VALUES (?, ?, ?)",
        (article, file_id, media_type)
    )
    conn.commit()
    conn.close()


def get_media(article: str) -> list[dict]:
    """Получить все медиафайлы товара."""
    conn = get_connection()
    rows = conn.execute(
        "SELECT file_id, media_type FROM media WHERE article = ?", (article,)
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def clear_media(article: str):
    """Удалить все медиафайлы товара."""
    conn = get_connection()
    conn.execute("DELETE FROM media WHERE article = ?", (article,))
    conn.commit()
    conn.close()


# Инициализация при импорте
init_db()
