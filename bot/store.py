"""Состояние чатов. Память (VPS/локально) или Upstash Redis (Vercel)."""
import json
import os

import aiohttp

HISTORY_LEN = int(os.getenv("HISTORY_LEN", "20"))
URL = os.getenv("UPSTASH_REDIS_REST_URL") or os.getenv("KV_REST_API_URL")
TOKEN = os.getenv("UPSTASH_REDIS_REST_TOKEN") or os.getenv("KV_REST_API_TOKEN")
TTL = 60 * 60 * 24 * 30


class Chat:
    def __init__(self, history=None, mode="all", think=False):
        self.history: list = history or []
        self.mode = mode
        self.think = think

    def trim(self):
        self.history = self.history[-HISTORY_LEN:]


class Store:
    def __init__(self):
        self._mem: dict[int, str] = {}
        self._seen: set[int] = set()

    async def _redis(self, *cmd):
        async with aiohttp.ClientSession() as s:
            async with s.post(URL, json=list(cmd), headers={"Authorization": f"Bearer {TOKEN}"}) as r:
                return (await r.json()).get("result")

    async def get(self, chat_id: int) -> Chat:
        raw = await self._redis("GET", f"chat:{chat_id}") if URL else self._mem.get(chat_id)
        return Chat(**json.loads(raw)) if raw else Chat()

    async def save(self, chat_id: int, c: Chat):
        c.trim()
        raw = json.dumps({"history": c.history, "mode": c.mode, "think": c.think}, ensure_ascii=False)
        if URL:
            await self._redis("SET", f"chat:{chat_id}", raw, "EX", TTL)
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
