"""
HostMain.py — точка входа хост-бота.

Архитектура:
 - Один процесс, один asyncio event loop
 - Один shared asyncpg pool (HostDatabase.pool)
 - Хост-бот: отдельный Dispatcher
 - Все магазины: ОДИН shop_dp с UnifiedShopMiddleware (outer middleware!)
   shop_dp регистрирует outer_middleware на update-уровне — это гарантирует
   что _current_schema и _current_admins установлены ДО любой обработки
 - При создании нового магазина добавляется новый polling-task
 - Каждый _poll() таск устанавливает ContextVar в самом начале (дополнительная защита)
"""

import os
import sys
import asyncio
import logging

# Загружаем .env ДО импорта конфигов
_env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
if os.path.exists(_env_path):
    with open(_env_path) as _f:
        for _line in _f:
            _line = _line.strip()
            if _line and not _line.startswith("#") and "=" in _line:
                _key, _, _val = _line.partition("=")
                os.environ.setdefault(_key.strip(), _val.strip())

from aiogram import Bot, Dispatcher, BaseMiddleware
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import TelegramObject

import HostDatabase
from HostConfig import HOST_TOKEN, ADMINS
from HostHandlers import HostRouter
from SpamWorker import spam_worker
from SHOP.config import _current_admins
from SHOP.database import _current_schema

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")

logger = logging.getLogger(__name__)

# ─── Реестр магазинов: token → (schema, owner_id) ───
_shop_registry: dict[str, tuple[str, int]] = {}

# ─── Задачи polling для каждого магазина ───
_shop_tasks: dict[str, asyncio.Task] = {}

# Единый Dispatcher для всех shop-ботов
shop_dp: Dispatcher | None = None


class UnifiedShopMiddleware(BaseMiddleware):
    """
    ИСПРАВЛЕНО: Зарегистрирован как OUTER MIDDLEWARE на update-уровне
    (shop_dp.update.outer_middleware), чтобы гарантированно устанавливать
    _current_schema и _current_admins ДО любой обработки сообщений.

    Прежний вариант (inner middleware на message/callback_query) мог не работать
    из-за особенностей порядка вызова middleware в aiogram v3.
    """
    async def __call__(self, handler, event: TelegramObject, data: dict):
        bot: Bot = data.get("bot")
        if bot and bot.token in _shop_registry:
            schema, owner_id = _shop_registry[bot.token]
            _current_schema.set(schema)
            _current_admins.set([owner_id] + list(ADMINS))
            logger.debug(f"Middleware: schema={schema}, owner={owner_id}, bot={bot.token[:20]}...")
        return await handler(event, data)


def validate_config():
    errors = []
    if not HOST_TOKEN:
        errors.append("HOST_TOKEN не задан")
    elif ":" not in HOST_TOKEN or len(HOST_TOKEN) < 20:
        errors.append(f"HOST_TOKEN выглядит неверно: '{HOST_TOKEN[:30]}'")
    if not os.getenv("DB_NAME", ""):
        errors.append("DB_NAME не задан")
    if not os.getenv("DB_PASSWORD", ""):
        errors.append("DB_PASSWORD не задан")
    if not ADMINS:
        errors.append("ADMINS пустой — задайте ADMINS=ваш_telegram_id в .env")
    if errors:
        print("\n" + "=" * 60)
        print("🚫 ОШИБКА КОНФИГУРАЦИИ — бот не может запуститься!\n")
        for e in errors:
            print(f"  ❌ {e}")
        print("\n💡 Запустите: python setup.py")
        print("   Или создайте .env по образцу .env.example")
        print("=" * 60 + "\n")
        sys.exit(1)


async def start_shop_bot(token: str, owner_id: int, schema: str,
                         bot: Bot | None = None):
    """
    Запускает polling для одного магазина как asyncio-задачу.

    ИСПРАВЛЕНО:
    1. ContextVar устанавливается в начале _poll() таска (не только в middleware)
    2. Middleware теперь outer (update-уровень) вместо inner (message/callback_query)
    3. Добавлено exc_info=True в логах для полного трейсбека
    """
    global shop_dp
    if schema in _shop_tasks and not _shop_tasks[schema].done():
        logger.info(f"Магазин {schema} уже запущен, пропускаем")
        return

    # Инициализируем схему в БД (создаём таблицы при первом запуске)
    from SHOP.database import create_pool as shop_setup
    _current_schema.set(schema)
    try:
        await shop_setup(schema)
    except Exception as e:
        logger.error(f"Ошибка инициализации схемы {schema}: {e}", exc_info=True)
        return

    if bot is None:
        try:
            bot = Bot(token=token)
        except Exception as e:
            logger.error(f"Неверный токен магазина {schema}: {e}", exc_info=True)
            return

    _shop_registry[token] = (schema, owner_id)

    async def _poll():
        # ИСПРАВЛЕНИЕ: Устанавливаем ContextVar в самом начале задачи.
        # Каждый _poll() таск обслуживает ОДИН магазин с ОДНОЙ схемой.
        # Это гарантирует корректную работу даже если middleware по какой-то
        # причине не сработал (например, при редких edge-case в aiogram).
        _current_schema.set(schema)
        _current_admins.set([owner_id] + list(ADMINS))

        # Сбрасываем webhook (иначе get_updates вернёт ошибку 409)
        try:
            await bot.delete_webhook(drop_pending_updates=False)
        except Exception as e:
            logger.warning(f"delete_webhook {schema}: {e}")

        logger.info(f"Запущен магазин {schema} (owner={owner_id}, token=...{token[-10:]})")
        offset: int | None = None
        allowed_updates = ["message", "callback_query", "my_chat_member"]

        try:
            while True:
                # Переустанавливаем ContextVar перед каждым циклом опроса
                # (защита от случайного изменения в рамках задачи)
                _current_schema.set(schema)
                _current_admins.set([owner_id] + list(ADMINS))

                try:
                    updates = await bot.get_updates(
                        offset=offset,
                        timeout=30,
                        allowed_updates=allowed_updates)
                except asyncio.CancelledError:
                    return
                except Exception as e:
                    logger.error(f"get_updates {schema}: {e}")
                    await asyncio.sleep(5)
                    continue

                for update in updates:
                    offset = update.update_id + 1
                    # Переустанавливаем ContextVar перед каждым апдейтом
                    _current_schema.set(schema)
                    _current_admins.set([owner_id] + list(ADMINS))
                    try:
                        if shop_dp is None:
                            logger.error(f"shop_dp is None при обработке {schema}!")
                            continue
                        await shop_dp.feed_update(bot, update)
                    except asyncio.CancelledError:
                        return
                    except Exception as e:
                        logger.error(
                            f"feed_update {schema} update_id={update.update_id}: {e}",
                            exc_info=True)
        finally:
            try:
                await bot.session.close()
            except Exception:
                pass
            _shop_registry.pop(token, None)
            _shop_tasks.pop(schema, None)
            logger.info(f"Магазин {schema} остановлен")

    task = asyncio.create_task(_poll(), name=f"shop:{schema}")
    _shop_tasks[schema] = task
    logger.info(f"Создана polling-задача для магазина {schema}")


async def stop_shop_bot(schema: str):
    """Останавливает polling-задачу магазина."""
    task = _shop_tasks.pop(schema, None)
    if task and not task.done():
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


async def start_existing_shops():
    """При запуске поднимаем все сохранённые магазины."""
    try:
        rows = await HostDatabase.pool.fetch(
            "SELECT bot_token, owner_id, schema_name FROM shops")
    except Exception as e:
        logger.error(f"Не удалось загрузить список магазинов: {e}", exc_info=True)
        return
    for shop in rows:
        try:
            await start_shop_bot(
                token=shop["bot_token"],
                owner_id=shop["owner_id"],
                schema=shop["schema_name"])
        except Exception as e:
            logger.error(f"Ошибка запуска магазина {shop['schema_name']}: {e}", exc_info=True)
    logger.info(f"Поднято магазинов: {len(rows)}")


async def main():
    global shop_dp

    validate_config()

    try:
        await HostDatabase.create_pool()
    except Exception as e:
        print("\n" + "=" * 60)
        print(f"🚫 Не удалось подключиться к PostgreSQL:\n   {e}\n")
        print("💡 Проверьте PostgreSQL и параметры в .env")
        print("=" * 60 + "\n")
        sys.exit(1)

    # Обновляем список ADMINS из БД при старте
    from HostConfig import ADMINS as _admins
    db_admins = await HostDatabase.get_all_admins()
    for a in db_admins:
        if a not in _admins:
            _admins.append(a)

    # ─── Хост-бот ───
    try:
        host_bot = Bot(token=HOST_TOKEN)
    except Exception as e:
        print(f"\n🚫 Неверный токен бота: {e}\n")
        sys.exit(1)

    host_dp = Dispatcher(storage=MemoryStorage())
    host_dp.include_router(HostRouter)

    # ─── Shop Dispatcher (один на все магазины) ───
    from SHOP.handlers import router as shop_router
    shop_dp = Dispatcher(storage=MemoryStorage())

    # ИСПРАВЛЕНИЕ: Используем outer_middleware на уровне update-обсервера.
    # Это гарантирует что UnifiedShopMiddleware выполнится ДО любой маршрутизации
    # и для ВСЕХ типов обновлений (message, callback_query и т.д.)
    # Прежний вариант:
    #   shop_dp.message.middleware(UnifiedShopMiddleware())      # НЕПРАВИЛЬНО
    #   shop_dp.callback_query.middleware(UnifiedShopMiddleware()) # НЕПРАВИЛЬНО
    shop_dp.update.outer_middleware(UnifiedShopMiddleware())

    shop_dp.include_router(shop_router)

    # Запускаем существующие магазины
    asyncio.create_task(start_existing_shops())
    asyncio.create_task(spam_worker())

    logger.info(f"Хост-бот запущен. Admins: {ADMINS}")

    try:
        await host_dp.start_polling(host_bot, handle_signals=True)
    finally:
        # Останавливаем все shop-задачи
        for task in list(_shop_tasks.values()):
            task.cancel()
        if _shop_tasks:
            await asyncio.gather(*_shop_tasks.values(), return_exceptions=True)
        await host_bot.session.close()
        logger.info("Закрываем пул базы данных...")
        await HostDatabase.close_pool()


if __name__ == "__main__":
    asyncio.run(main())
