"""Business-режим: бот подключён к аккаунту владельца и помогает отвечать клиентам в личных чатах."""
import html
import os
import re
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from collections import defaultdict, deque

from aiogram import Bot, F
from aiogram.filters import Command, CommandObject
from aiogram.types import BusinessConnection, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from . import core
from .core import MODEL_FAST, allowed, dp, llm, log
from .store import store

HUMAN = "[[HUMAN]]"
BIZ_PROMPT = (
    "Ты отвечаешь клиентам в личной переписке от имени владельца аккаунта, в его тоне. "
    "Пиши коротко (1–3 предложения), вежливо, на языке клиента, простым текстом: без markdown и списков. "
    "Никогда не выдумывай цены, сроки, адреса и обещания: опирайся только на раздел «Сведения». "
    f"Если данных не хватает или вопрос требует решения владельца (оплата, возврат, жалоба, личное, "
    f"договорённости) — ответь ровно: {HUMAN}. "
    "Если клиент прямо спросит, с кем он общается, честно скажи, что это ИИ-ассистент владельца.\n\n"
)
LOG_DAYS = int(os.getenv("LOG_DAYS", "30"))            # сколько дней хранить журнал
JOURNAL_CHARS = int(os.getenv("JOURNAL_CHARS", "6000"))  # сколько символов журнала отдавать модели (экономия токенов)
JOURNAL_ROWS = int(os.getenv("JOURNAL_ROWS", "300"))
MSG_CHARS = 400                                         # длинные сообщения в журнале обрезаем
TZ = timezone(timedelta(hours=int(os.getenv("UTC_OFFSET", "3"))))  # для времени в сводках
TAKEOVER_SEC = 3600       # после ручного ответа владельца бот молчит в этом чате
MAX_REPLIES_PER_HOUR = 15

_path = os.getenv("DB_PATH", "data/bot.db")
os.makedirs(os.path.dirname(_path) or ".", exist_ok=True)
_db = sqlite3.connect(_path, check_same_thread=False, timeout=10)
_db.executescript("""
CREATE TABLE IF NOT EXISTS biz_conn(conn_id TEXT PRIMARY KEY, user_id INTEGER, user_chat_id INTEGER,
                                    enabled INTEGER, can_reply INTEGER);
CREATE TABLE IF NOT EXISTS biz_settings(user_id INTEGER PRIMARY KEY, mode TEXT NOT NULL DEFAULT 'draft',
                                        persona TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS biz_drafts(id INTEGER PRIMARY KEY AUTOINCREMENT, conn_id TEXT, chat_id INTEGER,
                                      text TEXT, owner_chat_id INTEGER, owner_msg_id INTEGER);
CREATE TABLE IF NOT EXISTS biz_takeover(chat_id INTEGER PRIMARY KEY, ts REAL);
CREATE TABLE IF NOT EXISTS biz_log(id INTEGER PRIMARY KEY AUTOINCREMENT, owner_id INTEGER, chat_id INTEGER, chat_name TEXT,
                                   sender TEXT, from_owner INTEGER, text TEXT, ts REAL, msg_id INTEGER, deleted INTEGER DEFAULT 0,
                                   UNIQUE(chat_id, msg_id));
""")
_db.commit()

esc = html.escape
sent_ids: set = set()                      # (chat_id, message_id) сообщений, отправленных самим ботом
hits: dict = defaultdict(deque)
MODE_TITLES = {"off": "Выкл", "draft": "Черновик", "auto": "Авто"}


# ---------- хранилище ----------
def get_settings(user_id: int):
    r = _db.execute("SELECT mode, persona FROM biz_settings WHERE user_id=?", (user_id,)).fetchone()
    return r or ("draft", "")


def set_setting(user_id: int, field: str, value: str):
    assert field in ("mode", "persona")
    _db.execute("INSERT OR IGNORE INTO biz_settings(user_id) VALUES(?)", (user_id,))
    _db.execute(f"UPDATE biz_settings SET {field}=? WHERE user_id=?", (value, user_id))
    _db.commit()


def save_conn(bc: BusinessConnection):
    can = bc.rights.can_reply if getattr(bc, "rights", None) else bool(getattr(bc, "can_reply", False))
    _db.execute("INSERT OR REPLACE INTO biz_conn VALUES(?,?,?,?,?)",
                (bc.id, bc.user.id, bc.user_chat_id, int(bc.is_enabled), int(bool(can))))
    _db.commit()


async def get_conn(bot: Bot, conn_id: str):
    r = _db.execute("SELECT user_id, user_chat_id, enabled, can_reply FROM biz_conn WHERE conn_id=?", (conn_id,)).fetchone()
    if not r:
        try:
            save_conn(await bot.get_business_connection(conn_id))
        except Exception:
            log.exception("get_business_connection")
            return None
        r = _db.execute("SELECT user_id, user_chat_id, enabled, can_reply FROM biz_conn WHERE conn_id=?", (conn_id,)).fetchone()
    return dict(zip(("user_id", "user_chat_id", "enabled", "can_reply"), r)) if r else None


# ---------- журнал переписок ----------
def content_of(msg: Message):
    text = msg.text or msg.caption
    kind = ("фото" if msg.photo else "голосовое" if msg.voice else "видео" if (msg.video or msg.video_note)
            else "файл" if msg.document else "стикер" if msg.sticker else "аудио" if msg.audio else None)
    if kind:
        return f"[{kind}] {text}" if text else f"[{kind}]"
    return text


def log_message(owner: int, chat_id: int, chat_name: str, sender: str, from_owner: bool, text: str, msg_id: int):
    if not text:
        return
    _db.execute("INSERT OR IGNORE INTO biz_log(owner_id, chat_id, chat_name, sender, from_owner, text, ts, msg_id) "
                "VALUES(?,?,?,?,?,?,?,?)", (owner, chat_id, chat_name, sender, int(from_owner), text, time.time(), msg_id))
    _db.execute("DELETE FROM biz_log WHERE ts < ?", (time.time() - LOG_DAYS * 86400,))  # срок хранения
    _db.commit()


def _fmt(ts: float) -> str:
    return datetime.fromtimestamp(ts, TZ).strftime("%d.%m %H:%M")


def _ago(ts: float, now: float) -> str:
    d = max(0, int(now - ts))
    if d < 60:
        return "только что"
    if d < 3600:
        return f"{d // 60} мин назад"
    if d < 86400:
        return f"{d // 3600} ч назад"
    return f"{d // 86400} дн назад"


def _days_word(days: int) -> str:
    if days % 100 in (11, 12, 13, 14):
        return "дней"
    if days % 10 == 1:
        return "день"
    if days % 10 in (2, 3, 4):
        return "дня"
    return "дней"


def _window(question: str, now: float, days: int = None):
    """Период из вопроса: «сегодня», «вчера», «за неделю», «за месяц» (по умолчанию 7 дней).
    Возвращает (с какого ts, по какой ts, длительность в днях, подпись периода)."""
    if days:
        d = max(1, min(days, LOG_DAYS))
        return now - d * 86400, now + 1, d, f"за {d} {_days_word(d)}"
    q = (question or "").lower()
    midnight = datetime.fromtimestamp(now, TZ).replace(hour=0, minute=0, second=0, microsecond=0)
    if "сегодня" in q or "с утра" in q:
        return midnight.timestamp(), now + 1, 1, "сегодня"
    if "вчера" in q:
        return (midnight - timedelta(days=1)).timestamp(), midnight.timestamp(), 1, "вчера"
    d = LOG_DAYS if ("месяц" in q or "30 дн" in q) else 7
    return now - d * 86400, now + 1, d, f"за {d} {_days_word(d)}"


def _match_chats(owner_id: int, question: str) -> list:
    """Имена из журнала, упомянутые в вопросе («что просил Иван?»). Возвращает chat_id."""
    q = (question or "").lower()
    if not q:
        return []
    rows = _db.execute("SELECT DISTINCT chat_id, chat_name FROM biz_log WHERE owner_id=?", (owner_id,)).fetchall()
    matched = []
    for chat_id, name in rows:
        n = (name or "").strip().lower()
        if len(n) >= 3 and n in q:
            matched.append(chat_id)
            continue
        first = n.split()[0] if n.split() else ""
        stem = first[:-1] if len(first) > 4 and first[-1] in "аяйь" else first
        if len(stem) >= 4 and re.search(rf"(?<![а-яёa-z]){re.escape(stem)}", q):
            matched.append(chat_id)
    return matched


def _waiting(owner_id: int, since: float, limit: int = 8):
    """Чаты, где последнее сообщение за период — не от владельца (ждут ответа)."""
    return _db.execute(
        "SELECT l.chat_name, l.sender, l.text, l.ts FROM biz_log l "
        "JOIN (SELECT chat_id, MAX(id) AS mid FROM biz_log WHERE owner_id=? AND ts>? GROUP BY chat_id) m ON l.id=m.mid "
        "WHERE l.from_owner=0 AND l.ts>? ORDER BY l.ts DESC LIMIT ?",
        (owner_id, since, since, limit),
    ).fetchall()


def journal_text(owner_id: int, days: int = None, max_chars: int = None, question: str = "") -> str:
    """Журнал для режима «Входящие»: сообщения по людям с временем (самые свежие, в пределах лимита).
    Учитывает вопрос: период («сегодня», «вчера», «за неделю») и имя человека."""
    now = time.time()
    max_chars = max_chars or JOURNAL_CHARS
    since, until, days, label = _window(question, now, days)
    only = _match_chats(owner_id, question)
    if only:
        marks = ",".join("?" * len(only))
        rows = _db.execute(
            f"SELECT chat_id, chat_name, sender, from_owner, text, ts, deleted FROM biz_log "
            f"WHERE owner_id=? AND ts>=? AND ts<? AND chat_id IN ({marks}) ORDER BY ts DESC LIMIT ?",
            (owner_id, since, until, *only, JOURNAL_ROWS)).fetchall()
    else:
        rows = _db.execute("SELECT chat_id, chat_name, sender, from_owner, text, ts, deleted FROM biz_log "
                           "WHERE owner_id=? AND ts>=? AND ts<? ORDER BY ts DESC LIMIT ?",
                           (owner_id, since, until, JOURNAL_ROWS)).fetchall()
    if not rows:
        n = _db.execute("SELECT COUNT(*) FROM biz_conn WHERE user_id=? AND enabled=1", (owner_id,)).fetchone()[0]
        if not n:
            return ("Бот НЕ подключён к аккаунту владельца, поэтому доступа к его перепискам нет. Скажи об этом и "
                    "предложи открыть /business и подключить бота (Настройки Telegram → Telegram для бизнеса → Чат-боты).")
        total = _db.execute("SELECT COUNT(*) FROM biz_log WHERE owner_id=?", (owner_id,)).fetchone()[0]
        if not total:
            return ("Бот подключён, но журнал пока пуст: сообщений после подключения ещё не было. Журнал ведётся только "
                    "с момента подключения, прошлые переписки Telegram ботам не отдаёт. Скажи об этом коротко.")
        if only:
            return (f"В журнале нет сообщений от этого человека ({label}). Скажи об этом коротко"
                    + (" и предложи посмотреть за неделю или месяц." if days < LOG_DAYS else "."))
        return (f"Сообщений ({label}) нет, но в журнале есть более старые. Скажи об этом коротко"
                + (" и предложи посмотреть за неделю или месяц." if days < LOG_DAYS else "."))
    first = _db.execute("SELECT MIN(ts) FROM biz_log WHERE owner_id=?", (owner_id,)).fetchone()[0]
    picked, size = [], 0
    for r in rows:
        text = r[4] if len(r[4]) <= MSG_CHARS else r[4][:MSG_CHARS - 1] + "…"
        n = len(text) + 40
        if size + n > max_chars:
            break
        picked.append((*r[:4], text, *r[5:]))
        size += n
    groups: dict = {}
    last_ts: dict = {}
    for chat_id, name, sender, from_owner, text, ts, deleted in reversed(picked):
        who = "Вы" if from_owner else sender
        key = (chat_id, name)
        groups.setdefault(key, []).append(f"[{_fmt(ts)}] {who}: {text}{' (удалено)' if deleted else ''}")
        last_ts[key] = max(last_ts.get(key, 0), ts)
    out = [f"Сейчас: {_fmt(now)}. Журнал ведётся с {_fmt(first)}. Показаны последние сообщения ({label})."]
    if only:
        names = ", ".join(sorted({k[1] or "без имени" for k in groups}))
        out.append(f"Фильтр по человеку: {names}. Показаны только его сообщения и ответы владельца ему.")
    if not only:
        wait = _waiting(owner_id, now - max(days, 7) * 86400)
        if wait:
            items = []
            for name, sender, text, ts in wait:
                short = (text or "").replace("\n", " ")
                if len(short) > 60:
                    short = short[:57] + "…"
                items.append(f"{name or sender or 'без имени'} ({_ago(ts, now)}): «{short}»")
            out.append("Ждут ответа (последнее сообщение в чате не от владельца): " + "; ".join(items))
    for (chat_id, name), lines in groups.items():
        out.append(f"\n### {name or 'Чат ' + str(chat_id)} · {len(lines)} сообщ. · последнее {_fmt(last_ts[(chat_id, name)])}\n"
                   + "\n".join(lines))
    return "\n".join(out)


core.JOURNAL = journal_text
core.HAS_JOURNAL = lambda uid: _db.execute("SELECT 1 FROM biz_conn WHERE user_id=? AND enabled=1", (uid,)).fetchone() is not None
core.BIZ_SETTINGS = lambda msg: show_settings(msg)


# ---------- вспомогательное ----------
def hist_key(chat_id: int) -> int:
    return chat_id + 10**15                # чтобы не пересекаться с обычными диалогами с ботом


async def remember(chat_id: int, role: str, text: str):
    k = hist_key(chat_id)
    c = await store.get(k)
    c.history.append({"role": role, "content": text})
    await store.save(k, c)


def limited(chat_id: int) -> bool:
    q, now = hits[chat_id], time.time()
    while q and now - q[0] > 3600:
        q.popleft()
    if len(q) >= MAX_REPLIES_PER_HOUR:
        return True
    q.append(now)
    return False


async def generate(chat_id: int, persona: str) -> str:
    c = await store.get(hist_key(chat_id))
    hist = c.history[-12:]
    while hist and hist[0]["role"] != "user":
        hist.pop(0)
    system = BIZ_PROMPT + "Сведения:\n" + (persona or "(не заданы — при любом деловом вопросе отвечай " + HUMAN + ")")
    r = await llm.chat.completions.create(model=MODEL_FAST, max_tokens=400,
                                          messages=[{"role": "system", "content": system}, *hist])
    return (r.choices[0].message.content or "").strip()


async def send_to_client(bot: Bot, conn_id: str, chat_id: int, text: str):
    m = await bot.send_message(chat_id, text, business_connection_id=conn_id, parse_mode=None)
    sent_ids.add((chat_id, m.message_id))
    if len(sent_ids) > 5000:
        sent_ids.clear()
    await remember(chat_id, "assistant", text)
    row = _db.execute("SELECT user_id FROM biz_conn WHERE conn_id=?", (conn_id,)).fetchone()
    if row:
        log_message(row[0], chat_id, "", "Вы", True, text, m.message_id)


# ---------- события Telegram ----------
@dp.business_connection()
async def on_connection(bc: BusinessConnection, bot: Bot):
    if not allowed(bc.user):
        return                              # чужие подключения не обслуживаем
    save_conn(bc)
    text = ("✅ Бот подключён к вашему аккаунту. Настройки: /business" if bc.is_enabled
            else "Бот отключён от вашего аккаунта.")
    try:
        await bot.send_message(bc.user_chat_id, text, parse_mode=None)
    except Exception:
        log.exception("notify owner")


@dp.business_message()
async def on_business_message(msg: Message, bot: Bot):
    conn = await get_conn(bot, msg.business_connection_id)
    if not conn or not conn["enabled"]:
        return
    owner = conn["user_id"]
    if ALLOWED_CHECK and owner not in ALLOWED_CHECK:
        return
    text = msg.text or msg.caption
    from_owner = bool(msg.from_user and msg.from_user.id == owner)
    chat_name = msg.chat.full_name or msg.chat.username or str(msg.chat.id)
    sender = "Вы" if from_owner else (msg.from_user.full_name if msg.from_user else chat_name)
    log_message(owner, msg.chat.id, chat_name, sender, from_owner, content_of(msg), msg.message_id)
    if not conn["can_reply"]:
        return                                               # право отвечать не выдано — только журнал
    if from_owner:                                           # написал сам владелец
        if (msg.chat.id, msg.message_id) in sent_ids:
            return
        _db.execute("INSERT OR REPLACE INTO biz_takeover VALUES(?,?)", (msg.chat.id, time.time()))
        _db.commit()
        if text:
            await remember(msg.chat.id, "assistant", text)
        return
    if not text:
        return                                               # пока только текст
    await remember(msg.chat.id, "user", text)
    mode, persona = get_settings(owner)
    if mode == "off":
        return
    t = _db.execute("SELECT ts FROM biz_takeover WHERE chat_id=?", (msg.chat.id,)).fetchone()
    if t and time.time() - t[0] < TAKEOVER_SEC:
        return                                               # владелец сам ведёт этот диалог
    if limited(msg.chat.id):
        return
    name = msg.from_user.full_name if msg.from_user else "Клиент"
    try:
        reply = await generate(msg.chat.id, persona)
    except Exception:
        log.exception("business generate")
        return
    owner_chat = conn["user_chat_id"]
    if not reply or HUMAN in reply:
        await bot.send_message(owner_chat, f"⚠️ Нужен ваш ответ.\n{name}: {text}", parse_mode=None)
    elif mode == "auto":
        await send_to_client(bot, msg.business_connection_id, msg.chat.id, reply)
    else:
        cur = _db.execute("INSERT INTO biz_drafts(conn_id, chat_id, text, owner_chat_id) VALUES(?,?,?,?)",
                          (msg.business_connection_id, msg.chat.id, reply, owner_chat))
        did = cur.lastrowid
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="✅ Отправить", callback_data=f"bz:send:{did}"),
            InlineKeyboardButton(text="⏭ Пропустить", callback_data=f"bz:skip:{did}"),
        ]])
        m = await bot.send_message(
            owner_chat,
            f"💬 <b>{esc(name)}</b>:\n{esc(text)}\n\n✍️ <b>Черновик ответа:</b>\n<blockquote>{esc(reply)}</blockquote>\n"
            "<i>Чтобы отправить свой текст, ответьте (Reply) на это сообщение.</i>", reply_markup=kb)
        _db.execute("UPDATE biz_drafts SET owner_msg_id=? WHERE id=?", (m.message_id, did))
        _db.commit()


ALLOWED_CHECK = core.ALLOWED


@dp.callback_query(F.data.startswith("bz:"))
async def on_draft_button(cb: CallbackQuery, bot: Bot):
    if not allowed(cb.from_user):
        return await cb.answer()
    _, action, did = cb.data.split(":")
    row = _db.execute("SELECT conn_id, chat_id, text FROM biz_drafts WHERE id=?", (did,)).fetchone()
    if not row:
        return await cb.answer("Черновик уже обработан.", show_alert=True)
    conn_id, chat_id, text = row
    status = "⏭ Пропущено"
    if action == "send":
        try:
            await send_to_client(bot, conn_id, chat_id, text)
        except Exception as e:
            log.exception("send draft")
            return await cb.answer(f"Не удалось отправить: {str(e)[:150]}", show_alert=True)
        status = "✅ Отправлено"
    _db.execute("DELETE FROM biz_drafts WHERE id=?", (did,))
    _db.commit()
    await cb.answer(status)
    try:
        await cb.message.edit_text(f"{cb.message.html_text}\n\n{status}", reply_markup=None)
    except Exception:
        pass


async def draft_reply_hook(msg: Message) -> bool:
    """Владелец ответил (Reply) на черновик своим текстом — отправляем его клиенту."""
    r = msg.reply_to_message
    if not r or not msg.text:
        return False
    row = _db.execute("SELECT id, conn_id, chat_id FROM biz_drafts WHERE owner_chat_id=? AND owner_msg_id=?",
                      (msg.chat.id, r.message_id)).fetchone()
    if not row:
        return False
    did, conn_id, chat_id = row
    try:
        await send_to_client(msg.bot, conn_id, chat_id, msg.text)
    except Exception as e:
        log.exception("send custom reply")
        await msg.answer(f"Не удалось отправить: {esc(str(e)[:150])}")
        return True
    _db.execute("DELETE FROM biz_drafts WHERE id=?", (did,))
    _db.commit()
    await msg.answer("✅ Ваш текст отправлен клиенту.")
    return True


core.HOOKS.append(draft_reply_hook)


# ---------- настройки для владельца ----------
def settings_view(user_id: int, link: bool = True):
    mode, persona = get_settings(user_id)
    n = _db.execute("SELECT COUNT(*) FROM biz_conn WHERE user_id=? AND enabled=1", (user_id,)).fetchone()[0]
    text = (
        "💼 <b>Business-режим</b>\nБот помогает отвечать клиентам в ваших личных чатах.\n\n"
        f"Подключение: <b>{'есть' if n else 'нет'}</b>\nРежим: <b>{MODE_TITLES[mode]}</b>\n"
        "<blockquote>Выкл — бот молчит.\nЧерновик — присылает вам вариант, вы отправляете в одно нажатие.\n"
        "Авто — отвечает сам, сложное передаёт вам.</blockquote>\n"
        f"Сведения для ответов (цены, часы, адрес, правила):\n<blockquote>{esc(persona) or 'не заданы'}</blockquote>\n"
        "Задать: <code>/persona ваш текст</code> · очистить: <code>/persona -</code>"
    )
    if not n:
        text += ("\n\n<b>Как подключить:</b> Настройки Telegram → Telegram для бизнеса → Чат-боты → выберите этого бота "
                 "и дайте право отвечать на сообщения. (Business Mode бот включает сам.)")
    rows = [[InlineKeyboardButton(text=("✅ " if mode == k else "") + t, callback_data=f"bm:{k}")
             for k, t in MODE_TITLES.items()]]
    if not n and link:  # открывает настройки Telegram; точный путь к разделу Business у Telegram не документирован
        rows.insert(0, [InlineKeyboardButton(text="🔗 Подключить к аккаунту", url="tg://settings/business")])
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


async def show_settings(msg: Message):
    """Если Telegram отвергнет кнопку-ссылку — показываем настройки без неё."""
    for link in (True, False):
        text, kb = settings_view(msg.from_user.id, link)
        try:
            return await msg.answer(text, reply_markup=kb)
        except Exception as e:
            if not link:
                raise
            log.warning("кнопка подключения отклонена: %s", e)


@dp.message(Command("business"))
async def cmd_business(msg: Message):
    if allowed(msg.from_user):
        await show_settings(msg)


@dp.callback_query(F.data.startswith("bm:"))
async def on_mode(cb: CallbackQuery):
    if not allowed(cb.from_user) or not cb.message:
        return await cb.answer()
    mode = cb.data[3:]
    if mode in MODE_TITLES:
        set_setting(cb.from_user.id, "mode", mode)
    for link in (True, False):
        text, kb = settings_view(cb.from_user.id, link)
        try:
            await cb.message.edit_text(text, reply_markup=kb)
            break
        except Exception:
            pass
    await cb.answer("Авто: бот будет отвечать от вашего имени" if mode == "auto" else MODE_TITLES.get(mode, ""))


@dp.message(Command("persona"))
async def cmd_persona(msg: Message, command: CommandObject):
    if not allowed(msg.from_user):
        return
    arg = (command.args or "").strip()
    if not arg:
        return await msg.answer(f"Сейчас:\n<blockquote>{esc(get_settings(msg.from_user.id)[1]) or 'не заданы'}</blockquote>\n"
                                "Изменить: <code>/persona ваш текст</code>")
    set_setting(msg.from_user.id, "persona", "" if arg == "-" else arg[:2000])
    await msg.answer("Сведения очищены." if arg == "-" else "✅ Сохранено. Бот будет опираться на это в ответах клиентам.")


@dp.edited_business_message()
async def on_edited(msg: Message, bot: Bot):
    new = content_of(msg)
    if new:
        _db.execute("UPDATE biz_log SET text=? WHERE chat_id=? AND msg_id=?", (new + " (изменено)", msg.chat.id, msg.message_id))
        _db.commit()


@dp.deleted_business_messages()
async def on_deleted(ev, bot: Bot):
    for mid in ev.message_ids:
        _db.execute("UPDATE biz_log SET deleted=1 WHERE chat_id=? AND msg_id=?", (ev.chat.id, mid))
    _db.commit()


@dp.message(Command("clearlog"))
async def cmd_clearlog(msg: Message):
    if allowed(msg.from_user):
        n = _db.execute("DELETE FROM biz_log WHERE owner_id=?", (msg.from_user.id,)).rowcount
        _db.commit()
        await msg.answer(f"🗑 Журнал очищен ({n} сообщений).")
