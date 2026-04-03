import os
from contextvars import ContextVar

CRYPTO_TOKEN = os.getenv("CRYPTO_TOKEN", "")

# ContextVar для изоляции списка админов между одновременно работающими магазинами
_current_admins: ContextVar[list] = ContextVar("shop_admins", default=[])


class _ShopAdminsProxy:
    """
    Прокси-объект для ADMINS. Читает из ContextVar, поэтому каждый магазин
    (корутина) видит свой список администраторов — без конфликтов.
    """
    def __contains__(self, item: int) -> bool:
        return item in _current_admins.get()

    def __iter__(self):
        return iter(_current_admins.get())

    def __len__(self) -> int:
        return len(_current_admins.get())

    def __bool__(self) -> bool:
        return bool(_current_admins.get())


# Этот объект используется во всех хэндлерах магазина как обычный список
ADMINS = _ShopAdminsProxy()
