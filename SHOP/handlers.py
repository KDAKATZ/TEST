from aiogram import Router, F, Bot
from aiogram.filters import CommandStart, Command
from aiogram.types import Message, FSInputFile, CallbackQuery, InputMediaPhoto
from aiogram.fsm.context import FSMContext
from SHOP import keyboards as kb
from SHOP import database
import asyncio
import time
import os
from aiocryptopay import AioCryptoPay, Networks
from SHOP.config import CRYPTO_TOKEN, ADMINS
from SHOP.states import PayStates, Spam, Admin

router = Router()
CHECK_COOLDOWN = 5

# ─── CryptoBot клиент ───
# Инициализируется один раз при загрузке модуля.
# Использует официальную библиотеку aiocryptopay вместо прямых HTTP-запросов.
crypto: AioCryptoPay | None = None
if CRYPTO_TOKEN:
    crypto = AioCryptoPay(token=CRYPTO_TOKEN, network=Networks.MAIN_NET)


@router.message(CommandStart())
async def cmd_start(message: Message):
    user_id = message.from_user.id
    username = message.from_user.username
    args = message.text.split()
    referrer_id = int(args[1]) if len(args) > 1 and args[1].isdigit() else None
    user = await database.pool.fetchrow(
        "SELECT user_id FROM users WHERE user_id=$1", user_id)
    if not user:
        await database.pool.execute(
            "INSERT INTO users (user_id, username) VALUES ($1, $2)",
            user_id, username)
        if referrer_id and referrer_id != user_id:
            await database.add_referral(user_id, referrer_id)
    photo_id = await database.get_bot_text("start_photo")
    caption = await database.get_bot_text("start_caption") or "Добро пожаловать!"
    if photo_id:
        await message.answer_photo(
            photo=photo_id,
            caption=caption,
            parse_mode="HTML",
            reply_markup=kb.On1)
    else:
        await message.answer(
            caption,
            parse_mode="HTML",
            reply_markup=kb.On1)
    

@router.message(F.text == "Профиль")
async def profile(message: Message):
    user_id = message.from_user.id
    username = message.from_user.username
    await database.update_username(message.from_user.id, message.from_user.username)
    user = await database.pool.fetchrow(
        "SELECT user_id, username, balance FROM users WHERE user_id=$1", user_id)
    referral_percent = await database.get_user_referral_percent(user_id)
    referral_link = await database.get_referral_link(message.bot, user_id)
    text = (
        f"Ваш профиль\n"
        f"Username: @{user['username']}\n"
        f"Баланс: <b>{user['balance']}</b> ₽\n"
        f"💸 Рефералка: {referral_percent}%\n"
        f"<code>{referral_link}</code>\n"
        "📋 Нажмите ссылку, чтобы скопировать")
    await message.answer(text, parse_mode="HTML", reply_markup=kb.profile)


@router.message(Command("admin"))
async def admin_panel(message: Message):
    if message.from_user.id not in ADMINS:
        await message.answer("🚫 У вас нет доступа к админ-панели")
        return
    user_count = await database.count_users()
    deposits_all = await database.sum_deposits_all()
    deposits_month = await database.sum_deposits_month()
    buyers = await database.count_buyers()
    text = (
        "👑 <b>Админ-панель</b>\n"
        f"👥 Пользователей: <b>{user_count}</b>\n"
        f"💰 Пополнений:\n"
        f"За всё время: <b>{deposits_all}</b>\n"
        f"За месяц: <b>{deposits_month}</b>\n"
        f"🛒 Покупали товары: <b>{buyers}</b> человек")
    await message.answer(text, parse_mode="HTML", reply_markup=kb.admin_menu)


async def start_deposit_common(chat, state: FSMContext):
    await chat.answer("Введите сумму пополнения в рублях:")
    await state.set_state(PayStates.waiting_amount)
@router.message(F.text == "Пополнить Баланс")
async def start_deposit_rkb(message: Message, state: FSMContext):
    await start_deposit_common(message, state)
@router.callback_query(F.data == "Dep")
async def start_deposit_ikb(callback: CallbackQuery, state: FSMContext):
    await start_deposit_common(callback.message, state)
    await callback.answer()


@router.message(PayStates.waiting_amount)
async def get_amount(message: Message, state: FSMContext):
    if not message.text.isdigit() or int(message.text) < 1:
        await message.answer(
            "❌ Сумма должна быть целым числом больше 1.\n"
            "Пополнение отменено.")
        await state.clear()
        return
    amount = int(message.text)
    await state.update_data(amount=amount)

    if not crypto:
        await message.answer("❌ Оплата недоступна: CRYPTO_TOKEN не настроен.")
        await state.clear()
        return

    try:
        invoice = await crypto.create_invoice(
            currency_type="fiat",
            fiat="RUB",
            amount=float(amount),
            description=f"Пополнение {amount}₽",
            payload=str(message.from_user.id),
            accepted_assets=["USDT", "TON"])
    except Exception as e:
        await message.answer(f"❌ Ошибка создания счёта CryptoBot:\n{e}")
        await state.clear()
        return

    invoice_id = invoice.invoice_id
    # Используем bot_invoice_url (правильное поле в aiocryptopay 0.4.x+)
    pay_url = invoice.bot_invoice_url
    await state.update_data(invoice_id=invoice_id)
    await message.answer(
        f"Счёт на <b>{amount}</b> RUB создан!\n\n"
        f"Оплата: {pay_url}",
        parse_mode="HTML",
        reply_markup=kb.kbpay(pay_url))
    await state.set_state(PayStates.waiting_paid)


@router.callback_query(F.data == "checkpay")
async def check_paid(callback: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    last_check = data.get("last_check_ts", 0)
    now = time.time()
    if now - last_check < CHECK_COOLDOWN:
        await callback.answer(
            f"Подождите {CHECK_COOLDOWN} сек..",
            show_alert=False)
        return
    await state.update_data(last_check_ts=now)
    invoice_id = data.get("invoice_id")
    if not invoice_id:
        await callback.answer(
            "Не найден связанный счёт. Создайте новый счёт.",
            show_alert=True)
        return

    if not crypto:
        await callback.answer("❌ Оплата недоступна: CRYPTO_TOKEN не настроен.", show_alert=True)
        return

    try:
        result = await crypto.get_invoices(invoice_ids=[invoice_id])
        # get_invoices возвращает List[Invoice] при передаче списка id, или None если не найден
        if result is None:
            inv = None
        elif isinstance(result, list):
            inv = result[0] if result else None
        else:
            # Единичный Invoice (на случай если id передан как int)
            inv = result
    except Exception as e:
        await callback.message.answer(f"❌ Ошибка проверки платежа:\n{e}")
        await callback.answer()
        return

    status = str(inv.status).lower() if inv else ""
    if status == "paid":
        # Для fiat-инвойса: inv.amount = сумма в рублях (то что запросили)
        try:
            paid_amount = int(float(str(inv.amount))) if inv else int(data.get("amount", 0))
        except Exception:
            paid_amount = int(data.get("amount", 0))

        await database.pool.execute(
            "UPDATE users SET balance = balance + $1 WHERE user_id=$2",
            paid_amount,
            callback.from_user.id)
        await database.add_deposit(
            callback.from_user.id,
            paid_amount)
        await callback.message.answer(
            "✅ Платёж подтверждён. Баланс пополнен.")
        await state.clear()
        await callback.answer()
    else:
        await callback.message.answer(
            "⏳ Платёж ещё не оплачен. Попробуйте позже.")
        await callback.answer()


@router.callback_query(F.data == "spam")
async def start_spam(callback: CallbackQuery, state: FSMContext):
    if callback.from_user.id not in ADMINS:
        await callback.answer("🚫 Нет доступа!", show_alert=True)
        return
    await callback.message.answer(
        "📨 Отправь сообщение для рассылки.\n"
        "<b>Можно прикрепить:</b> фото, видео или просто текст.\n"
        "Разметка <b>HTML</b> поддерживается.",
        parse_mode="HTML")
    await state.set_state(Spam.waiting_for_message)
@router.message(Spam.waiting_for_message)
async def process_spam_message(message: Message, state: FSMContext):
    await state.clear()
    users = await database.pool.fetch("SELECT user_id FROM users")
    total = len(users)
    sent = 0
    await message.answer(f"🚀 Начинаю рассылку {total} пользователям...")

    for user in users:
        user_id = user["user_id"]
        try:
            # Копируем любое сообщение напрямую
            await message.copy_to(chat_id=user_id)
            sent += 1
            await asyncio.sleep(0.05)
        except Exception as e:
            print(f"❌ Ошибка при отправке пользователю {user_id}: {e}")

    await message.answer(
        f"✅ Рассылка завершена!\n📬 Отправлено: <b>{sent}</b> из <b>{total}</b>",
        parse_mode="HTML"
    )

@router.callback_query(F.data == "Category")
async def admin_add_category(callback: CallbackQuery, state: FSMContext):
    if callback.from_user.id not in ADMINS:
        await callback.answer("🚫 Нет доступа", show_alert=True)
        return
    await callback.message.answer("Введите название категории:")
    await state.set_state(Admin.waiting_name)
    await callback.answer()
@router.message(Admin.waiting_name)
async def admin_save_category(message: Message, state: FSMContext):
    if message.from_user.id not in ADMINS:
        return
    name = message.text.strip()
    if len(name) < 1:
        await message.answer("❌ Название слишком короткое")
        return
    if await database.category_exists(name):
        await message.answer("❌ Такая категория уже существует")
        await state.clear()
        return
    await database.add_category(name)
    await message.answer(
        f"✅ Категория «<b>{name}</b>» добавлена",
        parse_mode="HTML")
    await state.clear()
@router.message(F.text == "Каталог")
async def show_catalog(message: Message):
    categories = await database.get_category_names()
    if not categories:
        await message.answer("📭 Каталог пуст")
        return
    kb_inline = kb.keyboardSortirovka(
        buttons=categories,
        callback_prefix="cat_")
    await message.answer(
        "📦 Выберите категорию:",
        reply_markup=kb_inline)
@router.callback_query(F.data.startswith("cat_"))
async def open_category(callback: CallbackQuery, state: FSMContext):
    index = int(callback.data.replace("cat_", "", 1))
    categories = await database.get_category_names()
    if index < 0 or index >= len(categories):
        await callback.answer("❌ Категория не найдена", show_alert=True)
        return
    category_name = categories[index]
    await state.update_data(category=category_name)
    products = await database.get_products_by_category(category_name)
    if not products:
        await callback.message.answer(
            f"📂 Категория: <b>{category_name}</b>\n📭 В этой категории пока нет товаров",
            parse_mode="HTML")
        await callback.answer()
        return
    product_names = [product["name"] for product in products]
    kb_inline = kb.keyboardSortirovka(
        buttons=product_names,
        callback_prefix="prod_")
    await callback.message.answer(
        f"📂 Категория: <b>{category_name}</b>\nВыберите товар:",
        parse_mode="HTML",
        reply_markup=kb_inline)
    await callback.answer()


@router.callback_query(F.data == "DelCategory")
async def admin_delete_category_menu(callback: CallbackQuery):
    if callback.from_user.id not in ADMINS:
        await callback.answer("🚫 Нет доступа", show_alert=True)
        return
    categories = await database.get_category_names()
    if not categories:
        await callback.message.answer("📭 Категорий нет")
        await callback.answer()
        return
    kb_inline = kb.keyboardSortirovka(
        buttons=categories,
        callback_prefix="delcat_")
    await callback.message.answer(
        "🗑 Выберите категорию для удаления:",
        reply_markup=kb_inline)
    await callback.answer()
@router.callback_query(F.data.startswith("delcat_"))
async def admin_delete_category(callback: CallbackQuery):
    index = int(callback.data.replace("delcat_", "", 1))
    categories = await database.get_category_names()
    if index < 0 or index >= len(categories):
        await callback.answer("❌ Категория не найдена", show_alert=True)
        return
    category_name = categories[index]
    await database.delete_category_with_products(category_name)
    await callback.message.answer(
        f"🗑 Категория «<b>{category_name}</b>» удалена",
        parse_mode="HTML")
    await callback.answer()


@router.callback_query(F.data == "Create")
async def admin_create_product(callback: CallbackQuery, state: FSMContext):
    if callback.from_user.id not in ADMINS:
        await callback.answer("🚫 Нет доступа", show_alert=True)
        return
    categories = await database.get_category_names()
    if not categories:
        await callback.message.answer("❌ Сначала создайте категорию")
        await callback.answer()
        return
    kb_inline = kb.keyboardSortirovka(
        buttons=categories,
        callback_prefix="prodcat_")
    await callback.message.answer(
        "📦 Выберите категорию для товара:",
        reply_markup=kb_inline)
    await state.set_state(Admin.choose_category)
    await callback.answer()
@router.callback_query(Admin.choose_category, F.data.startswith("prodcat_"))
async def admin_product_choose_category(callback: CallbackQuery, state: FSMContext):
    index = int(callback.data.replace("prodcat_", "", 1))
    categories = await database.get_category_names()
    if index < 0 or index >= len(categories):
        await callback.answer("❌ Категория не найдена", show_alert=True)
        return
    category_name = categories[index]
    await state.update_data(category=category_name)
    await state.set_state(Admin.waiting_name_T)
    await callback.message.answer(
        f"✏️ Введите название товара для категории <b>{category_name}</b>:",
        parse_mode="HTML")
    await callback.answer()
@router.message(Admin.waiting_name_T)
async def admin_product_name(message: Message, state: FSMContext):
    name = message.text.strip()
    if len(name) < 1:
        await message.answer("❌ Слишком короткое название")
        return
    data = await state.get_data()
    category = data.get("category")
    try:
        await database.add_product(category=category, name=name) 
    except Exception:
        await message.answer("❌ Такой товар уже существует")
        await state.clear()
        return
    await message.answer(
        f"✅ Товар «<b>{name}</b>» добавлен в категорию <b>{category}</b>.\n💰 Цена пока не установлена",
        parse_mode="HTML")
    await state.clear()


@router.callback_query(F.data == "DelT")
async def admin_delete_product(callback: CallbackQuery, state: FSMContext):
    if callback.from_user.id not in ADMINS:
        await callback.answer("🚫 Нет доступа", show_alert=True)
        return
    categories = await database.get_category_names()
    if not categories:
        await callback.message.answer("❌ Нет категорий")
        await callback.answer()
        return
    kb_inline = kb.keyboardSortirovka(
        buttons=categories,
        callback_prefix="delprodcat_")
    await callback.message.answer(
        "📂 Выберите категорию, из которой хотите удалить товар:",
        reply_markup=kb_inline)
    await state.set_state(Admin.choose_category_P)
    await callback.answer()
@router.callback_query(Admin.choose_category_P, F.data.startswith("delprodcat_"))
async def admin_delete_choose_category(callback: CallbackQuery, state: FSMContext):
    index = int(callback.data.replace("delprodcat_", "", 1))
    categories = await database.get_category_names()
    if index < 0 or index >= len(categories):
        await callback.answer("❌ Категория не найдена", show_alert=True)
        return
    category_name = categories[index]
    await state.update_data(category=category_name)
    products = await database.get_products_by_category(category_name)
    if not products:
        await callback.message.answer("📭 В этой категории нет товаров")
        await state.clear()
        return
    product_names = [prod['name'] for prod in products]
    kb_inline = kb.keyboard_for_products(product_names, category_name)
    await callback.message.answer(
        f"🗑 Выберите товар для удаления из категории <b>{category_name}</b>:",
        parse_mode="HTML",
        reply_markup=kb_inline)
    await state.set_state(Admin.choose_product)
    await callback.answer()
@router.callback_query(Admin.choose_product, F.data.startswith("delprod:"))
async def admin_delete_choose_product(callback: CallbackQuery, state: FSMContext):
    try:
        _, category_name, product_name = callback.data.split(":", 2)
    except ValueError:
        await callback.answer("❌ Ошибка при выборе товара", show_alert=True)
        return
    await database.delete_product(category_name, product_name)
    await callback.message.answer(
        f"✅ Товар «<b>{product_name}</b>» удалён из категории <b>{category_name}</b>",
        parse_mode="HTML")
    await state.clear()
    await callback.answer()


@router.callback_query(F.data == "Redact")
async def admin_edit_product_start(callback: CallbackQuery, state: FSMContext):
    if callback.from_user.id not in ADMINS:
        await callback.answer("🚫 Нет доступа", show_alert=True)
        return
    categories = await database.get_category_names()
    if not categories:
        await callback.message.answer("❌ Нет категорий")
        return
    kb_inline = kb.keyboardSortirovka(
        buttons=categories,
        callback_prefix="editcat_")
    await callback.message.answer(
        "✏️ Выберите категорию:",
        reply_markup=kb_inline)
    await state.set_state(Admin.edit_choose_category)
    await callback.answer()
@router.callback_query(Admin.edit_choose_category, F.data.startswith("editcat_"))
async def admin_edit_choose_category(callback: CallbackQuery, state: FSMContext):
    index = int(callback.data.replace("editcat_", "", 1))
    categories = await database.get_category_names()
    if index >= len(categories):
        await callback.answer("❌ Категория не найдена", show_alert=True)
        return
    category = categories[index]
    await state.update_data(category=category)
    products = await database.get_products_by_category(category)
    if not products:
        await callback.message.answer("📭 В этой категории нет товаров")
        await state.clear()
        return
    product_names = [prod["name"] for prod in products]
    kb_inline = kb.keyboardSortirovka(
        buttons=product_names,
        callback_prefix="editprod_")
    await callback.message.answer(
        f"🛠 Выберите товар из категории <b>{category}</b>:",
        parse_mode="HTML",
        reply_markup=kb_inline)
    await callback.answer()


@router.callback_query(F.data.startswith("editprod_"))
async def admin_open_product(callback: CallbackQuery, state: FSMContext):
    index = int(callback.data.replace("editprod_", "", 1))
    data = await state.get_data()
    category = data.get("category")
    if not category:
        await callback.answer("❌ Категория потеряна", show_alert=True)
        return
    products = await database.get_products_by_category(category)
    if index >= len(products):
        await callback.answer("❌ Товар не найден", show_alert=True)
        return
    product = products[index]
    await state.update_data(product=product["name"])
    await callback.message.answer(
        f"🛠 Редактирование товара <b>{product['name']}</b>\n"
        f"Категория: <b>{category}</b>",
        parse_mode="HTML",
        reply_markup=kb.edit_product_keyboard(category, product["name"]))
    await callback.answer()
@router.callback_query(F.data.startswith("edit_price:"))
async def edit_price_start(callback: CallbackQuery, state: FSMContext):
    _, category, product = callback.data.split(":", 2)
    await state.update_data(category=category, product=product)
    await state.set_state(Admin.edit_price)
    await callback.message.answer("💰 Введите новую цену (число):")
    await callback.answer()
@router.message(Admin.edit_price)
async def edit_price_save(message: Message, state: FSMContext):
    if not message.text.isdigit():
        await message.answer("❌ Цена должна быть числом")
        return
    price = int(message.text)
    data = await state.get_data()
    await database.update_product_price(
        data["category"], data["product"], price)
    await message.answer(
        f"✅ Цена товара <b>{data['product']}</b> обновлена: <b>{price} ₽</b>",
        parse_mode="HTML")
    await state.clear()
@router.callback_query(F.data.startswith("edit_desc:"))
async def edit_desc_start(callback: CallbackQuery, state: FSMContext):
    _, category, product = callback.data.split(":", 2)
    await state.update_data(category=category, product=product)
    await state.set_state(Admin.edit_desc)
    await callback.message.answer("📝 Введите новое описание товара:")
    await callback.answer()
@router.message(Admin.edit_desc)
async def edit_desc_save(message: Message, state: FSMContext):
    text = message.text.strip()
    if not text:
        await message.answer("❌ Описание не может быть пустым")
        return
    data = await state.get_data()
    await database.update_product_description(
        data["category"], data["product"], text)
    await message.answer("✅ Описание обновлено")
    await state.clear()
@router.callback_query(F.data.startswith("edit_img:"))
async def edit_img_start(callback: CallbackQuery, state: FSMContext):
    _, category, product = callback.data.split(":", 2)
    await state.update_data(category=category, product=product)
    await state.set_state(Admin.edit_image)
    await callback.message.answer(
        "🖼 Отправьте фото товара.\n"
        "Можно отправлять несколько — каждое сохранится.")
    await callback.answer()
@router.message(Admin.edit_image, F.photo)
async def edit_img_save(message: Message, state: FSMContext):
    data = await state.get_data()
    file_id = message.photo[-1].file_id
    await database.add_product_image(
        data["category"], data["product"], file_id)
    await message.answer("✅ Фото добавлено.Можете добавить ещё")


@router.callback_query(F.data.startswith("prod_"))
async def show_product(callback: CallbackQuery, state: FSMContext):
    index = int(callback.data.replace("prod_", "", 1))
    data = await state.get_data()
    category = data.get("category")

    if not category:
        await callback.answer("❌ Категория потеряна", show_alert=True)
        return

    products = await database.get_products_by_category(category)

    if index >= len(products):
        await callback.answer("❌ Товар не найден", show_alert=True)
        return

    product = products[index]

    name = product["name"]
    price = product["price"]
    description = product["description"]
    images = product["images"] or []

    items = await database.get_product_items(category, name)
    one_time_count = sum(1 for i in items if i.get("one_time"))
    has_infinite = any(not i.get("one_time") for i in items)

    if has_infinite:
        stock_text = "\n📦 В наличии: N"
    elif one_time_count > 0:
        stock_text = f"\n📦 В наличии: {one_time_count} шт"
    else:
        stock_text = "\n📦 В наличии: Пусто"

    text = (
        f"🛒 <b>{name}</b>\n"
        f"💰 Цена: {price} ₽\n"
        f"📝 {description}"
        f"{stock_text}"
    )

    # 1️⃣ СНАЧАЛА МЕДИА (ЕСЛИ ЕСТЬ)
    if images:
        if len(images) == 1:
            await callback.message.answer_photo(
                photo=images[0]
            )
        else:
            media = [
                InputMediaPhoto(media=file_id)
                for file_id in images
            ]
            await callback.message.answer_media_group(media=media)

    # 2️⃣ ПОТОМ ТЕКСТ + КНОПКА (ВСЕГДА)
    await callback.message.answer(
        text,
        parse_mode="HTML",
        reply_markup=kb.buy_button(category, name)
    )

    await callback.answer()


async def notify_admins(bot: Bot, text: str):
    for admin_id in ADMINS:
        try:
            await bot.send_message(admin_id, text)
        except Exception:
            pass


@router.callback_query(F.data.startswith("buy:"))
async def buy_product(callback: CallbackQuery, bot: Bot):
    _, category, product = callback.data.split(":", 2)
    user_id = callback.from_user.id
    user = await database.get_user(user_id)
    if not user:
        await callback.answer("❌ Пользователь не найден", show_alert=True)
        return
    products = await database.get_products_by_category(category)
    product_data = next((p for p in products if p["name"] == product), None)
    if not product_data:
        await callback.answer("❌ Товар не найден", show_alert=True)
        return
    price = product_data["price"]
    discount = await database.get_user_discount(user_id)
    final_price = price
    if discount > 0:
        final_price = price * (100 - discount) // 100
    if user["balance"] < final_price:
        await callback.answer(
            f"❌ Недостаточно средств\nЦена: {final_price} ₽",
            show_alert=True)
        return
    item = await database.pop_one_time_item(category, product)
    if not item:
        items = await database.get_product_items(category, product)
        item = next((i for i in items if not i.get("one_time")), None)
        if not item:
            await callback.answer("❌ Товар закончился", show_alert=True)
            return
    await database.deduct_user_balance(user_id, final_price)
    purchase_id = await database.add_purchase(
        user_id,
        category,
        product,
        final_price)
    if discount > 0:
        await database.clear_user_discount(user_id)
    referrer_id = await database.get_referrer(user_id)
    print(
        f"[REF CHECK] buyer={user_id} "
        f"referrer={referrer_id}")
    if referrer_id is not None:
        referral_percent = await database.get_user_referral_percent(referrer_id)
        bonus = price * referral_percent // 100
        print(
            f"[REF BONUS] buyer={user_id} "
            f"referrer={referrer_id} "
            f"price={price} "
            f"percent={referral_percent} "
            f"bonus={bonus}")
        if bonus > 0:
            await database.pool.execute(
                "UPDATE users SET balance = balance + $1 WHERE user_id=$2",
                bonus,
                referrer_id)
            try:
                await bot.send_message(
                    referrer_id,
                    "🎁 <b>Реферальное начисление</b>\n"
                    f"👤 Покупатель: @{callback.from_user.username or user_id}\n"
                    f"🛒 Товар: {product}\n"
                    f"💰 Сумма покупки: {price} ₽\n"
                    f"📈 Процент: {referral_percent}%\n"
                    f"➕ Начислено: <b>{bonus} ₽</b>",
                    parse_mode="HTML")
            except Exception as e:
                print(f"[REF MSG ERROR] {e}")
    await callback.message.answer(
        f"✅ Покупка успешна!\n"
        f"🧾 Номер покупки: #{purchase_id}\n"
        f"📦 Товар: {product}\n"
        f"💰 Цена: {final_price} ₽\n\n"
        f"{item['content']}")
    username = (
        f"@{callback.from_user.username}"
        if callback.from_user.username
        else f"id:{user_id}")
    await notify_admins(
        bot,
        f"🛒 Новая покупка\n\n"
        f"🧾 #{purchase_id}\n"
        f"📦 Товар: {product}\n"
        f"👤 Купил: {username}\n"
        f"💰 Сумма: {final_price} ₽")
    await callback.answer()


@router.callback_query(F.data == "AddT")
async def admin_add_item_start(callback: CallbackQuery, state: FSMContext):
    categories = await database.get_category_names()
    if not categories:
        await callback.message.answer("❌ Нет категорий. Сначала создайте категорию.")
        await callback.answer()
        return
    await callback.message.answer(
        "📦 Выберите категорию для добавления товара:",
        reply_markup=kb.add_item_choose_category_keyboard(categories))
    await state.set_state(Admin.additem_choose_category)
    await callback.answer()
@router.callback_query(Admin.additem_choose_category, F.data.startswith("additemcat_"))
async def additem_choose_category(callback: CallbackQuery, state: FSMContext):
    index = int(callback.data.replace("additemcat_", ""))
    categories = await database.get_category_names()
    if index < 0 or index >= len(categories):
        await callback.answer("❌ Категория не найдена", show_alert=True)
        return
    category = categories[index]
    await state.update_data(category=category)
    products = await database.get_products_by_category(category)
    if not products:
        await callback.message.answer("❌ В этой категории нет товаров. Сначала создайте товар через Редактирование.")
        await state.clear()
        return
    product_names = [p["name"] for p in products]
    await callback.message.answer(
        f"📦 Выберите товар для добавления контента в категорию <b>{category}</b>:",
        parse_mode="HTML",
        reply_markup=kb.add_item_choose_product_keyboard(product_names, category))
    await state.set_state(Admin.additem_choose_product)
    await callback.answer()
@router.callback_query(Admin.additem_choose_product, F.data.startswith("additemprod:"))
async def additem_choose_product(callback: CallbackQuery, state: FSMContext):
    _, category, product = callback.data.split(":", 2)
    await state.update_data(product=product)
    await callback.message.answer(
        f"✏️ Отправьте текст или ссылку для товара <b>{product}</b>:",
        parse_mode="HTML")
    await state.set_state(Admin.additem_waiting_content)
    await callback.answer()
@router.message(Admin.additem_waiting_content)
async def additem_get_content(message: Message, state: FSMContext):
    content = message.text.strip()
    if not content:
        await message.answer("❌ Текст не может быть пустым")
        return
    await state.update_data(content=content)
    await message.answer(
        "Выберите тип товара:",
        reply_markup=kb.add_item_type_keyboard())
    await state.set_state(Admin.additem_choose_type)
@router.callback_query(Admin.additem_choose_type, F.data.startswith("item_"))
async def additem_choose_type(callback: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    category = data.get("category")
    product = data.get("product")
    content = data.get("content")
    one_time = callback.data == "item_onetime"
    await database.add_product_item(category, product, content, one_time)
    await callback.message.answer(
        f"✅ Товар добавлен в <b>{product}</b> ({'1 шт' if one_time else 'Бесконечно'})",
        parse_mode="HTML")
    await state.clear()
    await callback.answer()


@router.callback_query(F.data == "Createpromo")
async def create_promo_start(callback: CallbackQuery, state: FSMContext):
    if callback.from_user.id not in ADMINS:
        return await callback.answer("🚫 Нет доступа", show_alert=True)
    await callback.message.answer(
        "Введите промокод:\n"
        "<code>Название Тип(Скидка или Баланс) Количество(Процент или Сумма) Количество Использований</code>\n\n"
        "Примеры:\n"
        "<code>SALE10 discount 10 100</code>\n"
        "<code>BONUS50 balance 50 1</code>",
        parse_mode="HTML",
        reply_markup=kb.promo_start_keyboard())
    await state.set_state(PayStates.waiting_promo)
    await callback.answer()
@router.message(PayStates.waiting_promo)
async def create_promo_save(message: Message, state: FSMContext):
    try:
        code, promo_type, value, uses = message.text.split()
        value = int(value)
        uses = int(uses)
    except Exception:
        return await message.answer("❌ Неверный формат")
    if promo_type not in ("discount", "balance"):
        return await message.answer("❌ Тип только discount или balance")
    await database.create_promocode(code, promo_type, value, uses)
    await message.answer(f"✅ Промокод <b>{code}</b> создан", parse_mode="HTML")
    await state.clear()


@router.callback_query(F.data == "promo")
async def promo_enter(callback: CallbackQuery, state: FSMContext):
    await callback.message.answer("Введите промокод:")
    await state.set_state(PayStates.enter_promo)
    await callback.answer()
@router.message(PayStates.enter_promo)
async def promo_apply(message: Message, state: FSMContext):
    code = message.text.strip().upper()
    user_id = message.from_user.id
    promo = await database.get_promocode(code)
    if not promo:
        return await message.answer("❌ Промокод недействителен")
    if await database.promocode_used_by_user(code, user_id):
        return await message.answer("❌ Вы уже использовали этот промокод")
    if promo["promo_type"] == "balance":
        await database.pool.execute(
            "UPDATE users SET balance = balance + $1 WHERE user_id=$2",
            promo["value"], user_id)
        await message.answer(f"💰 Баланс пополнен на {promo['value']} ₽")
    elif promo["promo_type"] == "discount":
        await database.set_user_discount(user_id, promo["value"])
        await message.answer(
        f"🎟 Скидка {promo['value']}% активирована\n"
        "Будет применена при следующей покупке")
    await database.use_promocode(code, user_id)
    await state.clear()


@router.callback_query(F.data == "listpromo")
async def show_promocodes(callback: CallbackQuery):
    if callback.from_user.id not in ADMINS:
        return await callback.answer("🚫 Нет доступа", show_alert=True)
    promo_codes = await database.get_all_promocodes()
    if not promo_codes:
        await callback.message.answer("📭 Промокодов нет")
        await callback.answer()
        return
    kb_inline = kb.promo_list_keyboard(promo_codes)
    await callback.message.answer("📜 Список промокодов:", reply_markup=kb_inline)
    await callback.answer()

@router.callback_query(F.data.startswith("promo_"))
async def show_promo_info(callback: CallbackQuery):
    if callback.from_user.id not in ADMINS:
        return await callback.answer("🚫 Нет доступа", show_alert=True)
    code = callback.data.replace("promo_", "", 1).upper()
    promo = await database.get_promocode(code)
    if not promo:
        await callback.answer("❌ Промокод не найден", show_alert=True)
        return
    remaining = promo['max_uses'] - promo['used_count']
    text = (
        f"📌 Промокод: <b>{promo['code']}</b>\n"
        f"Тип: <b>{promo['promo_type']}</b>\n"
        f"Значение: <b>{promo['value']}</b>\n"
        f"Осталось использований: <b>{remaining}</b>")
    kb_inline = kb.promo_del_keyboard(code)
    await callback.message.answer(text, parse_mode="HTML", reply_markup=kb_inline)
    await callback.answer()

@router.callback_query(F.data.startswith("deletepromo_"))
async def delete_promo(callback: CallbackQuery):
    if callback.from_user.id not in ADMINS:
        return await callback.answer("🚫 Нет доступа", show_alert=True)
    code = callback.data.replace("deletepromo_", "", 1).upper()
    promo = await database.get_promocode(code)
    if not promo:
        return await callback.answer("❌ Промокод не найден", show_alert=True)
    await database.delete_promocode(code)
    await callback.message.answer(f"✅ Промокод <b>{code}</b> удалён", parse_mode="HTML")
    await callback.answer()


@router.callback_query(F.data == "Botik")
async def bot_edit_menu(callback: CallbackQuery):
    if callback.from_user.id not in ADMINS:
        return await callback.answer("🚫 Нет доступа", show_alert=True)
    await callback.message.answer(
        "🛠 Редактирование бота:",
        reply_markup=kb.bot_edit_keyboard)
    await callback.answer()
@router.callback_query(F.data == "edit_faq")
async def edit_faq_start(callback: CallbackQuery, state: FSMContext):
    if callback.from_user.id not in ADMINS:
        return await callback.answer("🚫 Нет доступа", show_alert=True)
    text = await database.get_bot_text("faq_text") or "Текст не задан"
    await callback.message.answer(
        "✏️ Отправьте текст FAQ (ВЕРХ сообщения):\n\n"
        f"<b>Текущий текст:</b>\n{text}",
        parse_mode="HTML")
    await state.set_state(Admin.edit_faq)
    await callback.answer()
@router.message(Admin.edit_faq)
async def edit_faq_save(message: Message, state: FSMContext):
    text = message.text.strip()
    if not text:
        return await message.answer("❌ Текст не может быть пустым")
    await database.set_bot_text("faq_text", text)
    await message.answer("✅ FAQ обновлён")
    await state.clear()
@router.callback_query(F.data == "edit_support")
async def edit_support_start(callback: CallbackQuery, state: FSMContext):
    if callback.from_user.id not in ADMINS:
        return await callback.answer("🚫 Нет доступа", show_alert=True)
    text = await database.get_bot_text("support_text") or "Текст не задан"
    await callback.message.answer(
        "🆘 Отправьте текст поддержки:\n\n"
        f"<b>Текущий текст:</b>\n{text}",
        parse_mode="HTML")
    await state.set_state(Admin.edit_support)
    await callback.answer()
@router.message(Admin.edit_support)
async def edit_support_save(message: Message, state: FSMContext):
    text = message.text.strip()
    if not text:
        return await message.answer("❌ Текст не может быть пустым")
    await database.set_bot_text("support_text", text)
    await message.answer("✅ Поддержка обновлена")
    await state.clear()
@router.message(F.text == "Информация FAQ")
async def show_faq(message: Message):
    top = await database.get_bot_text("faq_text") or ""
    footer = await database.get_bot_text("faq_footer") or ""
    await message.answer(f"{top}\n\n{footer}")
@router.message(F.text == "Поддержка")
async def show_support(message: Message):
    text = await database.get_bot_text("support_text")
    await message.answer(text or "❌Аккаунт Поддержки пока не настроен")
@router.callback_query(F.data == "edit_start_photo")
async def edit_start_photo_start(callback: CallbackQuery, state: FSMContext):
    if callback.from_user.id not in ADMINS:
        return await callback.answer("🚫 Нет доступа", show_alert=True)
    await callback.message.answer(
        "🖼 Отправьте новое стартовое ФОТО.\n\n"
        "Если хотите изменить ТОЛЬКО текст — нажмите «Отменить».",
        reply_markup=kb.cancel_edit_keyboard)
    await state.set_state(Admin.edit_start_photo)
    await callback.answer()
@router.callback_query(F.data == "cancel_start_photo")
async def cancel_start_photo(callback: CallbackQuery, state: FSMContext):
    if callback.from_user.id not in ADMINS:
        return await callback.answer("🚫 Нет доступа", show_alert=True)
    await callback.message.answer(
        "✏️ Хорошо, отправьте новый текст (caption) для стартового сообщения:")
    await state.set_state(Admin.edit_start_caption)
    await callback.answer()
@router.message(Admin.edit_start_photo, F.photo)
async def edit_start_photo_save(message: Message, state: FSMContext):
    photo_id = message.photo[-1].file_id
    await database.set_bot_text("start_photo", photo_id)
    await message.answer(
        "✏️ Теперь отправьте текст (caption), который будет под фото.\n\n"
        "Можно с HTML-разметкой.")
    await state.set_state(Admin.edit_start_caption)
@router.message(Admin.edit_start_caption)
async def edit_start_caption_save(message: Message, state: FSMContext):
    text = message.html_text.strip()
    if not text:
        return await message.answer("❌ Текст не может быть пустым")
    await database.set_bot_text("start_caption", text)
    await message.answer("✅ Стартовое сообщение обновлено")
    await state.clear()
