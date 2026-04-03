from aiogram.fsm.state import State, StatesGroup

class PayStates(StatesGroup):
    waiting_amount = State()
    waiting_paid = State()
    waiting_promo = State()
    enter_promo = State()

class Spam(StatesGroup):
    waiting_for_message = State()

class Admin(StatesGroup):
    waiting_name = State()
    choose_category = State()
    waiting_name_T = State()
    waiting_price = State()
    choose_product = State()
    choose_category_P = State()
    edit_price = State()
    edit_desc = State()
    edit_image = State()
    edit_choose_category = State()
    additem_choose_category = State()
    additem_choose_product = State()
    additem_waiting_content = State()
    additem_choose_type = State()
    edit_faq = State()
    edit_support = State()
    edit_start_photo = State()
    edit_start_caption = State()