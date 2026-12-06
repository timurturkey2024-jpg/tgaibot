"""Состояние чатов. Память (VPS/локально) или Upstash Redis (Vercel)."""
import asyncio
import json
import logging
import os
import sqlite3

import aiohttp

HISTORY_LEN = int(os.getenv("HISTORY_LEN", "20"))
URL = os.getenv("UPSTASH_REDIS_REST_URL") or os.getenv("KV_REST_API_URL")
TOKEN = os.getenv("UPSTASH_REDIS_REST_TOKEN") or os.getenv("KV_REST_API_TOKEN")
TTL = 60 * 60 * 24 * 30


class Chat:
    def __init__(self, history=None, mode="all", think=False, kb=False):
        self.history: list = history or []
        self.mode = mode
        self.think = think
        self.kb = kb  # закреплённая панель внизу уже отправлена

    def trim(self):
        self.history = self.history[-HISTORY_LEN:]


class Store:
    def __init__(self):
        self._mem: dict[int, str] = {}
        self._seen: set[int] = set()
        self._db = None
        if not URL:  # локально/на VPS: файл SQLite (в Docker лежит в томе ./data)
            try:
                path = os.getenv("DB_PATH", "data/bot.db")
                os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
                self._db = sqlite3.connect(path, check_same_thread=False)
                self._db.execute("CREATE TABLE IF NOT EXISTS chats (chat_id INTEGER PRIMARY KEY, data TEXT NOT NULL)")
                self._db.commit()
            except Exception:
                logging.getLogger("tgaibot").exception("SQLite недоступен, использую память")
                self._db = None

    def _sql_get(self, chat_id):
        row = self._db.execute("SELECT data FROM chats WHERE chat_id=?", (chat_id,)).fetchone()
        return row[0] if row else None

    def _sql_set(self, chat_id, raw):
        self._db.execute("INSERT INTO chats(chat_id, data) VALUES(?, ?) "
                         "ON CONFLICT(chat_id) DO UPDATE SET data=excluded.data", (chat_id, raw))
        self._db.commit()

    async def _redis(self, *cmd):
        async with aiohttp.ClientSession() as s:
            async with s.post(URL, json=list(cmd), headers={"Authorization": f"Bearer {TOKEN}"}) as r:
                return (await r.json()).get("result")

    async def get(self, chat_id: int) -> Chat:
        if URL:
            raw = await self._redis("GET", f"chat:{chat_id}")
        elif self._db:
            raw = await asyncio.to_thread(self._sql_get, chat_id)
        else:
            raw = self._mem.get(chat_id)
        return Chat(**json.loads(raw)) if raw else Chat()

    async def save(self, chat_id: int, c: Chat):
        c.trim()
        raw = json.dumps({"history": c.history, "mode": c.mode, "think": c.think, "kb": c.kb}, ensure_ascii=False)
        if URL:
            await self._redis("SET", f"chat:{chat_id}", raw, "EX", TTL)
        elif self._db:
            await asyncio.to_thread(self._sql_set, chat_id, raw)
        else:
            self._mem[chat_id] = raw

    async def first_time(self, update_id: int) -> bool:
        """Защита от повторной доставки вебхука Telegram."""
        if URL:
            return await self._redis("SET", f"upd:{update_id}", 1, "NX", "EX", 600) == "OK"
        if update_id in self._seen:
            return False
        self._seen.add(update_id)
        return True


store = Store()
