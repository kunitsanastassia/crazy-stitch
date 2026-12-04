import asyncio
import logging
import os
import re
import secrets

from aiogram import Bot, Dispatcher, F, Router
from aiogram.enums import ChatMemberStatus, ChatType
from aiogram.filters import Command
from aiogram.types import Message

from bot.db import SettingsStore
from bot.replies import Reply, ReplyQueue
from bot.access import router as access_router, AccessGate, owner

router = Router()
store = SettingsStore()
replies = ReplyQueue()
MAX_BOUND = 1_000_000_000


def topic_id(message: Message) -> int:
    # 0 is the chat's regular/default thread. Topic IDs remain separate.
    return message.message_thread_id or 0


async def is_admin(message: Message, bot: Bot) -> bool:
    if message.chat.type == ChatType.PRIVATE:
        return False
    if not message.from_user:
        return False
    member = await bot.get_chat_member(message.chat.id, message.from_user.id)
    return member.status in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.CREATOR)


@router.message(Command("start"))
async def start(message: Message):
    await message.reply(
        "🎲 Шальной крестик на связи!\n"
        "В группе администратор задаёт диапазон командой /setrange 1 350 "
        "в нужной теме. Затем отправляйте анимированный кубик 🎲.\n"
        "/range — текущие настройки; /on и /off — включить/выключить тему."
    )


@router.message(Command("help"))
async def help_command(message: Message):
    await start(message)


@router.message(Command("setrange"))
async def set_range(message: Message, bot: Bot):
    if not await is_admin(message, bot):
        return
    parts = (message.text or "").split()
    if len(parts) != 3 or not all(re.fullmatch(r"[+-]?\d+", part) for part in parts[1:]):
        await message.reply("Формат: /setrange 1 350")
        return
    low, high = map(int, parts[1:])
    if not (-MAX_BOUND <= low <= high <= MAX_BOUND):
        await message.reply("Нужен диапазон от -1 000 000 000 до 1 000 000 000, минимум ≤ максимум.")
        return
    await store.set_range(message.chat.id, topic_id(message), low, high)
    await message.reply(f"✅ Диапазон этой темы: {low}–{high}. Рандомайзер включён!")


@router.message(Command("range"))
async def show_range(message: Message):
    setting = await store.get(message.chat.id, topic_id(message))
    if setting is None:
        await message.reply("🎲 Здесь пока нет диапазона. Администратор может задать /setrange 1 350.")
        return
    low, high, enabled = setting
    await message.reply(f"🎲 Диапазон: {low}–{high}. {'Включён ✅' if enabled else 'Выключен ⛔'}")


@router.message(Command("off", "on"))
async def toggle(message: Message, bot: Bot):
    if not await is_admin(message, bot):
        return
    enabled = (message.text or "").split()[0].split("@")[0].lower() == "/on"
    changed = await store.set_enabled(message.chat.id, topic_id(message), enabled)
    if not changed:
        await message.reply("Сначала задайте диапазон: /setrange 1 350")
    else:
        await message.reply("✅ Рандомайзер включён в этой теме." if enabled else "⛔ Рандомайзер выключен в этой теме.")


@router.message(F.dice.emoji == "🎲")
async def roll(message: Message, bot: Bot):
    if message.chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        return
    setting = await store.get(message.chat.id, topic_id(message))
    if setting is None or not setting[2]:
        return
    low, high, _ = setting
    number = low + secrets.randbelow(high - low + 1)
    name = message.from_user.first_name if message.from_user and not message.sender_chat else ""
    text = f"{name}, твой результат: {number} 🎲" if name else f"Твой результат: {number} 🎲"
    replies.put(bot, Reply(message.chat.id, message.message_thread_id if message.is_topic_message else None, message.message_id, text))


async def main():
    logging.basicConfig(level=logging.INFO)
    logging.getLogger('aiogram.event').disabled = True
    logging.getLogger('aiogram.dispatcher').setLevel(logging.CRITICAL)
    logging.getLogger('aiohttp').setLevel(logging.CRITICAL)
    token = os.environ.get("BOT_TOKEN", "").strip()
    if not token:
        raise RuntimeError("Укажите BOT_TOKEN в .env")
    if owner() <= 0:
        raise RuntimeError('Укажите корректный OWNER_ID')
    await store.initialize()
    bot = Bot(token=token)
    dispatcher = Dispatcher()
    dispatcher.message.outer_middleware(AccessGate())
    dispatcher.include_router(access_router)
    dispatcher.include_router(router)

    @dispatcher.errors()
    async def safe_error(event):
        logging.warning('Telegram update processing failed')
        return True
    try:
        await dispatcher.start_polling(bot, allowed_updates=["message", "my_chat_member", "callback_query"])
    finally:
        await replies.close()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
