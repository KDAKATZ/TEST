"""
SHOP/main.py
Этот файл оставлен для автономного запуска (отладка).
В продакшене магазины запускаются из HostMain.py через asyncio-задачи.
"""
import os
import sys

# Загружаем .env из родительской директории
_env_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env")
if os.path.exists(_env_path):
    with open(_env_path) as _f:
        for _line in _f:
            _line = _line.strip()
            if _line and not _line.startswith("#") and "=" in _line:
                _key, _, _val = _line.partition("=")
                os.environ.setdefault(_key.strip(), _val.strip())

from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage
import asyncio
import logging

logging.basicConfig(level=logging.INFO)


async def main():
    if len(sys.argv) < 4:
        print("Usage: python SHOP/main.py <token> <owner_id> <schema>")
        sys.exit(1)

    token = sys.argv[1]
    owner_id = int(sys.argv[2])
    schema = sys.argv[3]

    # Импорт после загрузки .env
    from SHOP.handlers import router
    from SHOP.database import create_pool, close_pool
    from SHOP.config import _current_admins

    _current_admins.set([owner_id])
    await create_pool(schema=schema)

    storage = MemoryStorage()
    dp = Dispatcher(storage=storage)
    bot = Bot(token=token)
    dp.include_router(router)

    try:
        logging.info(f"Запуск магазина (standalone) для администратора {owner_id}")
        await dp.start_polling(bot)
    finally:
        logging.info("Завершение работы магазина...")
        await close_pool()


if __name__ == "__main__":
    asyncio.run(main())
