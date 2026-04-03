import asyncio
import inspect

spam_queue = asyncio.Queue()

async def spam_worker():
    while True:
        task = await spam_queue.get()
        try:
            if callable(task):
                maybe_awaitable = task()
            else:
                maybe_awaitable = task
            if inspect.isawaitable(maybe_awaitable):
                await maybe_awaitable
            else:
                pass
        except Exception as e:
            print("❌ Ошибка в задаче рассылки:", e)
        finally:
            spam_queue.task_done()
            await asyncio.sleep(0.3)