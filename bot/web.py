"""Веб-сервер мини-приложения: статика + JSON API. Каждый запрос подписан Telegram (initData)."""
import hashlib
import hmac
import json
import os
import time
from collections import defaultdict, deque
from urllib.parse import parse_qsl

from aiohttp import web

from . import biz, core

STATIC = os.path.join(os.path.dirname(__file__), "static")
BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
ask_hits: dict = defaultdict(deque)


def check_init_data(init_data: str, token: str, max_age: int = 86400):
    """Проверка подписи Telegram Mini App (HMAC-SHA256). Возвращает dict пользователя или None."""
    try:
        pairs = dict(parse_qsl(init_data, keep_blank_values=True))
        got = pairs.pop("hash", "")
        check = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
        secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
        calc = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
        if not got or not hmac.compare_digest(calc, got):
            return None
        if time.time() - int(pairs.get("auth_date", "0")) > max_age:
            return None
        return json.loads(pairs["user"])
    except Exception:
        return None


@web.middleware
async def auth(request: web.Request, handler):
    if request.path.startswith("/api/"):
        header = request.headers.get("Authorization", "")
        user = check_init_data(header[4:], BOT_TOKEN) if header.startswith("tma ") else None
        if not user:
            return web.json_response({"error": "unauthorized"}, status=401)
        if core.ALLOWED and user["id"] not in core.ALLOWED:
            return web.json_response({"error": "forbidden"}, status=403)
        request["uid"], request["user"] = user["id"], user
    return await handler(request)


def q(sql, *args):
    return biz._db.execute(sql, args).fetchall()


async def me(request):
    uid = request["uid"]
    mode, persona = biz.get_settings(uid)
    connected = bool(q("SELECT 1 FROM biz_conn WHERE user_id=? AND enabled=1", uid))
    n, first = q("SELECT COUNT(*), MIN(ts) FROM biz_log WHERE owner_id=?", uid)[0]
    chats = q("SELECT COUNT(DISTINCT chat_id) FROM biz_log WHERE owner_id=?", uid)[0][0]
    return web.json_response({"id": uid, "name": request["user"].get("first_name", ""), "connected": connected,
                              "mode": mode, "persona": persona, "messages": n, "first_ts": first, "chats": chats,
                              "days": biz.LOG_DAYS})


async def chats(request):
    uid = request["uid"]
    rows = q("SELECT chat_id, MAX(chat_name), MAX(ts), COUNT(*) FROM biz_log WHERE owner_id=? "
             "GROUP BY chat_id ORDER BY MAX(ts) DESC LIMIT 200", uid)
    out = []
    for chat_id, name, last_ts, n in rows:
        last = q("SELECT text, from_owner, deleted FROM biz_log WHERE owner_id=? AND chat_id=? ORDER BY ts DESC LIMIT 1", uid, chat_id)[0]
        out.append({"id": chat_id, "name": name or f"Чат {chat_id}", "ts": last_ts, "count": n,
                    "last": last[0], "mine": bool(last[1]), "deleted": bool(last[2])})
    return web.json_response(out)


async def chat_messages(request):
    uid, chat_id = request["uid"], int(request.match_info["id"])
    rows = q("SELECT id, from_owner, sender, text, ts, deleted FROM biz_log WHERE owner_id=? AND chat_id=? "
             "ORDER BY ts DESC LIMIT 300", uid, chat_id)
    return web.json_response([{"id": r[0], "mine": bool(r[1]), "sender": r[2], "text": r[3], "ts": r[4], "deleted": bool(r[5])}
                              for r in reversed(rows)])


async def search(request):
    uid, term = request["uid"], request.query.get("q", "").strip()[:100]
    if len(term) < 2:
        return web.json_response([])
    like = "%" + term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    rows = q("SELECT chat_id, MAX(chat_name) OVER (PARTITION BY chat_id), sender, text, ts FROM biz_log "
             "WHERE owner_id=? AND text LIKE ? ESCAPE '\\' ORDER BY ts DESC LIMIT 50", uid, like)
    return web.json_response([{"chat_id": r[0], "chat": r[1] or f"Чат {r[0]}", "sender": r[2], "text": r[3], "ts": r[4]} for r in rows])


async def settings(request):
    uid, data = request["uid"], await request.json()
    if data.get("mode") in biz.MODE_TITLES:
        biz.set_setting(uid, "mode", data["mode"])
    if isinstance(data.get("persona"), str):
        biz.set_setting(uid, "persona", data["persona"][:2000])
    return web.json_response({"ok": True})


async def clear(request):
    n = biz._db.execute("DELETE FROM biz_log WHERE owner_id=?", (request["uid"],)).rowcount
    biz._db.commit()
    return web.json_response({"deleted": n})


async def ask(request):
    uid, data = request["uid"], await request.json()
    question = str(data.get("q", "")).strip()[:500]
    if not question:
        return web.json_response({"error": "empty"}, status=400)
    now, hits = time.time(), ask_hits[uid]
    while hits and now - hits[0] > 3600:
        hits.popleft()
    if len(hits) >= 30:
        return web.json_response({"error": "Лимит вопросов в час исчерпан"}, status=429)
    hits.append(now)
    system = (f"{core.MODES['inbox'][2]} {core.BASE}\n\nВ этом режиме следуй шаблону оформления выше: "
              f"без эмодзи и маркеров [[...]].\n\n=== ЖУРНАЛ ===\n{biz.journal_text(uid, question=question)}")
    r = await core.llm.chat.completions.create(model=core.MODEL_INBOX, max_tokens=core.INBOX_MAX_TOKENS, messages=[
        {"role": "system", "content": system}, {"role": "user", "content": question}])
    return web.json_response({"answer": (r.choices[0].message.content or "").strip()})


async def index(request):
    return web.FileResponse(os.path.join(STATIC, "index.html"), headers={"Cache-Control": "no-cache"})


def make_app() -> web.Application:
    app = web.Application(middlewares=[auth])
    app.add_routes([
        web.get("/", index), web.get("/healthz", lambda r: web.json_response({"ok": True})),
        web.get("/api/me", me), web.get("/api/chats", chats), web.get("/api/chats/{id}", chat_messages),
        web.get("/api/search", search), web.post("/api/settings", settings), web.post("/api/clear", clear),
        web.post("/api/ask", ask),
    ])
    return app


async def start(port: int = 8080):
    runner = web.AppRunner(make_app())
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", port).start()
    return runner
