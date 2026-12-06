import asyncio
import base64
import io
import json
import logging
import os
import time

from aiogram import Dispatcher, F
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from openai import AsyncOpenAI

from .store import Chat, store
from .fmt import md_to_html, split_html_safe

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("tgaibot")

BOT_NAME = os.getenv("BOT_NAME", "Нейро")
MODEL_FAST = os.getenv("MODEL_FAST", "deepseek-chat")
MODEL_THINK = os.getenv("MODEL_THINK", "deepseek-reasoner")
HISTORY_LEN = int(os.getenv("HISTORY_LEN", "20"))
ALLOWED = {int(x) for x in os.getenv("ALLOWED_USER_IDS", "").split(",") if x.strip()}
# {"spark": "5368324170671202286", ...} — ID премиум-эмодзи; пусто = обычные эмодзи
EMOJI_IDS: dict[str, str] = json.loads(os.getenv("EMOJI_IDS", "{}") or "{}")
for _k in ("spark", "think", "ok"):  # проще для ввода: EMOJI_SPARK=..., EMOJI_THINK=..., EMOJI_OK=...
    if os.getenv(f"EMOJI_{_k.upper()}"):
        EMOJI_IDS[_k] = os.environ[f"EMOJI_{_k.upper()}"]

llm = AsyncOpenAI(api_key=os.environ["DEEPSEEK_API_KEY"], base_url=os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com"))

BASE = "Отвечай на языке пользователя. Структурируй ответ: короткие абзацы, списки, код в блоках ```. Без воды."
MODES = {  # ключ: (обычный эмодзи, название, промпт)
    "all": ("💬", "Универсал", "Ты умный помощник на все случаи жизни."),
    "code": ("👨‍💻", "Код", "Ты сеньор-разработчик. Давай рабочий код, объясняй кратко, указывай на подводные камни."),
    "study": ("🎓", "Учёба", "Ты терпеливый репетитор. Объясняй с нуля, на примерах, проверяй понимание вопросом в конце."),
    "write": ("✍️", "Тексты", "Ты редактор и копирайтер. Пиши живо, без канцелярита, предлагай 2-3 варианта."),
    "tr": ("🌍", "Перевод", "Ты переводчик. Переводи точно и естественно; если язык не указан — RU<->EN. Только перевод, без комментариев."),
}
# Премиум-эмодзи для кнопок и меню (набор владельца). Если Telegram их не примет — бот сам вернётся к обычным.
ICON = {
    "all": "5235560143072050236", "code": "5233338399439498024", "study": "5233387366361641108",
    "write": "5233355733927505888", "tr": "5235567148163706664",
    "deep": "5235805192431119764", "new": "5235926198839716431",
}


def em(name: str, fallback: str) -> str:
    i = EMOJI_IDS.get(name)
    return f'<tg-emoji emoji-id="{i}">{fallback}</tg-emoji>' if i else fallback


dp = Dispatcher()


def allowed(user) -> bool:
    return not ALLOWED or (user is not None and user.id in ALLOWED)


def _btn(text, data, emoji, icon_id, icons, selected=False):
    if icons:
        return InlineKeyboardButton(text=text, callback_data=data, icon_custom_emoji_id=icon_id,
                                    style="primary" if selected else None)
    return InlineKeyboardButton(text=f"{'✅ ' if selected else ''}{emoji} {text}", callback_data=data)


def menu(c: Chat, icons: bool = True) -> InlineKeyboardMarkup:
    rows, row = [], []
    for k, (e, title, _) in MODES.items():
        row.append(_btn(title, f"mode:{k}", e, ICON[k], icons, k == c.mode))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([_btn(f"Глубокое мышление: {'вкл' if c.think else 'выкл'}", "think", "🧠", ICON["deep"], icons, c.think)])
    rows.append([_btn("Новый диалог", "reset", "🗑", ICON["new"], icons)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def menu_text(c: Chat, icons: bool = True) -> str:
    e, title, _ = MODES[c.mode]
    mode = f'<tg-emoji emoji-id="{ICON[c.mode]}">{e}</tg-emoji> {title}' if icons else f"{e} {title}"
    return (
        f"{em('spark', '✨')} <b>{BOT_NAME}</b>\n\n"
        "Пиши вопрос — отвечу. Выбери режим под задачу:\n"
        f"<blockquote>Режим: {mode}\nГлубокое мышление — для сложных задач: логика, математика, "
        "разбор кода. Отвечает дольше, но точнее.</blockquote>"
    )


async def show_menu(target, c: Chat, edit: bool = False):
    """Меню с премиум-иконками; если Telegram их отклонит — с обычными эмодзи."""
    for icons in (True, False):
        try:
            send = target.edit_text if edit else target.answer
            return await send(menu_text(c, icons), reply_markup=menu(c, icons))
        except TelegramBadRequest as e:
            if "not modified" in str(e):
                return
            if not icons:
                raise
            log.warning("Premium icons rejected, fallback: %s", e)


@dp.message(Command("start", "menu"))
async def start(msg: Message):
    if allowed(msg.from_user):
        c = await store.get(msg.chat.id)
        await show_menu(msg, c)


@dp.message(Command("reset"))
async def reset_cmd(msg: Message):
    if allowed(msg.from_user):
        c = await store.get(msg.chat.id)
        c.history.clear()
        await store.save(msg.chat.id, c)
        await msg.answer(f"{em('ok', '🧹')} Контекст очищен.")


@dp.callback_query()
async def on_cb(cb: CallbackQuery):
    if not allowed(cb.from_user) or not cb.message:
        return await cb.answer()
    c = await store.get(cb.message.chat.id)
    d = cb.data or ""
    note = ""
    if d.startswith("mode:") and d[5:] in MODES:
        c.mode = d[5:]
        note = MODES[c.mode][1]
    elif d == "think":
        c.think = not c.think
        note = "Глубокое мышление " + ("включено" if c.think else "выключено")
    elif d == "reset":
        c.history.clear()
        note = "Диалог очищен"
    await store.save(cb.message.chat.id, c)
    await show_menu(cb.message, c, edit=True)
    await cb.answer(note)


async def ask(c: Chat, placeholder: Message, last=None, model=None) -> str:
    """last — мультимодальная версия последнего сообщения (с картинкой); в истории хранится только текст."""
    model = model or (MODEL_THINK if c.think else MODEL_FAST)
    history = list(c.history)
    if last is not None:
        history[-1] = last
    messages = [{"role": "system", "content": f"{MODES[c.mode][2]} {BASE}"}, *history]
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
    ids = [e.custom_emoji_id for e in (msg.entities or []) if e.type == "custom_emoji"]
    if ids:  # служебный режим: показать ID премиум-эмодзи, ИИ не вызываем
        line = ""
        if len(ids) == 3:
            line = '\n\n<code>EMOJI_IDS={"spark":"%s","think":"%s","ok":"%s"}</code>' % tuple(ids)
        await msg.answer("ID: " + ", ".join(f"<code>{i}</code>" for i in ids) + line)
        return
    await respond(msg, msg.text)


@dp.message(F.photo)
async def photo(msg: Message):
    if not allowed(msg.from_user):
        return
    buf = io.BytesIO()
    await msg.bot.download(msg.photo[-1], destination=buf)  # самое крупное превью
    b64 = base64.b64encode(buf.getvalue()).decode()
    caption = (msg.caption or "").strip() or "Опиши, что на изображении."
    content = [
        {"type": "text", "text": caption},
        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
    ]
    # картинки понимает только быстрая модель; в историю кладём текстовую пометку
    await respond(msg, f"[фото] {caption}", last={"role": "user", "content": content}, model=MODEL_FAST)


async def respond(msg: Message, user_text: str, last=None, model=None):
    c = await store.get(msg.chat.id)
    c.history.append({"role": "user", "content": user_text})
    while c.history and c.history[0]["role"] != "user":
        c.history.pop(0)
    placeholder = await msg.answer(f"{em('think', '🧠')} Думаю…" if c.think and last is None else "▌")
    try:
        text = await ask(c, placeholder, last, model)
        if not text:
            raise RuntimeError("empty answer")
    except Exception:
        log.exception("LLM error")
        c.history.pop()
        await store.save(msg.chat.id, c)
        await placeholder.edit_text("⚠️ Ошибка при обращении к ИИ, попробуй ещё раз.", parse_mode=None)
        return
    c.history.append({"role": "assistant", "content": text})
    await store.save(msg.chat.id, c)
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


