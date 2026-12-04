"""Transient outgoing dice replies; no participant data on disk."""
import asyncio
import logging
from dataclasses import dataclass
from aiogram.exceptions import TelegramRetryAfter, TelegramAPIError
from aiogram.types import ReplyParameters
from bot.access import connect
from contextlib import closing

@dataclass(slots=True)
class Reply:
    chat_id: int
    thread_id: int | None
    message_id: int
    text: str

class ReplyQueue:
    def __init__(self):
        self.queues = {}
        self.tasks = {}
        self.global_lock = asyncio.Lock()
        self.next_global = 0.0

    def put(self, bot, reply):
        chat = reply.chat_id
        if chat not in self.queues:
            self.queues[chat] = asyncio.Queue()
            self.tasks[chat] = asyncio.create_task(self.worker(bot, chat))
        self.queues[chat].put_nowait(reply)

    async def worker(self, bot, chat):
        queue = self.queues[chat]
        loop = asyncio.get_running_loop()
        next_send = 0.0
        try:
            while True:
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=60)
                except asyncio.TimeoutError:
                    if queue.empty():
                        return
                    continue
                try:
                    while True:
                        await asyncio.sleep(max(0, next_send - loop.time()))
                        async with self.global_lock:
                            await asyncio.sleep(max(0, self.next_global - loop.time()))
                            with closing(connect()) as conn:
                                allowed = conn.execute("SELECT status,present FROM communities WHERE id=?", (chat,)).fetchone()
                            if allowed != ("allowed", 1):
                                break
                            self.next_global = loop.time() + 0.05
                            next_send = loop.time() + 3.2
                            try:
                                await bot.send_message(chat_id=chat, message_thread_id=item.thread_id,
                                    text=item.text, reply_parameters=ReplyParameters(message_id=item.message_id, allow_sending_without_reply=False))
                            except TelegramRetryAfter as exc:
                                self.next_global = max(self.next_global, loop.time() + exc.retry_after + 0.5)
                                continue
                            except TelegramAPIError:
                                logging.warning("Dice reply could not be delivered")
                            break
                except Exception:
                    logging.warning("Dice reply processing failed")
                finally:
                    queue.task_done()
                    del item
        finally:
            self.queues.pop(chat, None)
            self.tasks.pop(chat, None)

    async def close(self):
        tasks = list(self.tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
