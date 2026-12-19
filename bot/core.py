import asyncio
import base64
import io
import json
import logging
import os
import random
import re
import time

from aiogram import Dispatcher, F
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandObject
from aiogram.types import (WebAppInfo, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, InputRichMessage,
                           KeyboardButton, Message, ReplyKeyboardMarkup)
from openai import AsyncOpenAI

from .store import Chat, store
from .fmt import md_to_html, rich_html, split_html_safe
from .net import open_url, web_search

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("tgaibot")

BOT_NAME = os.getenv("BOT_NAME", "Нейро")
MODEL_FAST = os.getenv("MODEL_FAST", "deepseek-chat")
MODEL_THINK = os.getenv("MODEL_THINK", "deepseek-reasoner")
# Вопросы о переписках — простая задача: дешёвая быстрая модель даже при включённом «глубоком мышлении»
MODEL_INBOX = os.getenv("MODEL_INBOX") or MODEL_FAST
INBOX_MAX_TOKENS = int(os.getenv("INBOX_MAX_TOKENS", "700"))
HISTORY_LEN = int(os.getenv("HISTORY_LEN", "20"))
ALLOWED = {int(x) for x in os.getenv("ALLOWED_USER_IDS", "").split(",") if x.strip()}
# {"spark": "5368324170671202286", ...} — ID премиум-эмодзи; пусто = обычные эмодзи
EMOJI_IDS: dict[str, str] = json.loads(os.getenv("EMOJI_IDS", "{}") or "{}")
for _k in ("spark", "think", "ok"):  # проще для ввода: EMOJI_SPARK=..., EMOJI_THINK=..., EMOJI_OK=...
    if os.getenv(f"EMOJI_{_k.upper()}"):
        EMOJI_IDS[_k] = os.environ[f"EMOJI_{_k.upper()}"]

llm = AsyncOpenAI(api_key=os.environ["DEEPSEEK_API_KEY"], base_url=os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com"))

WEB_TOOLS = os.getenv("WEB_TOOLS", "1").lower() not in ("0", "false", "off", "no")
TOOL_ROUNDS = int(os.getenv("WEB_TOOL_ROUNDS", "3"))  # сколько раз модель может сходить в интернет за ответ
TOOLS = [
    {"type": "function", "function": {
        "name": "web_search",
        "description": "Найти информацию в интернете: новости, курсы, цены, погода, события, свежие факты.",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string", "description": "Поисковый запрос"}}, "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "open_url",
        "description": "Открыть веб-страницу по ссылке из результатов поиска и прочитать её текст.",
        "parameters": {"type": "object", "properties": {
            "url": {"type": "string", "description": "Полный http(s)-адрес страницы"}}, "required": ["url"]}}},
]
BASE = (
    "Отвечай на языке пользователя. КОРОТКО: обычно 2–6 предложений, без вступлений, без итогов, "
    "без пересказа вопроса. Подробно — только если просят. Оформляй ответ для Telegram чисто и аккуратно: "
    "**жирным** выделяй только главное, перечисления — списком через «- », важную мысль или цитату — "
    "строкой с «> », код — в `коде` и блоках ```. Без заголовков #, таблиц, обычных эмодзи и маркеров [[...]]. "
    "Не используй спойлеры и зачёркивание без необходимости."
)
MODES = {  # ключ: (обычный эмодзи, название, промпт)
    "all": ("💬", "Универсал", "Ты умный помощник на все случаи жизни."),
    "code": ("👨‍💻", "Код", "Ты сеньор-разработчик. Давай рабочий код, объясняй кратко, указывай на подводные камни."),
    "study": ("🎓", "Учёба", "Ты терпеливый репетитор. Объясняй с нуля, на примерах, проверяй понимание вопросом в конце."),
    "write": ("✍️", "Тексты", "Ты редактор и копирайтер. Пиши живо, без канцелярита, предлагай 2-3 варианта."),
    "inbox": ("📬", "Входящие",
              "Ты личный секретарь владельца. Ниже журнал его личных переписок в Telegram (входящие и его ответы). "
              "Отвечай ТОЛЬКО по журналу: кто, когда и что писал, кому он не ответил, о чём просили, договорённости и сроки. "
              "Не выдумывай: если в журнале нет — скажи, что данных нет (журнал ведётся только с момента подключения бота).\n"
              "Формат ответа — простой и чистый, без эмодзи, маркеров [[...]], списков и таблиц:\n"
              "- Сначала одна короткая строка-сводка (до 12 слов), без слова «Итог» и без жирного.\n"
              "- Затем для каждого человека отдельный блок:\n"
              "### Имя · время (например «сегодня 14:20» или «вчера 09:05»)\n"
              "> самая важная фраза из его сообщения или суть (одна цитата, до 140 символов)\n"
              "Одна короткая строка: что просит или что нужно сделать; если последнее сообщение в чате от него — "
              "добавь в конце «· ждёт ответа».\n"
              "- Людей сортируй по свежести сообщений, между блоками пустая строка.\n"
              "- Никаких подсказок и вопросов в конце.\n"
              "- Если подходящих сообщений нет или журнал пуст — одна короткая фраза "
              "(и упомяни /business, если бот не подключён)."),
    "tr": ("🌍", "Перевод", "Ты переводчик. Переводи точно и естественно; если язык не указан — RU<->EN. Только перевод, без комментариев."),
}
# Премиум-эмодзи для кнопок и меню (набор владельца). Если Telegram их не примет — бот сам вернётся к обычным.
ICON = {
    "all": "5235560143072050236", "code": "5233338399439498024", "study": "5233387366361641108",
    "write": "5233355733927505888", "tr": "5235567148163706664", "inbox": "5233310327533256526",
    "deep": "5235805192431119764", "new": "5235926198839716431",
}


# Маркеры [[имя]] в ответе модели -> премиум-эмодзи из набора владельца
TEXT_ICONS = {
    "code": ("5233338399439498024", "💻"), "doc": ("5235567148163706664", "📄"),
    "math": ("5233387366361641108", "🧮"), "pen": ("5233355733927505888", "✍️"),
    "lock": ("5233310327533256526", "🔒"), "branch": ("5235516076707588278", "🔀"),
    "tag": ("5235981036982152735", "🏷"), "no": ("5233723735315364370", "❌"),
    "image": ("5233608501342810840", "🖼"), "chat": ("5235560143072050236", "💬"),
}


def render(text: str) -> str:
    """Markdown -> Telegram HTML + премиум-иконки вместо маркеров."""
    text = re.sub(r"\[\[[a-z]*$", "", text)  # недопечатанный маркер при стриминге не показываем
    html_ = md_to_html(text)
    return re.sub(
        r"\[\[([a-z]+)\]\]",
        lambda m: f'<tg-emoji emoji-id="{TEXT_ICONS[m.group(1)][0]}">{TEXT_ICONS[m.group(1)][1]}</tg-emoji>'
        if m.group(1) in TEXT_ICONS else "",
        html_,
    )


def em(name: str, fallback: str) -> str:
    i = EMOJI_IDS.get(name)
    return f'<tg-emoji emoji-id="{i}">{fallback}</tg-emoji>' if i else fallback


dp = Dispatcher()
JOURNAL = None  # функция журнала переписок (подключает biz.py)
HAS_JOURNAL = None  # есть ли у владельца подключение и журнал (подключает biz.py)
BIZ_SETTINGS = None  # показать настройки Business (подключает biz.py)
INBOX_RE = re.compile(r"(чат|переписк|\bсоо\b|смс|писал|писала|писали|написал|сообщени|входящ|кто мне|кому я не ответил|что просил|что просила|непрочитан|не\s*ответил|прочита\w*\s+(мои\s+)?(соо|чат|переписк|сообщ))", re.I)
INBOX_Q = {  # быстрые вопросы под ответом по журналу
    "wait": "Кому я не ответил? Покажи по людям: имя, время, о чём писал.",
    "today": "Кто мне писал сегодня? Покажи по людям: имя, время и суть.",
    "week": "Что мне писали за неделю? Покажи главное по людям.",
}
HOOKS: list = []  # перехватчики сообщений (Business: ответ владельца на черновик)


def allowed(user) -> bool:
    return not ALLOWED or (user is not None and user.id in ALLOWED)


def _btn(text, data, emoji, icon_id, icons, selected=False):
    if icons:
        return InlineKeyboardButton(text=text, callback_data=data, icon_custom_emoji_id=icon_id,
                                    style="primary" if selected else None)
    return InlineKeyboardButton(text=f"{'✅ ' if selected else ''}{emoji} {text}", callback_data=data)


def actions(icons: bool, inbox: bool = False) -> InlineKeyboardMarkup:
    if inbox:  # под ответом о переписках — одна компактная строка кнопок
        return InlineKeyboardMarkup(inline_keyboard=[[
            _btn("Заново", "regen", "🔄", ICON["new"], icons),
            _btn("Ждут ответа", "iq:wait", "🔔", ICON["inbox"], icons),
            _btn("Сегодня", "iq:today", "📅", ICON["study"], icons),
        ]])
    return InlineKeyboardMarkup(inline_keyboard=[[
        _btn("Заново", "regen", "🔄", ICON["new"], icons),
        _btn("Короче", "short", "✂️", ICON["write"], icons),
        _btn("Подробнее", "long", "📖", ICON["tr"], icons),
    ]])


def menu(c: Chat, icons: bool = True) -> InlineKeyboardMarkup:
    rows, row = [], []
    if os.getenv("WEBAPP_URL"):
        rows.append([InlineKeyboardButton(text="Открыть приложение", web_app=WebAppInfo(url=os.environ["WEBAPP_URL"]),
                                          **({"icon_custom_emoji_id": EMOJI_IDS.get("spark", ICON["all"])} if icons else {}))])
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
    if c.mode == "inbox":
        tip = ("Режим: {mode}\nСпрашивай: «кто мне писал сегодня?», «кому я не ответил?», «что просил Иван?»."
               ).format(mode=mode)
    else:
        tip = ("Режим: {mode}\nГлубокое мышление — для сложных задач: логика, математика, "
               "разбор кода. Отвечает дольше, но точнее.").format(mode=mode)
    return (
        f"{em('spark', '✨')} <b>{BOT_NAME}</b>\n\n"
        "Пиши вопрос — отвечу. Выбери режим под задачу:\n"
        f"<blockquote>{tip}</blockquote>"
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
async def start(msg: Message, command: CommandObject):
    if allowed(msg.from_user):
        if command.args and command.args.startswith("bizChat") and BIZ_SETTINGS:  # «Управление ботом» из чата
            return await BIZ_SETTINGS(msg)
        c = await store.get(msg.chat.id)
        await send_panel(msg, c, "Готов! Меню всегда внизу ↓")
        await show_menu(msg, c)


@dp.message(Command("reset"))
async def reset_cmd(msg: Message):
    if allowed(msg.from_user):
        c = await store.get(msg.chat.id)
        c.history.clear()
        await store.save(msg.chat.id, c)
        await msg.answer(f"{em('ok', '🧹')} Контекст очищен.")


@dp.callback_query(~F.data.startswith(("bz:", "bm:")))
async def on_cb(cb: CallbackQuery):
    if not allowed(cb.from_user) or not cb.message:
        return await cb.answer()
    if cb.data in ("regen", "short", "long"):  # кнопки под ответом
        c = await store.get(cb.message.chat.id)
        if len(c.history) < 2 or c.history[-1]["role"] != "assistant":
            return await cb.answer("Этот диалог уже закрыт — задай вопрос заново.", show_alert=True)
        await cb.answer()
        c.history.pop()  # убираем старый ответ, генерируем новый
        await store.save(cb.message.chat.id, c)
        hint = {"regen": "", "short": "\n\n(Ответь короче: 1–3 предложения.)",
                "long": "\n\n(Раскрой подробнее: с примерами и деталями.)"}[cb.data]
        await respond(cb.message, "", append=False, hint=hint, edit_target=cb.message)
        return
    c = await store.get(cb.message.chat.id)
    d = cb.data or ""
    if d.startswith("iq:"):  # быстрые вопросы по журналу
        q = INBOX_Q.get(d[3:])
        if not q:
            return await cb.answer()
        await cb.answer("Смотрю переписки…")
        try:
            await cb.message.edit_reply_markup(reply_markup=None)
        except TelegramBadRequest:
            pass
        await respond(cb.message, q)
        return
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


async def ask(c: Chat, msg: Message, last=None, model=None, edit_target=None):
    """Стримит ответ. Возвращает (текст, placeholder|None). last — версия последнего сообщения с картинкой."""
    history = list(c.history)
    if last is not None:
        history[-1] = last
    inbox = c.mode == "inbox"
    last_q = str(history[-1]["content"] if history and not isinstance(history[-1]["content"], list) else "")
    if not inbox and JOURNAL:
        # вопрос про переписки в любом режиме — автоматически отвечаем по журналу
        inbox = bool(INBOX_RE.search(last_q))
    model = model or (MODEL_INBOX if inbox else (MODEL_THINK if c.think else MODEL_FAST))
    use_tools = WEB_TOOLS and not inbox
    system = f"{MODES['inbox'][2] if inbox else MODES[c.mode][2]} {BASE}"
    if inbox:
        system += ("\n\nВ этом режиме следуй шаблону оформления выше: заголовки ### для имён разрешены, "
                   "эмодзи и маркеры [[...]] не нужны. Не пересказывай служебные пометки журнала без нужды.")
        system += "\n\n=== ЖУРНАЛ ===\n" + (JOURNAL(msg.chat.id, question=last_q) if JOURNAL else "Журнал недоступен.")
    elif use_tools:
        system += ("\n\nУ тебя есть доступ в интернет через инструменты web_search и open_url. Используй их, когда "
                   "нужны свежие данные (новости, курсы, цены, погода, события, расписания) или когда пользователь "
                   "просит найти или проверить информацию в сети. Не выдумывай факты и ссылки — опирайся на "
                   "результаты инструментов. Если брал данные из сети, коротко укажи источник ссылкой в конце.")
    messages = [{"role": "system", "content": system}, *history]
    draft_id = random.randint(1, 2**31 - 1)
    state = {"draft": edit_target is None, "ph": edit_target}  # правка на месте — без черновиков

    async def show(txt: str, interval: float, t: list, raw: bool = False):
        if time.monotonic() - t[0] < (interval if state["draft"] else max(interval, 1.3)):
            return
        t[0] = time.monotonic()
        if state["draft"]:  # нативная плавная печать (sendMessageDraft)
            try:
                return await msg.bot.send_message_draft(chat_id=msg.chat.id, draft_id=draft_id, text=txt if raw else render(txt))
            except Exception as e:
                log.warning("sendMessageDraft недоступен, переключаюсь на правки: %s", e)
                state["draft"] = False
        if state["ph"] is None:
            state["ph"] = await msg.answer("▌")
        try:
            await (state["ph"].edit_text(txt) if raw else state["ph"].edit_text(txt + " ▌", parse_mode=None))
        except TelegramBadRequest:
            pass

    t = [0.0]
    if inbox and last is None:
        await show("<i>Смотрю переписки…</i>", 0, t, raw=True)
    elif c.think and last is None:
        await show("<i>Думаю…</i>", 0, t, raw=True)

    text = ""
    for step in range(TOOL_ROUNDS + 1):
        kw = {"model": model, "messages": messages, "stream": True,
              "max_tokens": INBOX_MAX_TOKENS if inbox else 1500}
        if use_tools:
            kw["tools"] = TOOLS
            kw["tool_choice"] = "none" if step == TOOL_ROUNDS else "auto"
        try:
            stream = await llm.chat.completions.create(**kw)
        except Exception as e:
            # модель/провайдер не поддерживает инструменты — отвечаем без интернета
            if use_tools and step == 0 and "tool" in str(e).lower():
                log.warning("инструменты недоступны, отвечаю без интернета: %s", e)
                use_tools = False
                stream = await llm.chat.completions.create(model=model, messages=messages, stream=True,
                                                           max_tokens=1500)
            else:
                raise
        text = ""
        calls: dict = {}
        async for chunk in stream:
            if not chunk.choices:
                continue
            delta = chunk.choices[0].delta
            if delta.content:
                text += delta.content
                await show(text[-3900:], 0.45, t)
            for tc in (getattr(delta, "tool_calls", None) or []):
                idx = tc.index if tc.index is not None else 0
                slot = calls.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                if tc.id:
                    slot["id"] = tc.id
                fn = tc.function
                if fn is not None:
                    if fn.name:
                        slot["name"] += fn.name
                    if fn.arguments:
                        slot["arguments"] += fn.arguments
        if not calls or not use_tools or step == TOOL_ROUNDS:
            break
        ordered = [calls[i] for i in sorted(calls)]
        messages.append({
            "role": "assistant",
            "content": text or "",
            "tool_calls": [{"id": c["id"] or f"call_{i}", "type": "function",
                            "function": {"name": c["name"], "arguments": c["arguments"] or "{}"}}
                           for i, c in enumerate(ordered)],
        })
        t[0] = 0.0
        await show("<i>Ищу в интернете…</i>", 0, t, raw=True)
        for i, c in enumerate(ordered):
            try:
                args = json.loads(c["arguments"] or "{}")
            except Exception:
                args = {}
            if c["name"] == "web_search":
                result = await web_search(str(args.get("query", "")))
            elif c["name"] == "open_url":
                result = await open_url(str(args.get("url", "")))
            else:
                result = f"Неизвестный инструмент: {c['name']}"
            messages.append({"role": "tool", "tool_call_id": c["id"] or f"call_{i}", "content": result[:6000]})
        t[0] = 0.0
    return text.strip(), state["ph"]


PANEL_MENU, PANEL_NEW = {"Меню", "⚙️ Меню"}, {"Новый диалог", "🗑 Новый диалог"}


def panel(icons: bool) -> ReplyKeyboardMarkup:
    """Закреплённая панель под полем ввода: меню всегда под рукой."""
    if icons:
        row = [KeyboardButton(text="Меню", icon_custom_emoji_id=EMOJI_IDS.get("spark", ICON["all"])),
               KeyboardButton(text="Новый диалог", icon_custom_emoji_id=ICON["new"])]
    else:
        row = [KeyboardButton(text="⚙️ Меню"), KeyboardButton(text="🗑 Новый диалог")]
    return ReplyKeyboardMarkup(keyboard=[row], resize_keyboard=True, is_persistent=True,
                               input_field_placeholder="Спроси что угодно…")


async def send_panel(msg: Message, c: Chat, text: str = "Меню всегда под рукой ↓"):
    for icons in (True, False):
        try:
            await msg.answer(text, reply_markup=panel(icons))
            break
        except TelegramBadRequest as e:
            log.warning("панель (icons=%s) не отправилась: %s", icons, e)
    c.kb = True
    await store.save(msg.chat.id, c)


@dp.message(F.text.in_(PANEL_MENU | PANEL_NEW))
async def on_panel(msg: Message):
    if not allowed(msg.from_user):
        return
    c = await store.get(msg.chat.id)
    if msg.text in PANEL_NEW:
        c.history.clear()
        await store.save(msg.chat.id, c)
        await msg.answer(f"{em('ok', '🧹')} Контекст очищен.")
    else:
        await show_menu(msg, c)


@dp.message(F.text & ~F.text.startswith("/"))
async def chat(msg: Message):
    if not allowed(msg.from_user):
        return
    for hook in HOOKS:
        if await hook(msg):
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


async def respond(msg: Message, user_text: str, last=None, model=None, append: bool = True, hint: str = "", edit_target=None):
    c = await store.get(msg.chat.id)
    if append:
        c.history.append({"role": "user", "content": user_text})
    while c.history and c.history[0]["role"] != "user":
        c.history.pop(0)
    if hint and last is None:  # «короче» / «подробнее»: подсказка только для этого запроса, в историю не пишем
        last = {"role": "user", "content": c.history[-1]["content"] + hint}
    last_user = c.history[-1]["content"] if c.history and isinstance(c.history[-1]["content"], str) else ""
    inbox_answer = c.mode == "inbox" or bool(INBOX_RE.search(last_user))  # особые кнопки под ответом о переписках
    placeholder = None
    try:
        text, placeholder = await ask(c, msg, last, model, edit_target)
        if not text:
            raise RuntimeError("empty answer")
    except Exception:
        log.exception("LLM error")
        if append:
            c.history.pop()
        await store.save(msg.chat.id, c)
        err = "⚠️ Ошибка при обращении к ИИ, попробуй ещё раз."
        await (placeholder.edit_text(err, parse_mode=None) if placeholder else msg.answer(err, parse_mode=None))
        return
    c.history.append({"role": "assistant", "content": text})
    await store.save(msg.chat.id, c)
    parts = split_html_safe(text)
    with_actions = last is None or bool(hint)  # к ответам по фото кнопки не добавляем: картинка в истории не хранится
    for i, part in enumerate(parts):
        edit = placeholder is not None and i == 0
        is_last = i == len(parts) - 1 and with_actions
        # все ответы — красивой Rich-карточкой (sendRichMessage), с откатом на обычный HTML
        rich = InputRichMessage(html=rich_html(part))
        for icons in (True, False):
            try:
                kw = {"reply_markup": actions(icons, inbox_answer)} if is_last else {}
                if edit:
                    await placeholder.edit_text(rich_message=rich, **kw)
                else:
                    await msg.answer_rich(rich, **kw)
                break
            except Exception as e:
                if "not modified" in str(e):
                    break
                log.warning("Rich-сообщение (icons=%s) не отправилось: %s", icons, e)
        else:  # Rich API недоступен — шлём как обычный HTML-ответ
            rich = None
        if rich is not None:
            continue
        # каскад: HTML+премиум-иконки -> HTML+обычные эмодзи -> простой текст
        for html_mode, icons in ((True, True), (True, False), (False, False)):
            try:
                kw = {"reply_markup": actions(icons, inbox_answer)} if is_last else {}
                body = render(part) if html_mode else part
                pm = {} if html_mode else {"parse_mode": None}
                await (placeholder.edit_text(body, **kw, **pm) if edit else msg.answer(body, **kw, **pm))
                break
            except TelegramBadRequest as e:
                if "not modified" in str(e):
                    break
                log.warning("отправка (html=%s, icons=%s) не удалась: %s", html_mode, icons, e)
    if not c.kb:
        await send_panel(msg, c)
