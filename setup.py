#!/usr/bin/env python3
"""
Скрипт установки и настройки Telegram Bot Shop System
Запуск: python setup.py
"""

import os
import re
import sys


def print_banner():
    print("\n" + "=" * 60)
    print("   🤖 TELEGRAM BOT SHOP SYSTEM — УСТАНОВКА")
    print("=" * 60 + "\n")


def ask(prompt: str, default: str = "") -> str:
    if default:
        val = input(f"{prompt} [{default}]: ").strip()
        return val if val else default
    else:
        while True:
            val = input(f"{prompt}: ").strip()
            if val:
                return val
            print("  ❌ Поле не может быть пустым. Попробуйте снова.")


def ask_optional(prompt: str, default: str = "") -> str:
    val = input(f"{prompt} [{default}]: ").strip()
    return val if val else default


def validate_token(token: str) -> bool:
    pattern = r"^\d+:[A-Za-z0-9_-]{35,}$"
    return bool(re.match(pattern, token))


def validate_admin_id(admin_id: str) -> bool:
    return admin_id.isdigit() and int(admin_id) > 0


def create_env_file(token: str, admin_id: str, crypto_token: str,
                    db_user: str, db_password: str, db_name: str, db_host: str):
    """Создаёт .env файл — единственный источник конфигурации"""
    content = f"""# Конфигурация Telegram Bot Shop System
# Создан автоматически setup.py — не удаляйте этот файл!

HOST_TOKEN={token}
ADMINS={admin_id}
CRYPTO_TOKEN={crypto_token}

DB_USER={db_user}
DB_PASSWORD={db_password}
DB_NAME={db_name}
DB_HOST={db_host}
"""
    with open(".env", "w", encoding="utf-8") as f:
        f.write(content)
    print("  ✅ .env создан")


def main():
    print_banner()

    # ─── 1. Токен хост-бота ───
    print("📌 ШАГ 1: Токен хост-бота")
    print("   Получите токен у @BotFather командой /newbot или /mybots\n")

    while True:
        token = ask("   Введите HOST_TOKEN")
        if validate_token(token):
            break
        print("  ❌ Неверный формат токена. Токен выглядит как: 1234567890:ABCdef...")

    # ─── 2. Admin ID ───
    print("\n📌 ШАГ 2: Telegram ID главного администратора")
    print("   Узнайте свой ID у бота @userinfobot или @getmyid_bot\n")

    while True:
        admin_id = ask("   Введите Admin ID")
        if validate_admin_id(admin_id):
            break
        print("  ❌ ID должен быть числом. Например: 123456789")

    # ─── 3. CryptoBot токен ───
    print("\n📌 ШАГ 3: Токен CryptoBot (для приёма платежей)")
    print("   Получите токен у @CryptoBot → My Apps → Create App")
    print("   (Нажмите Enter чтобы пропустить)\n")
    crypto_token = ask_optional("   Введите CRYPTO_TOKEN", "")

    # ─── 4. База данных ───
    print("\n📌 ШАГ 4: Настройка базы данных PostgreSQL\n")
    db_user = ask("   Пользователь БД", "postgres")
    db_password = ask("   Пароль БД")
    db_name = ask("   Название БД")
    db_host = ask("   Хост БД", "localhost")

    # ─── Применяем настройки ───
    print("\n⚙️  Создаю .env файл...\n")

    try:
        create_env_file(token, admin_id, crypto_token,
                        db_user, db_password, db_name, db_host)
    except Exception as e:
        print(f"\n❌ Ошибка при создании .env: {e}")
        sys.exit(1)

    # ─── Итог ───
    print("\n" + "=" * 60)
    print("✅ НАСТРОЙКА ЗАВЕРШЕНА УСПЕШНО!")
    print("=" * 60)
    print(f"\n  🤖 Токен бота: {token[:20]}...")
    print(f"  👑 Admin ID:   {admin_id}")
    print(f"  🗄  База данных: {db_name}@{db_host}")
    print(f"\n📋 Следующие шаги:")
    print("  1. Убедитесь что PostgreSQL запущен и БД создана:")
    print(f"     psql -U {db_user} -c \"CREATE DATABASE {db_name};\"")
    print("  2. Установите зависимости: pip install -r requirements.txt")
    print("  3. Запустите бота: python HostMain.py")
    print("\n⚠️  .env содержит ваши настройки — не удаляйте его!")
    print("=" * 60 + "\n")


if __name__ == "__main__":
    main()
