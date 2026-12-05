"""Vercel: вебхук Telegram."""
import hmac
import os

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import Update
from fastapi import FastAPI, HTTPException, Request

from bot.core import dp
from bot.store import store

app = FastAPI()
TOKEN = os.environ.get("BOT_TOKEN", "")
SECRET = os.environ.get("WEBHOOK_SECRET", "")


def make_bot() -> Bot:
    return Bot(TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))


@app.get("/api/health")
async def health():
    return {"ok": True}


@app.get("/api/setup")
async def setup(request: Request, key: str = ""):
    """Один раз открыть в браузере: /api/setup?key=<WEBHOOK_SECRET> — регистрирует вебхук."""
    if not SECRET or not hmac.compare_digest(key, SECRET):
        raise HTTPException(403)
    url = f"https://{request.headers['host']}/api/webhook"
    bot = make_bot()
    try:
        await bot.set_webhook(url, secret_token=SECRET, drop_pending_updates=True)
        return {"webhook": url}
    finally:
        await bot.session.close()


@app.post("/api/webhook")
async def webhook(request: Request):
    got = request.headers.get("x-telegram-bot-api-secret-token", "")
    if not SECRET or not hmac.compare_digest(got, SECRET):
        raise HTTPException(403)
    update = Update.model_validate(await request.json())
    if not await store.first_time(update.update_id):
        return {"ok": True}
    bot = make_bot()
    try:
        await dp.feed_update(bot, update)  # ждём до конца, иначе Vercel заморозит функцию
    finally:
        await bot.session.close()
    return {"ok": True}
