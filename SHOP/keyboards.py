from aiogram.types import ReplyKeyboardMarkup, KeyboardButton, InlineKeyboardMarkup, InlineKeyboardButton

On1 = ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text="Каталог")],
                                    [KeyboardButton(text="Пополнить Баланс"),KeyboardButton(text="Профиль")],
                                    [KeyboardButton(text="Информация FAQ"),KeyboardButton(text="Поддержка")]],
                                    resize_keyboard=True)

profile = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Пополнить Баланс", callback_data="Dep")],
                                                [InlineKeyboardButton(text="Ввести промокод", callback_data="promo")]])


def kbpay(pay_url: str):
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Оплатить", url=pay_url)],[InlineKeyboardButton(text="Проверить оплату ✅", callback_data="checkpay")]])
    return kb


def buy_button(category, product):
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🛒 Купить", callback_data=f"buy:{category}:{product}")]])
    return kb



admin_menu = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Рассылка", callback_data="spam"),
                                                    InlineKeyboardButton(text="Создать Промокод", callback_data="Createpromo")],
                                                   [InlineKeyboardButton(text="Создать Категорию", callback_data="Category"),
                                                   InlineKeyboardButton(text="Создать Товар", callback_data="Create")],
                                                   [InlineKeyboardButton(text="Редактировать Товар", callback_data="Redact"),
                                                   InlineKeyboardButton(text="Добавить Товар", callback_data="AddT")],
                                                   [InlineKeyboardButton(text="Удалить Категорию", callback_data="DelCategory"),
                                                   InlineKeyboardButton(text="Удалить Товар", callback_data="DelT")],
                                                   [InlineKeyboardButton(text="Редактирование Бота", callback_data="Botik")]])


def keyboardSortirovka(buttons: list[str], callback_prefix: str = "btn_"):
    buttons_copy = buttons.copy()
    total = len(buttons_copy)
    num_long_positions = total // 3
    long_buttons = []
    temp_buttons = buttons_copy.copy()
    for _ in range(num_long_positions):
        longest_index = max(range(len(temp_buttons)), key=lambda x: len(temp_buttons[x]))
        long_buttons.append(temp_buttons.pop(longest_index))
    short_buttons = [b for b in buttons_copy if b not in long_buttons]
    keyboard = []
    i = 0
    short_index = 0
    long_index = 0
    while short_index < len(short_buttons) or long_index < len(long_buttons):
        group = []
        for _ in range(2):
            if short_index < len(short_buttons):
                group.append(short_buttons[short_index])
                short_index += 1
        if long_index < len(long_buttons):
            group.append(long_buttons[long_index])
            long_index += 1
        j = 0
        while j < len(group):
            row = [InlineKeyboardButton(text=group[j], callback_data=f"{callback_prefix}{i}")]
            i += 1
            j += 1
            if j < len(group):
                row.append(InlineKeyboardButton(text=group[j], callback_data=f"{callback_prefix}{i}"))
                i += 1
                j += 1
            keyboard.append(row)
    return InlineKeyboardMarkup(inline_keyboard=keyboard)


def keyboard_for_products(products: list[str], category_name: str) -> InlineKeyboardMarkup:
    inline_keyboard = []
    temp_products = products.copy()
    while temp_products:
        row = []
        for _ in range(2):
            if temp_products:
                name = temp_products.pop(0)
                row.append(InlineKeyboardButton(
                    text=name,
                    callback_data=f"delprod:{category_name}:{name}"))
        inline_keyboard.append(row)
    return InlineKeyboardMarkup(inline_keyboard=inline_keyboard)


def edit_product_keyboard(category: str, product: str):
    return InlineKeyboardMarkup(
        inline_keyboard=[[
                InlineKeyboardButton(
                    text="💰 Изменить цену",
                    callback_data=f"edit_price:{category}:{product}")],
            [InlineKeyboardButton(
                    text="📝 Изменить описание",
                    callback_data=f"edit_desc:{category}:{product}")],
            [InlineKeyboardButton(
                    text="🖼 Добавить фото",
                    callback_data=f"edit_img:{category}:{product}")]])


def add_item_choose_category_keyboard(categories: list[str]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text=c, callback_data=f"additemcat_{i}")] for i, c in enumerate(categories)])

def add_item_choose_product_keyboard(products: list[str], category: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text=p, callback_data=f"additemprod:{category}:{p}")] for p in products])

def add_item_type_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="1 шт", callback_data="item_onetime")],
            [InlineKeyboardButton(text="Бесконечно", callback_data="item_infinite")]])

def promo_list_keyboard(promo_codes: list[str]):
    keyboard = [[InlineKeyboardButton(text=code, callback_data=f"promo_{code.upper()}")]
        for code in promo_codes]
    return InlineKeyboardMarkup(inline_keyboard=keyboard)

def promo_start_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="📜 Список промокодов", callback_data="listpromo")]])

def promo_del_keyboard(code: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🗑 Удалить", callback_data=f"deletepromo_{code.upper()}")]])

bot_edit_keyboard = InlineKeyboardMarkup(inline_keyboard=[
    [InlineKeyboardButton(text="✏️ FAQ", callback_data="edit_faq")],
    [InlineKeyboardButton(text="🆘 Поддержка", callback_data="edit_support")],
    [InlineKeyboardButton(text="🎬 Стартовое видео", callback_data="edit_start_photo")]])


cancel_edit_keyboard = InlineKeyboardMarkup(
    inline_keyboard=[
        [InlineKeyboardButton(text="❌ Отменить (пропустить фото)", callback_data="cancel_start_photo")]])