"""Доступ агента в интернет: веб-поиск (Bing, запасной — DuckDuckGo Lite) и чтение страниц."""
import base64
import html
import ipaddress
import json
import os
import re
import socket
from urllib.parse import parse_qs, unquote, urlparse

import aiohttp

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
TIMEOUT = float(os.getenv("WEB_TIMEOUT", "12"))
MAX_PAGE_CHARS = int(os.getenv("WEB_PAGE_CHARS", "4000"))
MAX_RESULTS = int(os.getenv("WEB_MAX_RESULTS", "5"))


def _clean(s: str) -> str:
    return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", s))).strip()


async def _get(url: str, params: dict | None = None) -> tuple[int, str, str]:
    timeout = aiohttp.ClientTimeout(total=TIMEOUT)
    async with aiohttp.ClientSession(headers={"User-Agent": UA, "Accept-Language": "ru,en;q=0.8"}, timeout=timeout) as s:
        async with s.get(url, params=params) as r:
            return r.status, r.headers.get("content-type", ""), await r.text(errors="replace")


def _ddg_url(href: str) -> str:
    href = html.unescape(href)
    if href.startswith("//"):
        href = "https:" + href
    if "duckduckgo.com/l/" in href:
        got = parse_qs(urlparse(href).query).get("uddg")
        if got:
            return got[0]
    return href


async def _search_ddg(query: str) -> list[tuple[str, str, str]]:
    status, _, body = await _get("https://lite.duckduckgo.com/lite/", {"q": query})
    if status != 200:
        return []
    links = re.findall(r"<a[^>]+href=[\"']([^\"']+)[\"'][^>]*class=[\"']result-link[\"'][^>]*>(.*?)</a>", body, re.S)
    snippets = re.findall(r"class=[\"']result-snippet[\"'][^>]*>(.*?)</td>", body, re.S)
    out = []
    for i, (href, title) in enumerate(links[:MAX_RESULTS]):
        snip = _clean(snippets[i]) if i < len(snippets) else ""
        out.append((_clean(title), _ddg_url(href), snip))
    return out


def _bing_url(href: str) -> str:
    """Bing прячет настоящий адрес в редирект bing.com/ck/a?…&u=a1<base64url>."""
    href = html.unescape(href)
    if "bing.com/ck/a" in href:
        got = parse_qs(urlparse(href).query).get("u", [""])[0]
        if got.startswith("a1"):
            s = got[2:]
            try:
                real = base64.urlsafe_b64decode(s + "=" * (-len(s) % 4)).decode("utf-8", "replace")
                if real.startswith(("http://", "https://")):
                    return real
            except Exception:
                pass
    return href


async def _search_bing(query: str) -> list[tuple[str, str, str]]:
    status, _, body = await _get("https://www.bing.com/search", {"q": query, "setlang": "ru"})
    if status != 200:
        return []
    out = []
    for block in re.findall(r"<li class=\"b_algo\".*?</li>", body, re.S)[:MAX_RESULTS]:
        m = re.search(r"<h2[^>]*>\s*<a[^>]+href=\"([^\"]+)\"[^>]*>(.*?)</a>", block, re.S)
        if not m:
            continue
        snip = re.search(r"<p[^>]*>(.*?)</p>", block, re.S)
        url = _bing_url(m.group(1)) or unquote(html.unescape(m.group(1)))
        out.append((_clean(m.group(2)), url, _clean(snip.group(1)) if snip else ""))
    return out


async def web_search(query: str, max_results: int = MAX_RESULTS) -> str:
    """Текст для модели: список результатов поиска (заголовок, ссылка, описание)."""
    query = (query or "").strip()[:300]
    if not query:
        return "Пустой поисковый запрос."
    results: list[tuple[str, str, str]] = []
    errors = []
    for name, fn in (("bing", _search_bing), ("ddg", _search_ddg)):
        try:
            results = await fn(query)
            if results:
                break
        except Exception as e:  # сеть/парсинг — пробуем следующий источник
            errors.append(f"{name}: {e}")
    if not results:
        log_tail = (" (" + "; ".join(errors) + ")") if errors else ""
        return f"По запросу «{query}» ничего не найдено{log_tail}. Попробуй переформулировать запрос."
    lines = []
    for i, (title, url, snip) in enumerate(results[:max_results], 1):
        lines.append(f"{i}. {title}\n   {url}\n   {snip[:300]}")
    return "\n".join(lines)


def _check_url(url: str) -> str:
    """Пропускаем только публичные http(s)-адреса (защита от SSRF на localhost/внутреннюю сеть)."""
    p = urlparse(url.strip())
    if p.scheme not in ("http", "https") or not p.hostname:
        raise ValueError("Нужна ссылка вида http(s)://…")
    host = p.hostname
    try:
        infos = socket.getaddrinfo(host, None)
    except Exception:
        raise ValueError("Не удалось найти домен")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
            raise ValueError("Доступ к локальным и внутренним адресам запрещён")
    return p.geturl()


def _page_text(raw: str, content_type: str) -> str:
    if "json" in content_type:
        try:
            return json.dumps(json.loads(raw), ensure_ascii=False)[:MAX_PAGE_CHARS]
        except Exception:
            return raw[:MAX_PAGE_CHARS]
    if "html" not in content_type and "xml" not in content_type:
        return re.sub(r"\n{3,}", "\n\n", raw).strip()[:MAX_PAGE_CHARS]
    raw = re.sub(r"(?is)<(script|style|noscript|svg|template|head)[^>]*>.*?</\1>", " ", raw)
    raw = re.sub(r"(?i)<br\s*/?>", "\n", raw)
    raw = re.sub(r"(?i)</(p|div|li|tr|h[1-6]|section|article|header|footer|blockquote|pre)>", "\n", raw)
    raw = re.sub(r"(?i)<li[^>]*>", "\n• ", raw)
    text = _clean_lines(html.unescape(re.sub(r"<[^>]+>", " ", raw)))
    return text[:MAX_PAGE_CHARS]


def _clean_lines(s: str) -> str:
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in s.splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(ln for ln in lines if ln)).strip()


async def open_url(url: str) -> str:
    """Текст веб-страницы (очищенный от HTML), обрезанный до MAX_PAGE_CHARS."""
    try:
        url = _check_url(url)
    except ValueError as e:
        return f"Не удалось открыть ссылку: {e}"
    try:
        status, ctype, body = await _get(url)
    except Exception as e:
        return f"Не удалось открыть страницу: {e}"
    if status >= 400:
        return f"Страница вернула ошибку {status}."
    text = _page_text(body, ctype)
    if not text:
        return "На странице нет читаемого текста."
    return f"Источник: {url}\n{text}"
