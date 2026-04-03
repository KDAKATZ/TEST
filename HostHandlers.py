import os
import asyncio
import tempfile
import logging

from aiogram import Router, Bot, F, types
from aiogram.types import Message, CallbackQuery, FSInputFile
from aiogram.filters import CommandStart, Command
from aiogram.fsm.context import FSMContext
from aiogram.filters.state import StateFilter

import HostKeyboards as kb
import HostDatabase as db
from SHOP import database as shop_db
from HostStates import CreateShop, Spam, AdminCommission
from HostConfig import ADMINS
from SpamWorker import spam_queue

logger = logging.getLogger(__name__)
SHOPS_PER_PAGE = 10
HostRouter = Router()


@HostRouter.callback_query(F.data.startswith("admin_set_commission:"))
async def admin_set_commission(callback: CallbackQuery, state: FSMContext):
    if callback.from_user.id not in ADMINS:
        await callback.answer("🚫 Нет доступа", show_alert=True)
        return
    schema_name = callback.data.split(":", 1)[1]
    await state.update_data(schema_name=schema_name)
    await callback.message.answer("Введите новый процент комиссии для магазина:")
    await state.set_state(AdminCommission.waiting_for_percent)


@HostRouter.message(StateFilter(AdminCommission.waiting_for_percent))
async def process_commission(message: Message, state: FSMContext):
    if message.from_user.id not in ADMINS:
        await message.answer("🚫 Нет доступа")
        await state.clear()
        return

    try:
        percent = int(message.text)
        if not 0 <= percent <= 100:
            raise ValueError
    except ValueError:
        await message.answer("❌ Введите число от 0 до 100")
        return

    data = await state.get_data()
    schema_name = data.get("schema_name")
    if not schema_name:
        await message.answer("❌ Ошибка: не найден магазин")
        await state.clear()
        return

    await db.pool.execute(
        "UPDATE shops SET commission_percent=$1 WHERE schema_name=$2",
        percent, schema_name)

    shop = await db.get_shop_by_schema_name(schema_name)
    await message.answer(f"✅ Комиссия магазина @{shop['bot_username']} обновлена на {percent}%")
    await state.clear()


@HostRouter.message(CommandStart())
async def start(message: Message):
    await db.add_host_user(
        user_id=message.from_user.id,
        username=message.from_user.username)
    await message.answer(
        "👋 Добро пожаловать в Хост-бот\n"
        "Здесь вы можете создать свой Telegram-магазин.",
        reply_markup=kb.main_menu)


@HostRouter.message(F.text == "Создать магазин")
async def create_shop_start(message: Message, state: FSMContext):
    await message.answer("🤖 Отправьте API токен бота из @BotFather")
    await state.set_state(CreateShop.waiting_token)


@HostRouter.message(CreateShop.waiting_token)
async def create_shop_token(message: Message, state: FSMContext):
    token = message.text.strip()
    if await db.shop_exists(token):
        await message.answer("❌ Этот бот уже подключён")
        return
    test_bot = None
    try:
        test_bot = Bot(token=token)
        me = await test_bot.get_me()
    except Exception:
        await message.answer("❌ Неверный API токен")
        await state.clear()
        return
    finally:
        if test_bot:
            await test_bot.session.close()

    schema_name = "s_" + os.urandom(4).hex()
    await db.add_shop(
        owner_id=message.from_user.id,
        token=token,
        username=me.username,
        schema_name=schema_name)

    from HostMain import start_shop_bot
    try:
        await start_shop_bot(token, message.from_user.id, schema_name)
        await message.answer(f"Магазин @{me.username} успешно создан и запущен 🚀")
    except Exception as e:
        await message.answer(f"❌ Не удалось запустить магазин: {e}")
    await state.clear()


@HostRouter.message(F.text == "Мои магазины")
async def my_shops(message: Message):
    shops = await db.get_shops_by_owner(message.from_user.id)
    if not shops:
        await message.answer("У тебя пока нет созданных магазинов")
        return
    await message.answer(
        "🛒 Твои магазины:",
        reply_markup=kb.shops_keyboard(shops))


@HostRouter.callback_query(lambda c: c.data.startswith("shop_info:"))
async def shop_info_callback(callback: CallbackQuery):
    username = callback.data.split(":", 1)[1]
    shop = await db.get_shop_by_username(username)
    if not shop:
        await callback.message.edit_text("❌ Магазин не найден")
        return
    await shop_db.create_pool(shop['schema_name'])
    total_deposits = await shop_db.sum_deposits_all()
    await shop_db.close_pool()
    balance = await db.get_shop_balance(
        schema_name=shop['schema_name'],
        commission_percent=shop['commission_percent'],
        total_deposits=total_deposits)
    text = (
        f"🛒 Магазин: @{shop['bot_username']}\n"
        f"🧬 Номер: <code>{shop['schema_name']}</code>\n"
        f"🔑 API токен: <code>{shop['bot_token']}</code>\n"
        f"💰 Баланс магазина: {balance} ₽\n"
        f"📈 Комиссия хост-бота: {shop['commission_percent']}%\n"
        f"📊 Статистика: здесь можно добавить статистику продаж, заказов и т.д.")
    await callback.message.edit_text(
        text, parse_mode="HTML",
        reply_markup=kb.shop_stats_keyboard(shop['schema_name']))


@HostRouter.callback_query(lambda c: c.data.startswith("delete_shop:"))
async def delete_shop_callback(callback: CallbackQuery):
    schema_name = callback.data.split(":")[1].lstrip("@")
    owner_id = callback.from_user.id
    success = await db.delete_shop(owner_id, schema_name)
    if success:
        from HostMain import stop_shop_bot
        await stop_shop_bot(schema_name)
        await callback.message.edit_text("✅ Магазин успешно удалён")
    else:
        await callback.message.edit_text("❌ Не удалось удалить магазин")


@HostRouter.message(Command("admin"))
async def admin_panel(message: Message):
    if message.from_user.id not in ADMINS:
        return
    host_users = await db.count_host_users()
    shop_users = await db.count_all_shop_users()
    text = (
        "👑 Админ-панель\n\n"
        f"👥 Пользователей хост-бота: {host_users}\n"
        f"🛒 Пользователей во всех магазинах: {shop_users}")
    await message.answer(text, reply_markup=kb.admin_keyboard())


# ─── Управление администраторами ───

@HostRouter.message(Command("addadmin"))
async def cmd_add_admin(message: Message):
    if message.from_user.id not in ADMINS:
        return
    parts = message.text.split()
    if len(parts) < 2 or not parts[1].lstrip("-").isdigit():
        await message.answer("Использование: /addadmin <user_id>")
        return
    user_id = int(parts[1])
    if user_id in ADMINS:
        await message.answer(f"Пользователь {user_id} уже является администратором")
        return
    # Исправлен вызов: передаём username=None и added_by=id вызывающего
    await db.add_admin(user_id, None, message.from_user.id)
    ADMINS.append(user_id)
    await message.answer(f"✅ Пользователь {user_id} добавлен в администраторы")


@HostRouter.message(Command("removeadmin"))
async def cmd_remove_admin(message: Message):
    if message.from_user.id not in ADMINS:
        return
    parts = message.text.split()
    if len(parts) < 2 or not parts[1].lstrip("-").isdigit():
        await message.answer("Использование: /removeadmin <user_id>")
        return
    user_id = int(parts[1])
    if user_id not in ADMINS:
        await message.answer(f"Пользователь {user_id} не является администратором")
        return
    await db.remove_admin(user_id)
    ADMINS.remove(user_id)
    await message.answer(f"✅ Пользователь {user_id} удалён из администраторов")


@HostRouter.message(Command("listadmins"))
async def cmd_list_admins(message: Message):
    if message.from_user.id not in ADMINS:
        return
    if not ADMINS:
        await message.answer("Список администраторов пуст")
        return
    lines = "\n".join(f"• <code>{uid}</code>" for uid in ADMINS)
    await message.answer(f"👑 Администраторы:\n{lines}", parse_mode="HTML")


@HostRouter.callback_query(F.data == "admin_manage_admins")
async def admin_manage_admins_callback(callback: CallbackQuery):
    if callback.from_user.id not in ADMINS:
        await callback.answer("🚫 Нет доступа", show_alert=True)
        return
    lines = "\n".join(f"• <code>{uid}</code>" for uid in ADMINS) if ADMINS else "—"
    await callback.message.answer(
        f"👑 Управление администраторами\n\n"
        f"Текущие администраторы:\n{lines}\n\n"
        f"Команды:\n"
        f"/addadmin &lt;user_id&gt; — добавить\n"
        f"/removeadmin &lt;user_id&gt; — удалить\n"
        f"/listadmins — список",
        parse_mode="HTML")
    await callback.answer()


# ─── Рассылка ───

@HostRouter.callback_query(F.data == "spam_robot")
async def spam_robot_start(callback: CallbackQuery, state: FSMContext):
    if callback.from_user.id not in ADMINS:
        await callback.answer("🚫 Нет доступа", show_alert=True)
        return
    await callback.message.answer(
        "Отправь сообщение для рассылки пользователям хост-бота.")
    await state.set_state(Spam.waiting_robot_message)


@HostRouter.message(Spam.waiting_robot_message)
async def spam_robot_process(message: Message, state: FSMContext):
    await state.clear()
    users = await db.pool.fetch("SELECT user_id FROM host_users")
    total = len(users)
    sent = 0
    await message.answer(f"🚀 Начинаю рассылку {total} пользователям...")
    for row in users:
        try:
            await message.copy_to(row["user_id"])
            sent += 1
            await asyncio.sleep(0.3)
        except Exception as e:
            logger.warning(f"ROBOT {row['user_id']}: {e}")
    await message.answer(
        f"✅ Рассылка ROBOT завершена\n"
        f"📬 Отправлено: {sent} / {total}")


@HostRouter.callback_query(F.data == "spam_shops")
async def spam_shops_start(callback: CallbackQuery, state: FSMContext):
    if callback.from_user.id not in ADMINS:
        await callback.answer("❌ Нет доступа", show_alert=True)
        return
    await callback.message.answer(
        "Отправь сообщение для рассылки пользователям ВСЕХ магазинов.")
    await state.set_state(Spam.waiting_shops_message)


@HostRouter.message(Spam.waiting_shops_message)
async def spam_shops_process(message: types.Message, state: FSMContext):
    await state.clear()
    shops = await db.pool.fetch("SELECT bot_token, schema_name FROM shops")
    total_sent = 0
    await message.answer(f"🚀 Начинаю рассылку по {len(shops)} магазинам...")
    caption = message.html_text or message.text or message.caption or ""
    media_path = None
    media_type = None
    try:
        if message.photo:
            file_id = message.photo[-1].file_id
            media_path = tempfile.NamedTemporaryFile(delete=False, suffix=".jpg").name
            await message.bot.download(file_id, destination=media_path)
            media_type = "photo"
        elif message.video:
            file_id = message.video.file_id
            media_path = tempfile.NamedTemporaryFile(delete=False, suffix=".mp4").name
            await message.bot.download(file_id, destination=media_path)
            media_type = "video"
        elif message.document:
            ext = os.path.splitext(message.document.file_name)[1] if message.document.file_name else ".bin"
            file_id = message.document.file_id
            media_path = tempfile.NamedTemporaryFile(delete=False, suffix=ext).name
            await message.bot.download(file_id, destination=media_path)
            media_type = "document"
        elif message.audio:
            file_id = message.audio.file_id
            media_path = tempfile.NamedTemporaryFile(delete=False, suffix=".mp3").name
            await message.bot.download(file_id, destination=media_path)
            media_type = "audio"
        elif message.voice:
            file_id = message.voice.file_id
            media_path = tempfile.NamedTemporaryFile(delete=False, suffix=".ogg").name
            await message.bot.download(file_id, destination=media_path)
            media_type = "voice"
    except Exception as e:
        await message.answer(f"❌ Не удалось скачать медиа: {e}")

    async def send_from_shop(shop_token: str, schema_name: str):
        nonlocal total_sent
        bot = Bot(token=shop_token)
        try:
            await shop_db.create_pool(schema_name)
            users = await shop_db.pool.fetch("SELECT user_id FROM users")
            for row in users:
                try:
                    if media_path and media_type:
                        file = FSInputFile(media_path)
                        if media_type == "photo":
                            await bot.send_photo(chat_id=row["user_id"], photo=file, caption=caption, parse_mode="HTML")
                        elif media_type == "video":
                            await bot.send_video(chat_id=row["user_id"], video=file, caption=caption, parse_mode="HTML")
                        elif media_type == "document":
                            await bot.send_document(chat_id=row["user_id"], document=file, caption=caption, parse_mode="HTML")
                        elif media_type == "audio":
                            await bot.send_audio(chat_id=row["user_id"], audio=file, caption=caption, parse_mode="HTML")
                        elif media_type == "voice":
                            await bot.send_voice(chat_id=row["user_id"], voice=file, caption=caption, parse_mode="HTML")
                    else:
                        await bot.send_message(chat_id=row["user_id"], text=caption, parse_mode="HTML")
                    total_sent += 1
                    await asyncio.sleep(0.1)
                except Exception as e:
                    logger.warning(f"SHOP {schema_name} -> {row['user_id']}: {e}")
        finally:
            await shop_db.close_pool()
            await bot.session.close()

    for shop in shops:
        shop_token = shop["bot_token"]
        schema_name = shop["schema_name"]

        async def task(st=shop_token, sn=schema_name):
            await send_from_shop(st, sn)
        await spam_queue.put(task)

    await spam_queue.join()
    if media_path and os.path.exists(media_path):
        os.remove(media_path)
    await message.answer(
        f"✅ Рассылка SHOPS завершена\n"
        f"Всего сообщений отправлено: {total_sent}")


# ─── Вывод баланса ───

@HostRouter.callback_query(F.data.startswith("withdraw:"))
async def withdraw_shop_balance(callback: CallbackQuery, state: FSMContext):
    schema_name = callback.data.split("withdraw:", 1)[1]
    shop = await db.get_shop_by_schema_name(schema_name)
    if not shop:
        await callback.answer("❌ Магазин не найден", show_alert=True)
        return
    await shop_db.create_pool(shop['schema_name'])
    total_deposits = await shop_db.sum_deposits_all()
    await shop_db.close_pool()
    balance = await db.get_shop_balance(
        schema_name=shop['schema_name'],
        commission_percent=shop['commission_percent'],
        total_deposits=total_deposits)
    if balance < 10:
        await callback.answer("❌ Минимальный вывод — 10₽", show_alert=True)
        return
    withdraw_id = await db.add_withdrawal(schema_name, balance, status='reserved')
    await state.update_data(withdraw_id=withdraw_id)
    owner_row = await db.pool.fetchrow(
        "SELECT username FROM host_users WHERE user_id=$1", shop['owner_id'])
    owner_username = (
        f"@{owner_row['username']}"
        if owner_row and owner_row.get("username")
        else str(shop['owner_id']))
    for admin_id in ADMINS:
        await callback.bot.send_message(
            admin_id,
            (
                f"💸 Запрос на вывод\n"
                f"👤 Владелец: {owner_username}\n"
                f"🏪 Магазин: @{shop['bot_username']}\n"
                f"🧬 Схема: <code>{schema_name}</code>\n"
                f"💰 Сумма: {balance} ₽\n"
                f"ID заявки: <code>{withdraw_id}</code>"
            ),
            parse_mode="HTML",
            reply_markup=kb.withdraw_pay_keyboard(withdraw_id))
    await callback.answer("Запрос на вывод отправлен админу. Сумма зарезервирована.")


@HostRouter.callback_query(F.data.startswith("paywithdraw:"))
async def pay_withdraw(callback: CallbackQuery, state: FSMContext):
    withdraw_id = int(callback.data.split("paywithdraw:", 1)[1])
    withdrawal = await db.get_withdrawal(withdraw_id)
    if not withdrawal:
        await callback.answer("❌ Заявка не найдена", show_alert=True)
        return
    await callback.message.answer(
        f"Пришлите ссылку владельцу для выплаты "
        f"(сумма {withdrawal['amount']} ₽, магазин {withdrawal['schema_name']})")
    await state.update_data(withdraw_id=withdraw_id)
    await state.set_state("waiting_pay_link")


@HostRouter.message(F.text, F.chat.id.in_(ADMINS))
async def send_pay_link(message: Message, state: FSMContext):
    data = await state.get_data()
    withdraw_id = data.get("withdraw_id")
    if not withdraw_id:
        return
    withdrawal = await db.get_withdrawal(withdraw_id)
    if not withdrawal:
        await message.answer("❌ Заявка не найдена")
        await state.clear()
        return
    schema_name = withdrawal["schema_name"]
    amount = withdrawal["amount"]
    await db.complete_withdrawal(withdraw_id, admin_id=message.from_user.id, pay_link=message.text)
    shop = await db.get_shop_by_schema_name(schema_name)
    if shop:
        try:
            await message.bot.send_message(
                chat_id=shop['owner_id'],
                text=(
                    f"💰 Выплата по магазину @{shop['bot_username']}\n"
                    f"Сумма: {amount} ₽\n"
                    f"Ссылка/чек: {message.text}"))
        except Exception as e:
            logger.warning(f"Не удалось отправить ссылку владельцу {shop['owner_id']}: {e}")
    await message.answer("✅ Ссылка отправлена владельцу и заявка помечена как выполненная.")
    await state.clear()


# ─── Админ-панель: все магазины ───

@HostRouter.callback_query(F.data.startswith("admin_all_shops"))
async def admin_all_shops(callback: CallbackQuery):
    if callback.from_user.id not in ADMINS:
        await callback.answer("🚫 Нет доступа", show_alert=True)
        return
    page = 1
    if ":" in callback.data:
        page = int(callback.data.split(":")[1])
    shops = await db.pool.fetch("""
        SELECT bot_username, schema_name
        FROM shops
        ORDER BY created_at DESC""")
    if not shops:
        await callback.message.edit_text("❌ Магазинов пока нет")
        return
    total_pages = (len(shops) - 1) // SHOPS_PER_PAGE + 1
    start = (page - 1) * SHOPS_PER_PAGE
    shops_slice = shops[start:start + SHOPS_PER_PAGE]
    await callback.message.edit_text(
        f"📦 Все магазины\nСтраница {page}/{total_pages}",
        reply_markup=kb.admin_shops_keyboard(shops_slice, page, total_pages))


@HostRouter.callback_query(F.data.startswith("admin_shop:"))
async def admin_shop_info(callback: CallbackQuery):
    if callback.from_user.id not in ADMINS:
        await callback.answer("🚫 Нет доступа", show_alert=True)
        return
    schema_name = callback.data.split(":")[1]
    shop = await db.get_shop_by_schema_name(schema_name)
    if not shop:
        await callback.message.edit_text("❌ Магазин не найден")
        return
    owner = await db.pool.fetchrow(
        "SELECT username FROM host_users WHERE user_id=$1", shop["owner_id"])
    owner_display = f"@{owner['username']}" if owner and owner["username"] else "без username"

    await shop_db.create_pool(schema_name)
    users_count = await shop_db.pool.fetchval("SELECT COUNT(*) FROM users")
    total_deposits = await shop_db.sum_deposits_all()
    await shop_db.close_pool()

    balance = await db.get_shop_balance(
        schema_name=schema_name,
        commission_percent=shop["commission_percent"],
        total_deposits=total_deposits)
    text = (
        f"🏪 Магазин: @{shop['bot_username']}\n"
        f"🧬 Схема: <code>{schema_name}</code>\n"
        f"👤 Владелец: {owner_display} (<code>{shop['owner_id']}</code>)\n"
        f"👥 Пользователей: {users_count}\n"
        f"💰 Баланс: {balance} ₽\n"
        f"📊 Комиссия: {shop['commission_percent']}%")
    await callback.message.edit_text(
        text, parse_mode="HTML",
        reply_markup=kb.admin_shop_keyboard(schema_name))


@HostRouter.callback_query(F.data.startswith("admin_delete:"))
async def admin_delete_shop(callback: CallbackQuery):
    if callback.from_user.id not in ADMINS:
        await callback.answer("🚫 Нет доступа", show_alert=True)
        return
    schema_name = callback.data.split(":")[1]
    shop = await db.get_shop_by_schema_name(schema_name)
    if not shop:
        await callback.answer("❌ Магазин не найден", show_alert=True)
        return
    from HostMain import stop_shop_bot
    await stop_shop_bot(schema_name)
    await db.pool.execute(f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE')
    await db.pool.execute("DELETE FROM shops WHERE schema_name=$1", schema_name)
    await callback.message.edit_text(
        f"🗑 Магазин @{shop['bot_username']} удалён администратором")
