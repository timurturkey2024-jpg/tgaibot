"""Markdown (как пишут LLM) -> Telegram HTML."""
import html
import re


def md_to_html(text: str) -> str:
    stash: list[str] = []

    def keep(s: str) -> str:
        stash.append(s)
        return f"\x00{len(stash) - 1}\x00"

    def fence(m):
        lang = re.sub(r"[^\w+#-]", "", m.group(1) or "")
        cls = f' class="language-{lang}"' if lang else ""
        return keep(f"<pre><code{cls}>{html.escape(m.group(2).strip(chr(10)))}</code></pre>")

    text = re.sub(r"```([^\n`]*)\n(.*?)```", fence, text, flags=re.S)
    text = re.sub(r"`([^`\n]+)`", lambda m: keep(f"<code>{html.escape(m.group(1))}</code>"), text)
    text = html.escape(text, quote=False)
    text = re.sub(r"^#{1,6}\s+(.+)$", r"<b>\1</b>", text, flags=re.M)
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text, flags=re.S)
    text = re.sub(r"__(.+?)__", r"<b>\1</b>", text, flags=re.S)
    text = re.sub(r"(?<![\*\w])\*(?!\s)([^*\n]+?)(?<!\s)\*(?![\*\w])", r"<i>\1</i>", text)
    text = re.sub(r"^\s*[-*]\s+", "• ", text, flags=re.M)
    def quote(m):  # подряд идущие строки "> ..." — одна цитата; длинная сворачивается
        lines = [re.sub(r"^&gt;\s?", "", ln) for ln in m.group(0).strip("\n").split("\n")]
        tag = "blockquote expandable" if len(lines) >= 4 else "blockquote"
        return f"<{tag}>" + "\n".join(lines) + "</blockquote>\n"

    text = re.sub(r"(?:^&gt;.*(?:\n|$))+", quote, text, flags=re.M)
    text = re.sub(r"\|\|(.+?)\|\|", r"<tg-spoiler>\1</tg-spoiler>", text)
    text = re.sub(r"~~(.+?)~~", r"<s>\1</s>", text)
    text = re.sub(
        r"\[([^\]]+)\]\((https?://[^)\s]+)\)",
        lambda m: f'<a href="{m.group(2)}">{m.group(1)}</a>',
        text,
    )
    return re.sub(r"\x00(\d+)\x00", lambda m: stash[int(m.group(1))], text)


def split_html_safe(text: str, limit: int = 3800) -> list[str]:
    """Режем исходный markdown по абзацам, чтобы не ломать теги."""
    parts, cur = [], ""
    for para in text.split("\n\n"):
        if len(cur) + len(para) + 2 > limit and cur:
            parts.append(cur)
            cur = ""
        while len(para) > limit:
            parts.append(para[:limit])
            para = para[limit:]
        cur = f"{cur}\n\n{para}" if cur else para
    if cur:
        parts.append(cur)
    return parts
