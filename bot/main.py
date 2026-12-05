import asyncio
import json
import logging
import os
import time
from collections import defaultdict, deque

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from openai import AsyncOpenAI

from .fmt import md_to_html, split_html_safe

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("tgaibot")

BOT_TOKEN = os.environ["BOT_TOKEN"]
BOT_NAME = os.getenv("BOT_NAME", "Нейро")
MODEL_FAST = os.getenv("MODEL_FAST", "deepseek-chat")
MODEL_THINK = os.getenv("MODEL_THINK", "deepseek-reasoner")
HISTORY_LEN = int(os.getenv("HISTORY_LEN", "20"))
ALLOWED = {int(x) for x in os.getenv("ALLOWED_USER_IDS", "").split(",") if x.strip()}
TG_PROXY = os.getenv("TELEGRAM_PROXY") or None
# {"spark": "5368324170671202286", ...} — ID премиум-эмодзи; пусто = обычные эмодзи
EMOJI_IDS: dict[str, str] = json.loads(os.getenv("EMOJI_IDS", "{}") or "{}")

llm = AsyncOpenAI(api_key=os.environ["DEEPSEEK_API_KEY"], base_url=os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com"))

BASE = "Отвечай на языке пользователя. Структурируй ответ: короткие абзацы, списки, код в блоках ```. Без воды."
MODES = {
    "all": ("💬 Универсал", "Ты умный помощник на все случаи жизни."),
    "code": ("👨‍💻 Код", "Ты сеньор-разработчик. Давай рабочий код, объясняй кратко, указывай на подводные камни."),
    "study": ("🎓 Учёба", "Ты терпеливый репетитор. Объясняй с нуля, на примерах, проверяй понимание вопросом в конце."),
    "write": ("✍️ Тексты", "Ты редактор и копирайтер. Пиши живо, без канцелярита, предлагай 2-3 варианта."),
    "tr": ("🌍 Перевод", "Ты переводчик. Переводи точно и естественно; если язык не указан — RU<->EN. Только перевод, без комментариев."),
}


def em(name: str, fallback: str) -> str:
    i = EMOJI_IDS.get(name)
    return f'<tg-emoji emoji-id="{i}">{fallback}</tg-emoji>' if i else fallback


class Chat:
    def __init__(self):
        self.history: deque = deque(maxlen=HISTORY_LEN)
        self.mode = "all"
        self.think = False


chats: dict[int, Chat] = defaultdict(Chat)
dp = Dispatcher()


def allowed(user) -> bool:
    return not ALLOWED or (user is not None and user.id in ALLOWED)


def menu(c: Chat) -> InlineKeyboardMarkup:
    rows, row = [], []
    for k, (title, _) in MODES.items():
        row.append(InlineKeyboardButton(text=("✅ " if k == c.mode else "") + title, callback_data=f"mode:{k}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([InlineKeyboardButton(text=f"🧠 Глубокое мышление: {'вкл' if c.think else 'выкл'}", callback_data="think")])
    rows.append([InlineKeyboardButton(text="🗑 Новый диалог", callback_data="reset")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def menu_text(c: Chat) -> str:
    return (
        f"{em('spark', '✨')} <b>{BOT_NAME}</b>\n\n"
        "Пиши вопрос — отвечу. Выбери режим под задачу:\n"
        f"<blockquote>Режим: {MODES[c.mode][0]}\nГлубокое мышление — для сложных задач: логика, математика, "
        "разбор кода. Отвечает дольше, но точнее.</blockquote>"
    )


@dp.message(Command("start", "menu"))
async def start(msg: Message):
    if allowed(msg.from_user):
        c = chats[msg.chat.id]
        await msg.answer(menu_text(c), reply_markup=menu(c))


@dp.message(Command("reset"))
async def reset_cmd(msg: Message):
    if allowed(msg.from_user):
        chats[msg.chat.id].history.clear()
        await msg.answer(f"{em('ok', '🧹')} Контекст очищен.")


@dp.callback_query()
async def on_cb(cb: CallbackQuery):
    if not allowed(cb.from_user) or not cb.message:
        return await cb.answer()
    c = chats[cb.message.chat.id]
    d = cb.data or ""
    note = ""
    if d.startswith("mode:") and d[5:] in MODES:
        c.mode = d[5:]
        note = MODES[c.mode][0]
    elif d == "think":
        c.think = not c.think
        note = "Глубокое мышление " + ("включено" if c.think else "выключено")
    elif d == "reset":
        c.history.clear()
        note = "Диалог очищен"
    try:
        await cb.message.edit_text(menu_text(c), reply_markup=menu(c))
    except TelegramBadRequest:
        pass  # ничего не изменилось
    await cb.answer(note)


async def ask(c: Chat, placeholder: Message) -> str:
    model = MODEL_THINK if c.think else MODEL_FAST
    messages = [{"role": "system", "content": f"{MODES[c.mode][1]} {BASE}"}, *c.history]
    stream = await llm.chat.completions.create(model=model, messages=messages, stream=True, max_tokens=4000)
    text, last = "", 0.0
    async for chunk in stream:
        if not chunk.choices:
            continue
        text += chunk.choices[0].delta.content or ""
        if text and time.monotonic() - last > 1.3:  # лимит Telegram на правки
            last = time.monotonic()
            try:
                await placeholder.edit_text(text[-3900:] + " ▌", parse_mode=None)
            except TelegramBadRequest:
                pass
    return text.strip()


@dp.message(F.text & ~F.text.startswith("/"))
async def chat(msg: Message):
    if not allowed(msg.from_user):
        return
    c = chats[msg.chat.id]
    c.history.append({"role": "user", "content": msg.text})
    while c.history and c.history[0]["role"] != "user":
        c.history.popleft()
    placeholder = await msg.answer(f"{em('think', '🧠')} Думаю…" if c.think else "▌")
    try:
        text = await ask(c, placeholder)
        if not text:
            raise RuntimeError("empty answer")
    except Exception:
        log.exception("LLM error")
        c.history.pop()
        await placeholder.edit_text("⚠️ Ошибка при обращении к ИИ, попробуй ещё раз.", parse_mode=None)
        return
    c.history.append({"role": "assistant", "content": text})
    parts = split_html_safe(text)
    for i, part in enumerate(parts):
        try:
            if i == 0:
                await placeholder.edit_text(md_to_html(part))
            else:
                await msg.answer(md_to_html(part))
        except TelegramBadRequest:  # кривая разметка — отдаём как есть
            if i == 0:
                await placeholder.edit_text(part, parse_mode=None)
            else:
                await msg.answer(part, parse_mode=None)


async def main():
    session = AiohttpSession(proxy=TG_PROXY) if TG_PROXY else None
    bot = Bot(BOT_TOKEN, session=session, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    me = await bot.get_me()
    log.info("Started as @%s", me.username)
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
