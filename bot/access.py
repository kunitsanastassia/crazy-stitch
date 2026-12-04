import os
import sqlite3
import logging
from contextlib import closing

from aiogram import Bot, Router, F, BaseMiddleware
from aiogram.filters import Command
from aiogram.types import Message, ChatMemberUpdated, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from bot.db import DB_PATH

router = Router()


def owner():
    return int(os.environ["OWNER_ID"])


def connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.execute("CREATE TABLE IF NOT EXISTS communities (id INTEGER PRIMARY KEY, title TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending', present INTEGER NOT NULL DEFAULT 1)")
    return conn


def register(chat, present=True):
    with closing(connect()) as conn, conn:
        row = conn.execute("SELECT status, present FROM communities WHERE id=?", (chat.id,)).fetchone()
        conn.execute("INSERT INTO communities(id,title,present) VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET title=excluded.title,present=excluded.present", (chat.id, chat.title or str(chat.id), int(present)))
        return (row[0] if row else "pending"), present and (row is None or not row[1])


def keyboard(chat_id):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Разрешить", callback_data=f"access:allow:{chat_id}"), InlineKeyboardButton(text="🚫 Заблокировать", callback_data=f"access:ban:{chat_id}")],
        [InlineKeyboardButton(text="🚪 Покинуть", callback_data=f"access:leave:{chat_id}")]
    ])


async def notify(bot, chat, actor=None):
    try:
        await bot.send_message(owner(), f"🎲 Новое сообщество: {chat.title}\nID: {chat.id}\nДобавил: {actor.full_name if actor else 'неизвестно'}", reply_markup=keyboard(chat.id))
    except Exception:
        logging.exception("Could not notify owner; use /chats")


@router.my_chat_member()
async def membership(event: ChatMemberUpdated, bot: Bot):
    if event.chat.type not in ("group", "supergroup", "channel"):
        return
    member = event.new_chat_member
    present = member.status not in ("left", "kicked") and getattr(member, "is_member", True)
    status, new = register(event.chat, present)
    if new:
        await notify(bot, event.chat, event.from_user)


class AccessGate(BaseMiddleware):
    async def __call__(self, handler, event, data):
        if isinstance(event, Message) and event.chat.type in ("group", "supergroup"):
            status, new = register(event.chat)
            if new:
                await notify(data["bot"], event.chat)
            if status != "allowed":
                return
        return await handler(event, data)


def is_owner(message):
    return message.chat.type == "private" and message.from_user and message.from_user.id == owner()


@router.message(Command("admin", "chats", "pending"))
async def list_chats(message: Message):
    if not is_owner(message):
        return
    pending = message.text.split()[0].split("@")[0] == "/pending"
    with closing(connect()) as conn:
        rows = conn.execute("SELECT id,title,status,present FROM communities ORDER BY id").fetchall()
    rows = [r for r in rows if not pending or (r[2] == "pending" and r[3])]
    await message.answer(f"🎲 Сообщества: {len(rows)}\n/chats — все; /pending — ожидающие; /ban ID; /unban ID; /leave ID")
    for chat_id, title, status, present in rows:
        label = {"pending":"Ожидает", "allowed":"Разрешено", "banned":"Заблокировано"}[status]
        await message.answer(f"{title}\nID: {chat_id}\n{label} · {'в группе' if present else 'не в группе'}", reply_markup=keyboard(chat_id))


async def change(bot, action, chat_id):
    with closing(connect()) as conn, conn:
        row = conn.execute("SELECT id FROM communities WHERE id=?", (chat_id,)).fetchone()
        if not row:
            return "Сообщество не найдено."
        conn.execute("UPDATE communities SET status=? WHERE id=?", ("allowed" if action == "allow" else "banned", chat_id))
    if action == "leave":
        try:
            await bot.leave_chat(chat_id)
        except Exception:
            return "Доступ заблокирован, но выйти не удалось."
        with closing(connect()) as conn, conn:
            conn.execute("UPDATE communities SET present=0 WHERE id=?", (chat_id,))
        return "Бот покинул сообщество."
    return "Доступ разрешён." if action == "allow" else "Доступ заблокирован."


@router.message(Command("ban", "unban", "leave"))
async def command_change(message: Message, bot: Bot):
    if not is_owner(message):
        return
    parts = message.text.split()
    try:
        chat_id = int(parts[1])
        if len(parts) != 2 or not -(2**63) <= chat_id < 2**63:
            raise ValueError()
    except (ValueError, IndexError):
        await message.answer("Укажите числовой ID сообщества.")
        return
    action = parts[0].split("@")[0][1:]
    await message.answer(await change(bot, "allow" if action == "unban" else action, chat_id))


@router.callback_query(F.data.startswith("access:"))
async def callback(query: CallbackQuery, bot: Bot):
    if query.from_user.id != owner() or not query.message or query.message.chat.type != "private":
        await query.answer("Нет доступа", show_alert=True)
        return
    _, action, raw_id = query.data.split(":")
    if action not in ("allow", "ban", "leave"):
        await query.answer("Неизвестное действие")
        return
    result = await change(bot, action, int(raw_id))
    await query.answer(result, show_alert=True)
