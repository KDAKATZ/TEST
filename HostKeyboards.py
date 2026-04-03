from aiogram.types import ReplyKeyboardMarkup, KeyboardButton,InlineKeyboardMarkup, InlineKeyboardButton

main_menu = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text="Создать магазин")],
        [KeyboardButton(text="Мои магазины")]],
    resize_keyboard=True)

def shops_keyboard(shops: list[dict]) -> InlineKeyboardMarkup:
    inline_keyboard = [
        [InlineKeyboardButton(text=shop['bot_username'], callback_data=f"shop_info:{shop['bot_username']}")]
        for shop in shops]
    return InlineKeyboardMarkup(inline_keyboard=inline_keyboard)

def shop_stats_keyboard(schema_name: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="💸 Вывести баланс", callback_data=f"withdraw:{schema_name}")],
            [InlineKeyboardButton(text="❌ Удалить магазин", callback_data=f"delete_shop:{schema_name}")]])

def admin_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📢 Рассылка ROBOT", callback_data="spam_robot")],
        [InlineKeyboardButton(text="🛒 Рассылка SHOPS", callback_data="spam_shops")],
        [InlineKeyboardButton(text="📦 Все магазины", callback_data="admin_all_shops")],
        [InlineKeyboardButton(text="👥 Управление администраторами", callback_data="admin_manage_admins")]])

def withdraw_pay_keyboard(withdraw_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(
                    text="✅ Выплатить",
                    callback_data=f"paywithdraw:{withdraw_id}")]])

def admin_shop_keyboard(schema_name: str):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
                text="🗑 Удалить магазин",
                callback_data=f"admin_delete:{schema_name}")],
        [InlineKeyboardButton(text="⚙ Изменить комиссию", callback_data=f"admin_set_commission:{schema_name}")],
        [InlineKeyboardButton(
                text="🔙 Назад",
                callback_data="admin_all_shops:1")]])

def admin_shops_keyboard(shops, page: int, total_pages: int):
    keyboard = []
    row = []
    for i, shop in enumerate(shops, start=1):
        row.append(
            InlineKeyboardButton(
                text=f"@{shop['bot_username']}",
                callback_data=f"admin_shop:{shop['schema_name']}"))
        if i % 2 == 0:
            keyboard.append(row)
            row = []
    if row:
        keyboard.append(row)
    nav = []
    if page > 1:
        nav.append(
            InlineKeyboardButton(
                text="⬅️",
                callback_data=f"admin_all_shops:{page-1}"))
    if page < total_pages:
        nav.append(
            InlineKeyboardButton(
                text="➡️",
                callback_data=f"admin_all_shops:{page+1}"))
    if nav:
        keyboard.append(nav)

    return InlineKeyboardMarkup(inline_keyboard=keyboard)