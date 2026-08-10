"""
database.py — Модуль работы с SQLite.
Хранит маппинг товаров → message_id в канале, а также медиафайлы.
Составной ключ (article, company) позволяет хранить одинаковые артикулы
от разных поставщиков как отдельные записи.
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
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db():
    """Инициализация таблиц БД."""
    conn = get_connection()

    # Проверяем, нужна ли миграция (старая схема без company)
    tables = [r["name"] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    ).fetchall()]

    if "products" in tables:
        columns = [row["name"] for row in
                   conn.execute("PRAGMA table_info(products)").fetchall()]
        if "company" not in columns:
            # Миграция: пересоздаём таблицу с новой схемой
            conn.executescript("""
                ALTER TABLE products RENAME TO products_old;

                CREATE TABLE products (
                    article         TEXT NOT NULL,
                    company         TEXT NOT NULL DEFAULT '',
                    name            TEXT NOT NULL,
                    manufacturer    TEXT,
                    quantity        INTEGER DEFAULT 0,
                    base_price      REAL,
                    channel_message_id  INTEGER,
                    last_updated    TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (article, company)
                );

                INSERT OR IGNORE INTO products
                    (article, company, name, manufacturer, quantity,
                     base_price, channel_message_id, last_updated)
                SELECT article, '', name, manufacturer, quantity,
                       base_price, channel_message_id, last_updated
                FROM products_old;

                DROP TABLE products_old;
            """)
            conn.commit()

    # Миграция media (если без company)
    if "media" in tables:
        media_cols = [row["name"] for row in
                      conn.execute("PRAGMA table_info(media)").fetchall()]
        if "company" not in media_cols:
            conn.executescript("""
                ALTER TABLE media RENAME TO media_old;

                CREATE TABLE media (
                    id              INTEGER PRIMARY KEY AUTOINCREMENT,
                    article         TEXT NOT NULL,
                    company         TEXT NOT NULL DEFAULT '',
                    file_id         TEXT NOT NULL,
                    media_type      TEXT DEFAULT 'photo'
                );

                INSERT INTO media (article, company, file_id, media_type)
                SELECT article, '', file_id, media_type FROM media_old;

                DROP TABLE media_old;
            """)
            conn.commit()

    conn.executescript("""
        CREATE TABLE IF NOT EXISTS products (
            article         TEXT NOT NULL,
            company         TEXT NOT NULL DEFAULT '',
            name            TEXT NOT NULL,
            manufacturer    TEXT,
            quantity        INTEGER DEFAULT 0,
            base_price      REAL,
            channel_message_id  INTEGER,
            last_updated    TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (article, company)
        );

        CREATE TABLE IF NOT EXISTS media (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            article         TEXT NOT NULL,
            company         TEXT NOT NULL DEFAULT '',
            file_id         TEXT NOT NULL,
            media_type      TEXT DEFAULT 'photo'
        );

        CREATE INDEX IF NOT EXISTS idx_products_manufacturer
            ON products(manufacturer);

        CREATE INDEX IF NOT EXISTS idx_products_company
            ON products(company);

        CREATE INDEX IF NOT EXISTS idx_media_article_company
            ON media(article, company);
    """)
    conn.commit()
    conn.close()


def upsert_product(article: str, name: str, manufacturer: str,
                   quantity: int, base_price: Optional[float],
                   company: str = "",
                   message_id: Optional[int] = None):
    """Вставить или обновить товар в БД."""
    conn = get_connection()
    existing = conn.execute(
        "SELECT channel_message_id FROM products WHERE article = ? AND company = ?",
        (article, company)
    ).fetchone()

    if existing:
        if message_id is None:
            message_id = existing["channel_message_id"]
        conn.execute("""
            UPDATE products
            SET name = ?, manufacturer = ?, quantity = ?, base_price = ?,
                channel_message_id = ?, last_updated = CURRENT_TIMESTAMP
            WHERE article = ? AND company = ?
        """, (name, manufacturer, quantity, base_price, message_id,
              article, company))
    else:
        conn.execute("""
            INSERT INTO products (article, company, name, manufacturer,
                                  quantity, base_price, channel_message_id)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (article, company, name, manufacturer, quantity,
              base_price, message_id))

    conn.commit()
    conn.close()


def set_message_id(article: str, message_id: int, company: str = ""):
    """Установить message_id для товара после публикации."""
    conn = get_connection()
    conn.execute(
        "UPDATE products SET channel_message_id = ? WHERE article = ? AND company = ?",
        (message_id, article, company)
    )
    conn.commit()
    conn.close()


def get_product(article: str, company: str = None) -> Optional[dict]:
    """Получить товар по артикулу (и опционально компании)."""
    conn = get_connection()
    if company is not None:
        row = conn.execute(
            "SELECT * FROM products WHERE article = ? AND company = ?",
            (article, company)
        ).fetchone()
    else:
        # Ищем первый попавшийся (для обратной совместимости)
        row = conn.execute(
            "SELECT * FROM products WHERE article = ?", (article,)
        ).fetchone()
    conn.close()
    return dict(row) if row else None


def get_products_by_article(article: str) -> list[dict]:
    """Получить все товары с данным артикулом (от разных компаний)."""
    conn = get_connection()
    rows = conn.execute(
        "SELECT * FROM products WHERE article = ?", (article,)
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_all_products(company: str = None) -> list[dict]:
    """Получить все товары (опционально фильтр по компании)."""
    conn = get_connection()
    if company:
        rows = conn.execute(
            "SELECT * FROM products WHERE company = ? ORDER BY manufacturer, article",
            (company,)
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM products ORDER BY company, manufacturer, article"
        ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_products_with_messages(company: str = None) -> dict[tuple, int]:
    """Вернуть маппинг (article, company) → message_id для товаров с постами."""
    conn = get_connection()
    if company:
        rows = conn.execute(
            "SELECT article, company, channel_message_id FROM products "
            "WHERE channel_message_id IS NOT NULL AND company = ?",
            (company,)
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT article, company, channel_message_id FROM products "
            "WHERE channel_message_id IS NOT NULL"
        ).fetchall()
    conn.close()
    return {(row["article"], row["company"]): row["channel_message_id"]
            for row in rows}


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
    companies = conn.execute(
        "SELECT DISTINCT company FROM products WHERE company != ''"
    ).fetchall()
    conn.close()
    return {
        "total": total,
        "published": published,
        "last_updated": last or "—",
        "manufacturers": manufacturers,
        "companies": [r["company"] for r in companies],
    }


def get_companies() -> list[str]:
    """Получить список всех компаний."""
    conn = get_connection()
    rows = conn.execute(
        "SELECT DISTINCT company FROM products WHERE company != '' ORDER BY company"
    ).fetchall()
    conn.close()
    return [r["company"] for r in rows]


# --- Медиа ---

def add_media(article: str, file_id: str, media_type: str = "photo",
              company: str = ""):
    """Добавить медиафайл к товару."""
    conn = get_connection()
    conn.execute(
        "INSERT INTO media (article, company, file_id, media_type) VALUES (?, ?, ?, ?)",
        (article, company, file_id, media_type)
    )
    conn.commit()
    conn.close()


def get_media(article: str, company: str = "") -> list[dict]:
    """Получить все медиафайлы товара."""
    conn = get_connection()
    rows = conn.execute(
        "SELECT file_id, media_type FROM media WHERE article = ? AND company = ?",
        (article, company)
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def clear_media(article: str, company: str = ""):
    """Удалить все медиафайлы товара."""
    conn = get_connection()
    conn.execute(
        "DELETE FROM media WHERE article = ? AND company = ?",
        (article, company)
    )
    conn.commit()
    conn.close()


# Инициализация при импорте
init_db()
