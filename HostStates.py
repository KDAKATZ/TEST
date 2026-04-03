from aiogram.fsm.state import StatesGroup, State
class CreateShop(StatesGroup):
    waiting_token = State()

class Spam(StatesGroup):
    waiting_robot_message = State()
    waiting_shops_message = State()

class Withdraw(StatesGroup):
    waiting_admin_link = State()

class AdminCommission(StatesGroup):
    waiting_for_percent = State()