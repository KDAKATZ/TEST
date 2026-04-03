"""
SHOP/database.py
Все операции с БД для магазинов.
Использует ОБЩИЙ пул из HostDatabase (один пул на всё приложение).
Схема выбирается через ContextVar — изолировано для каждой корутины.
"""
import json
from contextvars import ContextVar

# ContextVar для схемы текущего магазина (изоляция между корутинами)
_current_schema: ContextVar[str] = ContextVar("shop_schema", default="public")


class _SchemaConnection:
    """Контекстный менеджер: берёт соединение из shared pool, ставит search_path."""

    def __init__(self, real_pool):
        self._real_pool = real_pool
        self._conn = None

    async def __aenter__(self):
        schema = _current_schema.get()
        self._conn = await self._real_pool.acquire()
        await self._conn.execute(f'SET search_path TO "{schema}",public')
        return self._conn

    async def __aexit__(self, *args):
        await self._real_pool.release(self._conn)


class _SchemaPool:
    """
    Прокси над shared asyncpg pool.
    Автоматически ставит search_path для текущей схемы (из ContextVar).
    Интерфейс полностью совместим с asyncpg.Pool, чтобы хэндлеры не менять.
    """

    @property
    def _pool(self):
        import HostDatabase
        return HostDatabase.pool

    async def _run(self, method: str, query: str, *args):
        schema = _current_schema.get()
        async with self._pool.acquire() as conn:
            await conn.execute(f'SET search_path TO "{schema}",public')
            return await getattr(conn, method)(query, *args)

    async def fetch(self, q, *args):
        return await self._run("fetch", q, *args)

    async def fetchrow(self, q, *args):
        return await self._run("fetchrow", q, *args)

    async def fetchval(self, q, *args):
        return await self._run("fetchval", q, *args)

    async def execute(self, q, *args):
        return await self._run("execute", q, *args)

    def acquire(self):
        return _SchemaConnection(self._pool)


# Этот объект используется во всех хэндлерах и функциях магазина
pool = _SchemaPool()


# ─────────────────────────── Setup ───────────────────────────

async def create_pool(schema: str):
    """Устанавливает схему и создаёт таблицы если нужно. Общий пул уже создан."""
    import HostDatabase
    _current_schema.set(schema)
    async with HostDatabase.pool.acquire() as conn:
        await conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
        await conn.execute(f'SET search_path TO "{schema}",public')
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS users(
                user_id BIGINT PRIMARY KEY,
                username TEXT,
                balance INTEGER DEFAULT 0,
                discount_percent INTEGER DEFAULT 0,
                referral_percent INTEGER DEFAULT 5
            )""")
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS categories (
                id SERIAL PRIMARY KEY,
                name TEXT NOT NULL UNIQUE
            )""")
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS products (
                id SERIAL PRIMARY KEY,
                category_name TEXT NOT NULL,
                name TEXT NOT NULL,
                price INTEGER NOT NULL DEFAULT 0,
                description TEXT DEFAULT '',
                images TEXT[] DEFAULT '{}',
                items JSONB DEFAULT '[]',
                UNIQUE(category_name, name)
            )""")
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS deposits(
                id SERIAL PRIMARY KEY,
                user_id BIGINT NOT NULL,
                amount INTEGER NOT NULL,
                created_at TIMESTAMP DEFAULT NOW()
            )""")
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS purchases (
                id SERIAL PRIMARY KEY,
                user_id BIGINT NOT NULL,
                category TEXT NOT NULL,
                product TEXT NOT NULL,
                price INTEGER NOT NULL,
                created_at TIMESTAMP DEFAULT NOW()
            )""")
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS promocodes (
                code TEXT PRIMARY KEY,
                promo_type TEXT NOT NULL,
                value INTEGER NOT NULL,
                max_uses INTEGER DEFAULT 1,
                used_count INTEGER DEFAULT 0,
                active BOOLEAN DEFAULT TRUE,
                created_at TIMESTAMP DEFAULT NOW()
            )""")
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS promocode_uses (
                id SERIAL PRIMARY KEY,
                code TEXT NOT NULL,
                user_id BIGINT NOT NULL,
                used_at TIMESTAMP DEFAULT NOW(),
                CONSTRAINT promo_user_unique UNIQUE (code, user_id),
                CONSTRAINT promo_code_fk FOREIGN KEY (code)
                    REFERENCES promocodes(code) ON DELETE CASCADE
            )""")
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS referrals (
                user_id BIGINT PRIMARY KEY,
                referrer_id BIGINT NOT NULL
            )""")
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS bot_texts (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                locked BOOLEAN DEFAULT FALSE
            )""")
        await conn.execute("""
            INSERT INTO bot_texts (key, value, locked)
            VALUES ('faq_footer', 'Магазин сделан при помощи SGCompany', TRUE)
            ON CONFLICT DO NOTHING""")

        # ─── Индексы для ускорения запросов ───
        # deposits: частый запрос по user_id и created_at (статистика)
        await conn.execute(f"""
            CREATE INDEX IF NOT EXISTS "{schema}_idx_deposits_user_id"
            ON "{schema}".deposits (user_id)""")
        await conn.execute(f"""
            CREATE INDEX IF NOT EXISTS "{schema}_idx_deposits_created_at"
            ON "{schema}".deposits (created_at)""")
        # purchases: запрос по user_id и created_at
        await conn.execute(f"""
            CREATE INDEX IF NOT EXISTS "{schema}_idx_purchases_user_id"
            ON "{schema}".purchases (user_id)""")
        await conn.execute(f"""
            CREATE INDEX IF NOT EXISTS "{schema}_idx_purchases_created_at"
            ON "{schema}".purchases (created_at)""")
        # products: запрос по category_name (каталог товаров)
        await conn.execute(f"""
            CREATE INDEX IF NOT EXISTS "{schema}_idx_products_category_name"
            ON "{schema}".products (category_name)""")
        # referrals: запрос по referrer_id (список рефералов)
        await conn.execute(f"""
            CREATE INDEX IF NOT EXISTS "{schema}_idx_referrals_referrer_id"
            ON "{schema}".referrals (referrer_id)""")
        # promocodes: запрос по активным промокодам
        await conn.execute(f"""
            CREATE INDEX IF NOT EXISTS "{schema}_idx_promocodes_active"
            ON "{schema}".promocodes (active)""")
        # promocode_uses: запрос по code + user_id (проверка использования)
        await conn.execute(f"""
            CREATE INDEX IF NOT EXISTS "{schema}_idx_promocode_uses_code_user"
            ON "{schema}".promocode_uses (code, user_id)""")


async def close_pool():
    """No-op: shared pool закрывается только при завершении приложения."""
    pass


# ─────────────────────────── Users ───────────────────────────

async def get_referral_link(bot, user_id: int) -> str:
    me = await bot.get_me()
    return f"https://t.me/{me.username}?start={user_id}"


async def update_username(user_id, username):
    await pool.execute(
        "UPDATE users SET username=$1 WHERE user_id=$2", username, user_id)


async def count_users():
    return await pool.fetchval("SELECT COUNT(*) FROM users")


async def get_user(user_id: int):
    return await pool.fetchrow("SELECT * FROM users WHERE user_id=$1", user_id)


async def get_user_balance(user_id: int) -> int:
    user = await pool.fetchrow("SELECT balance FROM users WHERE user_id=$1", user_id)
    return user["balance"] if user else 0


async def deduct_user_balance(user_id: int, amount: int) -> bool:
    balance = await get_user_balance(user_id)
    if balance < amount:
        return False
    await pool.execute(
        "UPDATE users SET balance = balance - $1 WHERE user_id=$2", amount, user_id)
    return True


# ─────────────────────────── Categories ───────────────────────────

async def add_category(name: str):
    await pool.execute("INSERT INTO categories (name) VALUES ($1)", name)


async def get_category_names():
    rows = await pool.fetch("SELECT name FROM categories ORDER BY name")
    return [row["name"] for row in rows]


async def category_exists(name: str) -> bool:
    return await pool.fetchval(
        "SELECT EXISTS(SELECT 1 FROM categories WHERE name=$1)", name)


async def delete_category_with_products(name: str):
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute("DELETE FROM products WHERE category_name=$1", name)
            await conn.execute("DELETE FROM categories WHERE name=$1", name)


# ─────────────────────────── Products ───────────────────────────

async def add_product(category: str, name: str, price: int = 0):
    await pool.execute(
        "INSERT INTO products (category_name, name, price) VALUES ($1, $2, $3)",
        category, name, price)


async def delete_product(category: str, name: str):
    await pool.execute(
        "DELETE FROM products WHERE category_name=$1 AND name=$2", category, name)


async def update_product_price(category: str, name: str, price: int):
    await pool.execute(
        "UPDATE products SET price=$1 WHERE category_name=$2 AND name=$3",
        price, category, name)


async def update_product_description(category: str, name: str, description: str):
    await pool.execute(
        "UPDATE products SET description=$1 WHERE category_name=$2 AND name=$3",
        description, category, name)


async def add_product_image(category: str, name: str, file_id: str):
    await pool.execute(
        "UPDATE products SET images = array_append(images, $1) "
        "WHERE category_name=$2 AND name=$3",
        file_id, category, name)


async def get_products_by_category(category: str):
    rows = await pool.fetch(
        "SELECT name, price, description, images FROM products "
        "WHERE category_name=$1 ORDER BY name", category)
    return [{"name": r["name"], "price": r["price"],
             "description": r["description"], "images": r["images"]} for r in rows]


async def add_product_item(category: str, name: str, content: str, one_time: bool = False):
    product = await pool.fetchrow(
        "SELECT items FROM products WHERE category_name=$1 AND name=$2", category, name)
    items = json.loads(product["items"]) if product["items"] else []
    items.append({"content": content, "one_time": one_time})
    await pool.execute(
        "UPDATE products SET items=$1 WHERE category_name=$2 AND name=$3",
        json.dumps(items), category, name)


async def get_product_items(category: str, name: str):
    product = await pool.fetchrow(
        "SELECT items FROM products WHERE category_name=$1 AND name=$2", category, name)
    return json.loads(product["items"]) if product["items"] else []


async def pop_product_item(category: str, name: str):
    items = await get_product_items(category, name)
    if not items:
        return None
    item = items.pop(0)
    await pool.execute(
        "UPDATE products SET items=$1 WHERE category_name=$2 AND name=$3",
        json.dumps(items), category, name)
    return item


async def get_item_count(category: str, name: str) -> int:
    return len(await get_product_items(category, name))


async def pop_one_time_item(category: str, name: str):
    items = await get_product_items(category, name)
    if not items:
        return None
    for i, item in enumerate(items):
        if item.get("one_time", False):
            items.pop(i)
            await pool.execute(
                "UPDATE products SET items=$1 WHERE category_name=$2 AND name=$3",
                json.dumps(items), category, name)
            return item
    return None


async def get_next_item(category: str, name: str):
    items = await get_product_items(category, name)
    return items[0] if items else None


# ─────────────────────────── Deposits & Purchases ───────────────────────────

async def add_deposit(user_id: int, amount: int):
    await pool.execute(
        "INSERT INTO deposits (user_id, amount) VALUES ($1, $2)", user_id, amount)


async def count_buyers() -> int:
    return await pool.fetchval("SELECT COUNT(DISTINCT user_id) FROM purchases")


async def add_purchase(user_id: int, category: str, product: str, price: int) -> int:
    row = await pool.fetchrow(
        "INSERT INTO purchases (user_id, category, product, price) "
        "VALUES ($1, $2, $3, $4) RETURNING id",
        user_id, category, product, price)
    return row["id"]


async def sum_deposits_all() -> int:
    return await pool.fetchval("SELECT COALESCE(SUM(amount), 0) FROM deposits")


async def sum_deposits_month() -> int:
    return await pool.fetchval("""
        SELECT COALESCE(SUM(amount), 0) FROM deposits
        WHERE date_trunc('month', created_at) = date_trunc('month', NOW())""")


# ─────────────────────────── Promocodes ───────────────────────────

async def create_promocode(code: str, promo_type: str, value: int, max_uses: int):
    await pool.execute(
        "INSERT INTO promocodes (code, promo_type, value, max_uses) VALUES ($1,$2,$3,$4)",
        code.upper(), promo_type, value, max_uses)


async def get_promocode(code: str):
    return await pool.fetchrow(
        "SELECT * FROM promocodes WHERE code=$1 AND active=TRUE", code.upper())


async def get_all_promocodes():
    rows = await pool.fetch("SELECT code FROM promocodes WHERE active=TRUE ORDER BY code")
    return [row["code"] for row in rows]


async def promocode_used_by_user(code: str, user_id: int) -> bool:
    return await pool.fetchval(
        "SELECT EXISTS(SELECT 1 FROM promocode_uses WHERE code=$1 AND user_id=$2)",
        code.upper(), user_id)


async def use_promocode(code: str, user_id: int):
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                "INSERT INTO promocode_uses (code, user_id) VALUES ($1,$2)",
                code.upper(), user_id)
            result = await conn.execute("""
                UPDATE promocodes
                SET used_count = used_count + 1,
                    active = (used_count + 1) < max_uses
                WHERE code=$1 AND active=TRUE""", code.upper())
            if result == "UPDATE 0":
                raise ValueError("Промокод исчерпан")


async def delete_promocode(code: str):
    await pool.execute("DELETE FROM promocodes WHERE code=$1", code)


# ─────────────────────────── Discounts & Referrals ───────────────────────────

async def set_user_discount(user_id: int, percent: int):
    await pool.execute(
        "UPDATE users SET discount_percent=$1 WHERE user_id=$2", percent, user_id)


async def get_user_discount(user_id: int) -> int:
    return await pool.fetchval(
        "SELECT discount_percent FROM users WHERE user_id=$1", user_id) or 0


async def clear_user_discount(user_id: int):
    await pool.execute("UPDATE users SET discount_percent=0 WHERE user_id=$1", user_id)


async def add_referral(user_id: int, referrer_id: int):
    await pool.execute(
        "INSERT INTO referrals (user_id, referrer_id) VALUES ($1, $2) ON CONFLICT DO NOTHING",
        user_id, referrer_id)


async def get_referrer(user_id: int) -> int | None:
    return await pool.fetchval(
        "SELECT referrer_id FROM referrals WHERE user_id=$1", user_id)


async def get_referrals(referrer_id: int) -> list[int]:
    rows = await pool.fetch(
        "SELECT user_id FROM referrals WHERE referrer_id=$1", referrer_id)
    return [row["user_id"] for row in rows]


async def get_user_referral_percent(user_id: int) -> int:
    return await pool.fetchval(
        "SELECT referral_percent FROM users WHERE user_id=$1", user_id) or 0


# ─────────────────────────── Bot texts ───────────────────────────

async def get_bot_text(key: str) -> str | None:
    return await pool.fetchval("SELECT value FROM bot_texts WHERE key=$1", key)


async def set_bot_text(key: str, value: str):
    await pool.execute("""
        INSERT INTO bot_texts (key, value) VALUES ($1, $2)
        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value
        WHERE bot_texts.locked = FALSE""", key, value)


async def is_text_locked(key: str) -> bool:
    return await pool.fetchval(
        "SELECT locked FROM bot_texts WHERE key=$1", key) or False
