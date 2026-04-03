"""
HostDatabase.py
Единый shared pool для всего приложения (хост-бот + все магазины).
Ограничения соединений управляются конфигом PostgreSQL-сервера (max_connections),
а не кодом приложения — параметры min_size/max_size не задаются.
"""
import os
import asyncpg
from typing import Optional

pool: asyncpg.Pool | None = None

DB_CONFIG = dict(
    user=os.getenv("DB_USER", "postgres"),
    password=os.getenv("DB_PASSWORD", ""),
    database=os.getenv("DB_NAME", ""),
    host=os.getenv("DB_HOST", "localhost"))


async def create_pool():
    global pool
    pool = await asyncpg.create_pool(
        **DB_CONFIG,
        max_inactive_connection_lifetime=300,  # Закрывает простаивающие соединения
        command_timeout=60,                    # Таймаут запроса (увеличен для тяжёлых запросов)
        server_settings={"application_name": "ShopHostBot"})

    # Хост-таблицы
    await pool.execute("""
        CREATE TABLE IF NOT EXISTS shops (
            id SERIAL PRIMARY KEY,
            owner_id BIGINT NOT NULL,
            bot_token TEXT NOT NULL UNIQUE,
            bot_username TEXT,
            schema_name TEXT NOT NULL,
            balance BIGINT DEFAULT 0,
            commission_percent INTEGER DEFAULT 10,
            created_at TIMESTAMP DEFAULT NOW()
        )""")
    await pool.execute("""
        CREATE TABLE IF NOT EXISTS withdrawals (
            id SERIAL PRIMARY KEY,
            schema_name TEXT NOT NULL,
            amount BIGINT NOT NULL,
            status TEXT DEFAULT 'pending',
            paid_at TIMESTAMP,
            admin_id BIGINT,
            pay_link TEXT,
            created_at TIMESTAMP DEFAULT NOW()
        )""")
    await pool.execute("""
        CREATE TABLE IF NOT EXISTS host_users (
            user_id BIGINT PRIMARY KEY,
            username TEXT,
            created_at TIMESTAMP DEFAULT NOW()
        )""")
    # Таблица для динамического управления администраторами
    await pool.execute("""
        CREATE TABLE IF NOT EXISTS host_admins (
            user_id BIGINT PRIMARY KEY,
            username TEXT,
            added_by BIGINT,
            added_at TIMESTAMP DEFAULT NOW()
        )""")

    # ─── Индексы для ускорения запросов ───
    # shops: поиск по owner_id (список магазинов пользователя)
    await pool.execute("""
        CREATE INDEX IF NOT EXISTS idx_shops_owner_id
        ON shops (owner_id)""")
    # shops: поиск по schema_name (часто используется)
    await pool.execute("""
        CREATE INDEX IF NOT EXISTS idx_shops_schema_name
        ON shops (schema_name)""")
    # shops: поиск по bot_username
    await pool.execute("""
        CREATE INDEX IF NOT EXISTS idx_shops_bot_username
        ON shops (bot_username)""")
    # withdrawals: поиск по schema_name + status (баланс магазина)
    await pool.execute("""
        CREATE INDEX IF NOT EXISTS idx_withdrawals_schema_status
        ON withdrawals (schema_name, status)""")
    # withdrawals: поиск по schema_name отдельно
    await pool.execute("""
        CREATE INDEX IF NOT EXISTS idx_withdrawals_schema_name
        ON withdrawals (schema_name)""")


# ─────────────────────────── Admins ───────────────────────────

async def get_all_admins() -> list[int]:
    """Возвращает список всех admin_id (из БД + из .env)."""
    from HostConfig import ADMINS as env_admins
    db_rows = await pool.fetch("SELECT user_id FROM host_admins")
    db_admins = [row["user_id"] for row in db_rows]
    return list(set(db_admins + list(env_admins)))


async def add_admin(user_id: int, username: str | None, added_by: int) -> bool:
    """Добавляет администратора. Возвращает False если уже есть."""
    existing = await pool.fetchval(
        "SELECT 1 FROM host_admins WHERE user_id=$1", user_id)
    if existing:
        return False
    await pool.execute(
        "INSERT INTO host_admins (user_id, username, added_by) VALUES ($1,$2,$3)",
        user_id, username, added_by)
    return True


async def remove_admin(user_id: int) -> bool:
    """Удаляет администратора. Возвращает False если не найден."""
    result = await pool.execute("DELETE FROM host_admins WHERE user_id=$1", user_id)
    return result != "DELETE 0"


async def list_admins():
    """Возвращает полную информацию об администраторах из БД."""
    return await pool.fetch(
        "SELECT user_id, username, added_by, added_at FROM host_admins ORDER BY added_at")


# ─────────────────────────── Shops ───────────────────────────

async def shop_exists(token: str) -> bool:
    return await pool.fetchval(
        "SELECT EXISTS(SELECT 1 FROM shops WHERE bot_token=$1)", token)


async def add_shop(owner_id: int, token: str, username: str, schema_name: str):
    await pool.execute(
        "INSERT INTO shops (owner_id, bot_token, bot_username, schema_name) "
        "VALUES ($1,$2,$3,$4)",
        owner_id, token, username, schema_name)


async def get_shops_by_owner(owner_id: int):
    return await pool.fetch(
        "SELECT id, bot_username, schema_name, created_at "
        "FROM shops WHERE owner_id=$1 ORDER BY created_at", owner_id)


async def delete_shop(owner_id: int, schema_name: str) -> bool:
    async with pool.acquire() as conn:
        shop = await conn.fetchrow(
            "SELECT bot_username FROM shops WHERE owner_id=$1 AND schema_name=$2",
            owner_id, schema_name)
        if not shop:
            return False
        try:
            await conn.execute(f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE')
        except Exception as e:
            print(f"[ERROR] Ошибка при удалении схемы {schema_name}: {e}")
            return False
        await conn.execute(
            "DELETE FROM shops WHERE owner_id=$1 AND schema_name=$2",
            owner_id, schema_name)
        return True


async def get_shop_by_username(username: str):
    return await pool.fetchrow("""
        SELECT bot_username, schema_name, bot_token, balance, commission_percent
        FROM shops WHERE bot_username=$1""", username)


async def get_shop_balance(schema_name: str, commission_percent: int, total_deposits: int) -> int:
    withdrawn = await pool.fetchval(
        "SELECT COALESCE(SUM(amount),0) FROM withdrawals "
        "WHERE schema_name=$1 AND status IN ('reserved','done')", schema_name)
    available = (total_deposits * (100 - int(commission_percent))) // 100 - (withdrawn or 0)
    return max(0, int(available))


async def get_shop_by_schema_name(schema_name: str):
    return await pool.fetchrow("SELECT * FROM shops WHERE schema_name=$1", schema_name)


async def get_shops_paginated(limit: int, offset: int):
    return await pool.fetch("""
        SELECT id, bot_username, schema_name, owner_id, created_at
        FROM shops ORDER BY created_at DESC LIMIT $1 OFFSET $2""", limit, offset)


async def count_shops() -> int:
    return await pool.fetchval("SELECT COUNT(*) FROM shops")


# ─────────────────────────── Users ───────────────────────────

async def add_host_user(user_id: int, username: str | None):
    await pool.execute("""
        INSERT INTO host_users (user_id, username) VALUES ($1,$2)
        ON CONFLICT (user_id) DO NOTHING""", user_id, username)


async def count_host_users() -> int:
    return await pool.fetchval("SELECT COUNT(*) FROM host_users")


async def get_all_shop_schemas() -> list[str]:
    rows = await pool.fetch("SELECT schema_name FROM shops")
    return [row["schema_name"] for row in rows]


async def count_all_shop_users() -> int:
    """Считает пользователей во всех магазинах через shared pool."""
    schemas = await get_all_shop_schemas()
    total = 0
    async with pool.acquire() as conn:
        for schema in schemas:
            try:
                count = await conn.fetchval(f'SELECT COUNT(*) FROM "{schema}".users')
                total += count
            except Exception:
                pass
    return total


# ─────────────────────────── Withdrawals ───────────────────────────

async def add_withdrawal(schema_name: str, amount: int, status: str = "reserved") -> int:
    row = await pool.fetchrow("""
        INSERT INTO withdrawals (schema_name, amount, status) VALUES ($1,$2,$3)
        RETURNING id""", schema_name, amount, status)
    return row["id"]


async def get_withdrawal(withdraw_id: int):
    return await pool.fetchrow("SELECT * FROM withdrawals WHERE id=$1", withdraw_id)


async def complete_withdrawal(withdraw_id: int, admin_id: Optional[int] = None,
                              pay_link: Optional[str] = None):
    await pool.execute("""
        UPDATE withdrawals SET status='done', admin_id=$2, pay_link=$3, paid_at=NOW()
        WHERE id=$1""", withdraw_id, admin_id, pay_link)


async def cancel_withdrawal(withdraw_id: int):
    await pool.execute("UPDATE withdrawals SET status='cancelled' WHERE id=$1", withdraw_id)


# ─────────────────────────── Lifecycle ───────────────────────────

async def close_pool():
    if pool:
        await pool.close()
