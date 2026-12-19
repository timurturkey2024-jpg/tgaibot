"""Анимированные custom-эмодзи в стиле пака Oyni (тёмный круг, кремовый + коралловый).

В assets/oyni лежат 17 исходных эмодзи пака + сгенерированные дополнительные иконки для бота.
Использование:
  python tools/oyni_pack.py                      # перегенерировать новые TGS в assets/oyni
  python tools/oyni_pack.py --upload             # создать пак в Telegram и вывести ID
  python tools/oyni_pack.py --upload --write-env .env
"""
import argparse
import asyncio
import gzip
import json
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets" / "oyni"

FR = 180
CREAM = [0.9608, 0.9451, 0.9098, 1]   # #F5F1E8
CORAL = [1.0, 0.4196, 0.2902, 1]      # #FF6B4A
DARK = [0.0863, 0.0863, 0.102, 1]     # #16161A


def K(v):
    return {"a": 0, "k": v}


def P(v):
    return v if isinstance(v, dict) else K(v)


def A(vals, times, ease=True):
    """Ключевые кадры в стиле оригинального пака: ease 0.65/0.35."""
    keys = []
    for i, (t, v) in enumerate(zip(times, vals)):
        s = list(v) if isinstance(v, (list, tuple)) else [v]
        kf = {"t": t, "s": s}
        if ease and i < len(times) - 1:
            kf["o"] = {"x": [0.65], "y": [0]}
            kf["i"] = {"x": [0.35], "y": [1]}
        keys.append(kf)
    return {"a": 1, "k": keys}


def gr(items, p=None, s=None, r=None, o=None):
    tr = {"ty": "tr", "p": P(p or [0, 0]), "a": P([0, 0]), "s": P(s or [100, 100]),
          "r": P(r if r is not None else 0), "o": P(o if o is not None else 100)}
    return {"ty": "gr", "it": list(items) + [tr]}


def el(p, size):
    return {"ty": "el", "d": 1, "p": P(p), "s": P(size)}


def rc(p, size, r=0):
    return {"ty": "rc", "d": 1, "p": P(p), "s": P(size), "r": P(r)}


def sh(verts, closed=False):
    pts = [[float(x), float(y)] for x, y in verts]
    z = [[0, 0] for _ in pts]
    return {"ty": "sh", "ks": {"a": 0, "k": {"c": closed, "v": pts, "i": z, "o": z}}}


def fl(c, o=100):
    return {"ty": "fl", "c": K(c), "o": K(o), "r": 1}


def st(c, w, o=100):
    return {"ty": "st", "c": K(c), "o": K(o), "w": K(w), "lc": 2, "lj": 2}


def tm(e):
    return {"ty": "tm", "s": K(0), "e": P(e), "o": K(0), "m": 1}


def layer(ind, shapes=None, ty=4, parent=None, p=None, s=None, r=None, o=None):
    ks = {
        "o": P(o if o is not None else 100),
        "r": P(r if r is not None else 0),
        "p": P(p if p is not None else ([0, 0, 0] if parent else [256, 256, 0])),
        "a": K([0, 0, 0]),
        "s": P(s if s is not None else [100, 100, 100]),
    }
    d = {"ddd": 0, "sr": 1, "ao": 0, "ip": 0, "op": FR, "st": 0, "bm": 0, "ind": ind, "ty": ty, "ks": ks}
    if ty == 4:
        d["shapes"] = shapes or []
    if parent:
        d["parent"] = parent
    return d


def bg(ind):
    return layer(ind, [gr([el([0, 0], [496, 496]), fl(DARK)])])


def star_pts(r, inner):
    return [(0, -r), (inner, -inner), (r, 0), (inner, inner),
            (0, r), (-inner, inner), (-r, 0), (-inner, -inner)]


# ---------------------------------------------------------------- новые иконки
def build_study():
    null = layer(1, ty=3,
                 r=A([0, 0, -5, 5, -4, 0, 0], [0, 30, 38, 50, 62, 80, 180]),
                 s=A([[100, 100, 100], [100, 100, 100], [108, 108, 100], [100, 100, 100]], [0, 40, 48, 60]))
    tassel = layer(2, [
        gr([el([0, 0], [40, 40]), fl(CORAL)], p=[8, 112]),
        gr([sh([(0, 0), (8, 100)]), st(CREAM, 16)]),
    ], parent=1, p=A([[120, -44, 0], [120, -44, 0], [130, -40, 0], [120, -44, 0]], [0, 30, 70, 100]))
    cap = layer(3, [gr([sh([(0, -105), (175, -35), (0, 35), (-175, -35)], closed=True), st(CREAM, 16), fl(CREAM)])],
                parent=1)
    base = layer(4, [gr([rc([0, 60], [160, 76], 30), fl(CREAM)])], parent=1)
    return [null, tassel, cap, base, bg(5)]


def build_write():
    null = layer(1, ty=3,
                 p=A([[256, 256, 0], [256, 256, 0], [246, 252, 0], [266, 260, 0], [252, 256, 0], [256, 256, 0]],
                     [0, 24, 44, 64, 84, 104]),
                 r=A([0, 0, -12, 8, -6, 0, 0], [0, 24, 44, 64, 84, 104, 180]),
                 s=A([[100, 100, 100], [100, 100, 100], [106, 106, 100], [100, 100, 100]], [0, 28, 40, 54]))
    pencil = [
        gr([sh([(-168, -12), (-198, 0), (-168, 12)], closed=True), fl(CORAL)]),
        gr([rc([118, 0], [44, 74], 20), fl(CORAL)]),
        gr([rc([92, 0], [12, 74], 6), fl(DARK)]),
        gr([sh([(-120, -37), (-198, 0), (-120, 37)], closed=True), st(CREAM, 16), fl(CREAM)]),
        gr([rc([0, 0], [250, 74], 26), fl(CREAM)]),
    ]
    body = layer(2, [gr(pencil, r=-42)], parent=1)
    underline = layer(3, [gr([
        sh([(-106, 150), (106, 150)]),
        tm(A([0, 0, 100, 100], [0, 60, 120, 180])),
        st(CORAL, 26),
    ])], o=A([0, 0, 100, 100, 0], [0, 55, 62, 125, 148]))
    return [null, body, underline, bg(4)]


def build_translate():
    null = layer(1, ty=3,
                 s=A([[100, 100, 100], [100, 100, 100], [108, 108, 100], [100, 100, 100]], [0, 38, 50, 64]),
                 r=A([0, 0, 10, -8, 0], [0, 32, 52, 72, 92]))
    outer = layer(2, [gr([el([0, 0], [256, 256]), st(CREAM, 32)])], parent=1)
    meridian = layer(3, [gr([el([0, 0], [108, 256]), st(CREAM, 24)])], parent=1)
    equator = layer(4, [gr([sh([(-128, 0), (128, 0)]), st(CREAM, 24)])], parent=1)
    dot = layer(5, [gr([el([0, 0], [42, 42]), fl(CORAL)], p=[80, -82],
                       s=A([[100, 100], [100, 100], [145, 145], [100, 100]], [0, 78, 96, 116]))], parent=1)
    return [null, dot, outer, meridian, equator, bg(6)]


def build_inbox():
    null = layer(1, ty=3,
                 p=A([[256, 256, 0], [256, 256, 0], [256, 242, 0], [256, 260, 0], [256, 256, 0]], [0, 34, 54, 74, 94]),
                 s=A([[100, 100, 100], [100, 100, 100], [106, 106, 100], [100, 100, 100]], [0, 40, 50, 62]))
    dot = layer(2, [gr([el([0, 0], [54, 54]), fl(CORAL)])], p=[400, 128, 0],
                s=A([[100, 100, 100], [100, 100, 100], [0, 0, 100], [0, 0, 100], [136, 136, 100], [100, 100, 100]],
                    [0, 78, 94, 110, 126, 142]))
    flap = layer(3, [gr([sh([(-134, -72), (0, 20), (134, -72)]), st(DARK, 24)])], parent=1)
    body = layer(4, [gr([rc([0, 4], [300, 220], 48), fl(CREAM)])], parent=1)
    return [null, dot, flap, body, bg(5)]


def build_spark():
    null = layer(1, ty=3,
                 r=A([0, 16, -10, 0], [0, 30, 58, 88]),
                 s=A([[100, 100, 100], [100, 100, 100], [112, 112, 100], [94, 94, 100], [100, 100, 100]],
                     [0, 24, 42, 62, 84]))
    main = layer(2, [gr([sh(star_pts(132, 34), closed=True), st(CREAM, 14), fl(CREAM)])], parent=1)
    small = layer(3, [gr([sh(star_pts(48, 12), closed=True), fl(CORAL)])], p=[396, 128, 0],
                  r=A([0, 0, 120, 120], [0, 96, 116, 180]),
                  s=A([[100, 100, 100], [100, 100, 100], [0, 0, 100], [0, 0, 100], [134, 134, 100], [100, 100, 100]],
                      [0, 64, 80, 96, 112, 128]))
    return [null, small, main, bg(4)]


def build_ok():
    null = layer(1, ty=3,
                 s=A([[62, 62, 100], [62, 62, 100], [118, 118, 100], [100, 100, 100], [100, 100, 100]],
                     [0, 24, 44, 58, 180]))
    check = layer(2, [gr([
        sh([(-94, 4), (-26, 72), (104, -76)]),
        tm(A([0, 0, 100, 100], [0, 28, 84, 180])),
        st(CREAM, 48),
    ])], parent=1)
    dot = layer(3, [gr([el([0, 0], [54, 54]), fl(CORAL)])], p=[398, 128, 0],
                s=A([[100, 100, 100], [100, 100, 100], [0, 0, 100], [0, 0, 100], [136, 136, 100], [100, 100, 100]],
                    [0, 80, 96, 112, 128, 144]))
    return [null, dot, check, bg(4)]


def build_math():
    null = layer(1, ty=3,
                 s=A([[100, 100, 100], [100, 100, 100], [106, 106, 100], [100, 100, 100]], [0, 40, 50, 64]),
                 r=A([0, 0, -3, 3, 0], [0, 40, 56, 74, 96]))
    layers = [null]
    ind = 2
    for i, (x, y) in enumerate(((-52, 6), (0, 6), (52, 6), (-52, 62), (0, 62), (52, 62))):
        layers.append(layer(ind, [gr([el([0, 0], [34, 34]), fl(CORAL)])], parent=1, p=[x, y, 0],
                            s=A([[100, 100, 100], [100, 100, 100], [140, 140, 100], [100, 100, 100], [100, 100, 100]],
                                [0, 36 + i * 8, 52 + i * 8, 68 + i * 8, 180])))
        ind += 1
    accent = layer(ind, [gr([rc([0, 0], [74, 14], 7), fl(CORAL)])], parent=1, p=[0, -72, 0])
    screen = layer(ind + 1, [gr([rc([0, 0], [150, 58], 16), fl(DARK)])], parent=1, p=[0, -72, 0])
    body = layer(ind + 2, [gr([rc([0, 0], [210, 250], 44), fl(CREAM)])], parent=1)
    return layers + [accent, screen, body, bg(ind + 3)]


def build_wait():
    null = layer(1, ty=3, r=A([0, 0, -10, 9, -5, 0, 0], [0, 28, 50, 72, 94, 116, 180]))
    clapper = layer(2, [gr([el([0, 0], [52, 52]), fl(CORAL)])], parent=1,
                    p=A([[0, 108, 0], [0, 108, 0], [10, 112, 0], [-10, 112, 0], [0, 108, 0]], [0, 28, 50, 72, 94]))
    knob = layer(3, [gr([el([0, -124], [38, 38]), fl(CREAM)])], parent=1)
    rim = layer(4, [gr([rc([0, 78], [240, 36], 18), fl(CREAM)])], parent=1)
    bell = layer(5, [gr([el([0, -38], [200, 190]), rc([0, 16], [200, 130], 64), fl(CREAM)])], parent=1)
    return [null, clapper, knob, rim, bell, bg(6)]


def build_today():
    null = layer(1, ty=3,
                 p=A([[256, 256, 0], [256, 256, 0], [256, 242, 0], [256, 260, 0], [256, 256, 0]], [0, 34, 54, 74, 94]),
                 s=A([[100, 100, 100], [100, 100, 100], [106, 106, 100], [100, 100, 100]], [0, 40, 50, 62]))
    today_dot = layer(2, [gr([el([0, 0], [32, 32]), fl(CORAL)])], parent=1, p=[-70, 8, 0],
                      s=A([[100, 100, 100], [100, 100, 100], [145, 145, 100], [100, 100, 100]], [0, 82, 100, 120]))
    dots = layer(3, [gr([el([x, y], [30, 30]), fl(DARK)]) for x, y in
                     ((0, 8), (70, 8), (-70, 62), (0, 62), (70, 62))], parent=1)
    rings = layer(4, [gr([rc([0, 0], [24, 64], 12), fl(CREAM)], p=[-68, -126]),
                      gr([rc([0, 0], [24, 64], 12), fl(CREAM)], p=[68, -126])], parent=1)
    header = layer(5, [gr([rc([0, -58], [230, 44], 14), fl(DARK)])], parent=1)
    body = layer(6, [gr([rc([0, 12], [270, 232], 44), fl(CREAM)])], parent=1)
    return [null, today_dot, dots, rings, header, body, bg(7)]


def build_short():
    null = layer(1, ty=3,
                 s=A([[100, 100, 100], [100, 100, 100], [106, 106, 100], [100, 100, 100]], [0, 36, 48, 62]))
    pivot = layer(2, [gr([el([0, 0], [30, 30]), fl(CORAL)])], parent=1)
    blade_a = layer(3, [gr([
        gr([sh([(-100, 86), (104, -96)]), st(CREAM, 30)]),
        gr([el([-128, 122], [84, 84]), st(CREAM, 24)]),
    ], r=A([-8, 6, -8, 6, -8, 6, -8, -8], [0, 18, 36, 54, 72, 90, 108, 126]))], parent=1)
    blade_b = layer(4, [gr([
        gr([sh([(100, 86), (-104, -96)]), st(CREAM, 30)]),
        gr([el([128, 122], [84, 84]), st(CREAM, 24)]),
    ], r=A([8, -6, 8, -6, 8, -6, 8, 8], [0, 18, 36, 54, 72, 90, 108, 126]))], parent=1)
    return [null, pivot, blade_a, blade_b, bg(5)]


def build_more():
    null = layer(1, ty=3,
                 r=A([0, 0, -7, 7, -3, 0, 0], [0, 28, 46, 64, 82, 100, 180]),
                 s=A([[100, 100, 100], [100, 100, 100], [108, 108, 100], [100, 100, 100]], [0, 36, 48, 62]))
    plus = layer(2, [gr([
        gr([rc([0, 0], [84, 26], 13), fl(CORAL)]),
        gr([rc([0, 0], [26, 84], 13), fl(CORAL)]),
    ], p=[-20, -20], s=A([[100, 100], [100, 100], [135, 135], [100, 100]], [0, 78, 98, 118]))], parent=1)
    lens = layer(3, [
        gr([el([0, 0], [200, 200]), st(CREAM, 30)], p=[-20, -20]),
        gr([sh([(58, 58), (130, 130)]), st(CREAM, 34)]),
    ], parent=1)
    return [null, plus, lens, bg(4)]


NEW = {
    "study": build_study, "write": build_write, "translate": build_translate, "inbox": build_inbox,
    "spark": build_spark, "ok": build_ok, "math": build_math, "wait": build_wait,
    "today": build_today, "short": build_short, "more": build_more,
}

# все эмодзи пака: ключ -> (эмодзи для вставки, подпись)
PACK = {
    "angry": ("😠", "Злость"), "blocked": ("🔒", "Заблокировано"), "chats": ("💬", "Чаты"),
    "code": ("💻", "Код"), "doc": ("📄", "Документ"), "dots": ("⏳", "Загрузка"),
    "github": ("🐙", "Гитхаб"), "limit": ("🔋", "Лимит"), "photo": ("🖼", "Фото"),
    "premium_pro": ("💎", "Премиум"), "price": ("🏷", "Цена"), "reject": ("❌", "Отказ"),
    "reset": ("🔄", "Сброс"), "sad": ("😢", "Грусть"), "solve": ("🧮", "Решение"),
    "surprised": ("😲", "Удивление"), "think": ("🤖", "Размышление"),
    # сгенерированные дополнительные
    "study": ("🎓", "Учёба"), "write": ("✍️", "Тексты"), "translate": ("🌍", "Перевод"),
    "inbox": ("📬", "Входящие"), "spark": ("✨", "Искра"), "ok": ("✅", "Готово"),
    "math": ("🧮", "Математика"), "wait": ("🔔", "Ждут ответа"), "today": ("📅", "Сегодня"),
    "short": ("✂️", "Короче"), "more": ("🔍", "Подробнее"),
}


def compose(key: str, layers: list) -> dict:
    return {"tgs": 1, "v": "5.5.2", "fr": 60, "ip": 0, "op": FR, "w": 512, "h": 512,
            "ddd": 0, "assets": [], "layers": layers}


def generate_all(out_dir: Path = ASSETS) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    for key, fn in NEW.items():
        raw = json.dumps(compose(key, fn()), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        tgz = gzip.compress(raw, compresslevel=9, mtime=0)
        (out_dir / f"{key}.tgs").write_bytes(tgz)
        print(f"  {key:10s} {len(tgz):4d} Б")
    missing = [k for k in PACK if not (out_dir / f"{k}.tgs").exists()]
    if missing:
        print("Нет файлов для:", ", ".join(missing))
    print("Готово. Файлы пака:", out_dir)
    return out_dir


# ---------------------------------------------------------------- загрузка в Telegram
def read_env_file(path: Path) -> dict:
    env = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def upsert_env(path: Path, values: dict):
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    out, done = [], set()
    for line in lines:
        m = re.match(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=", line)
        if m:
            k = m.group(1)
            if k in values:
                if k not in done:
                    out.append(f"{k}={values[k]}")
                    done.add(k)
                continue
            if k in ("EMOJI_SPARK", "EMOJI_THINK", "EMOJI_OK") and "EMOJI_IDS" in values:
                out.append("# " + line.lstrip("# ") + "  # заменено пакуем EMOJI_IDS")
                continue
        out.append(line)
    for k, v in values.items():
        if k not in done:
            out.append(f"{k}={values[k]}")
    path.write_text("\n".join(out) + "\n", encoding="utf-8")


def build_mappings(ids: dict) -> dict:
    icon_src = {"all": "chats", "code": "code", "study": "study", "write": "write", "tr": "translate",
                "inbox": "inbox", "deep": "think", "new": "reset", "wait": "wait", "today": "today",
                "short": "short", "long": "more"}
    text_src = {"code": "code", "doc": "doc", "math": "math", "pen": "write", "lock": "blocked",
                "branch": "github", "tag": "price", "no": "reject", "image": "photo", "chat": "chats"}
    emoji_src = {"spark": "spark", "think": "think", "ok": "ok"}
    fmt = lambda m: json.dumps({k: ids[v] for k, v in m.items() if v in ids}, ensure_ascii=False, separators=(",", ":"))
    return {"ICON_IDS": fmt(icon_src), "TEXT_ICON_IDS": fmt(text_src), "EMOJI_IDS": fmt(emoji_src)}


async def _retry(call, *args, tries: int = 5, **kwargs):
    """Повторяет запрос к Telegram, если сработал flood control (retry_after)."""
    from aiogram.exceptions import TelegramRetryAfter
    for attempt in range(1, tries + 1):
        try:
            return await call(*args, **kwargs)
        except TelegramRetryAfter as e:
            wait = int(getattr(e, "retry_after", 60)) + 2
            if attempt == tries:
                raise
            print(f"Flood control: Telegram просит подождать {wait} с (попытка {attempt}/{tries})…", flush=True)
            await asyncio.sleep(wait)


async def upload(env_file: Path, user_id: int, pack_name: str, title: str, recreate: bool, write_env: str):
    from aiogram import Bot
    from aiogram.exceptions import TelegramBadRequest
    from aiogram.types import FSInputFile, InputSticker

    file_env = read_env_file(env_file)
    token = os.getenv("BOT_TOKEN") or file_env.get("BOT_TOKEN", "")
    if not token:
        raise SystemExit("Нет BOT_TOKEN (переменная окружения или .env).")
    if not user_id:
        raw = os.getenv("ALLOWED_USER_IDS") or file_env.get("ALLOWED_USER_IDS", "")
        nums = [int(x) for x in raw.split(",") if x.strip().isdigit()]
        if not nums:
            raise SystemExit("Укажи --user-id <твой Telegram ID> (владелец пака).")
        user_id = nums[0]

    generate_all()
    keys = list(PACK.keys())
    paths = {k: ASSETS / f"{k}.tgs" for k in keys}
    missing = [k for k, p in paths.items() if not p.exists()]
    if missing:
        raise SystemExit("Не хватает файлов: " + ", ".join(missing))

    bot = Bot(token)
    try:
        me = await bot.get_me()
        short = re.sub(r"[^A-Za-z0-9_]", "_", pack_name).strip("_") or "oyni_bot"
        full_name = f"{short}_by_{me.username}"
        if len(full_name) > 64:
            raise SystemExit("Слишком длинное имя пака.")
        existing = None
        try:
            existing = await _retry(bot.get_sticker_set, full_name)
        except TelegramBadRequest:
            pass
        if existing and recreate:
            await _retry(bot.delete_sticker_set, full_name)
            existing = None
            print("Старый пак удалён.")
        if existing:
            print(f"Пак уже есть: https://t.me/addemoji/{full_name} — беру ID из него (пересоздать: --recreate)")
        else:
            stickers = [InputSticker(sticker=FSInputFile(paths[k]), format="animated", emoji_list=[PACK[k][0]])
                        for k in keys]
            await _retry(bot.create_new_sticker_set, user_id=user_id, name=full_name, title=title[:64],
                         stickers=stickers, sticker_type="custom_emoji", needs_repainting=False)
            existing = await _retry(bot.get_sticker_set, full_name)
            print(f"Пак создан: https://t.me/addemoji/{full_name}")
        ids = {}
        for key, sticker in zip(keys, existing.stickers):
            if sticker.custom_emoji_id:
                ids[key] = sticker.custom_emoji_id
        values = build_mappings(ids)
        print("\nДобавь в .env (или запусти с --write-env .env):")
        for k, v in values.items():
            print(f"{k}={v}")
        if write_env:
            upsert_env(Path(write_env), values)
            print(f"\nЗаписано в {write_env}. Перезапусти бота: docker compose up -d")
    finally:
        await bot.session.close()


def main():
    ap = argparse.ArgumentParser(description="Анимированные custom-эмодзи Oyni для tgaibot")
    ap.add_argument("--upload", action="store_true", help="создать пак в Telegram и получить ID")
    ap.add_argument("--user-id", type=int, default=0, help="Telegram ID владельца пака")
    ap.add_argument("--name", default="oyni_bot", help="короткое имя пака (латиница)")
    ap.add_argument("--title", default="Oyni — Нейро", help="название пака")
    ap.add_argument("--recreate", action="store_true", help="пересоздать существующий пак")
    ap.add_argument("--env-file", default=str(ROOT / ".env"), help="файл с BOT_TOKEN")
    ap.add_argument("--write-env", default="", help="куда записать ICON_IDS/TEXT_ICON_IDS/EMOJI_IDS")
    args = ap.parse_args()
    if args.upload:
        asyncio.run(upload(Path(args.env_file), args.user_id, args.name, args.title, args.recreate, args.write_env))
    else:
        print("Генерирую новые TGS:")
        generate_all()


if __name__ == "__main__":
    main()
