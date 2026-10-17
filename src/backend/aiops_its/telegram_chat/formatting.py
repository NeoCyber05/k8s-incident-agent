"""Render assistant Markdown as escaped, independently valid Telegram HTML messages."""

from html import escape, unescape
from html.parser import HTMLParser
from urllib.parse import urlsplit

from markdown_it import MarkdownIt

TELEGRAM_TEXT_LIMIT = 4096
_MARKDOWN = MarkdownIt("commonmark", {"html": False}).enable("strikethrough")
_INLINE_TAGS = {"strong": "b", "em": "i", "s": "s"}


def _render_markdown(text: str) -> str:
    parts: list[str] = []
    lists: list[int | None] = []
    links: list[bool] = []
    tags: list[tuple[str, str]] = []
    quote_depth = 0

    def open_tag(tag, opening=None):
        opening = opening or f"<{tag}>"
        tags.append((tag, opening))
        parts.append(opening)

    def close_tag():
        tag, _ = tags.pop()
        parts.append(f"</{tag}>")

    def code(tag, content):
        # Telegram forbids other formatting entities around pre/code.
        parts.extend(f"</{name}>" for name, _ in reversed(tags))
        parts.append(f"<{tag}>{escape(content, quote=False)}</{tag}>")
        parts.extend(opening for _, opening in tags)

    def render(tokens):
        nonlocal quote_depth
        for token in tokens:
            kind = token.type
            if kind == "inline":
                render(token.children or [])
            elif kind in {"text", "image"}:
                parts.append(escape(token.content, quote=False))
            elif token.tag in _INLINE_TAGS and token.nesting:
                tag = _INLINE_TAGS[token.tag]
                if token.nesting == 1:
                    open_tag(tag)
                else:
                    close_tag()
            elif kind == "code_inline":
                code("code", token.content)
            elif kind in {"fence", "code_block"}:
                code("pre", token.content)
                parts.append("\n\n")
            elif kind == "heading_open":
                open_tag("b")
            elif kind == "heading_close":
                close_tag()
                parts.append("\n\n")
            elif kind in {"softbreak", "hardbreak", "list_item_close"}:
                parts.append("\n")
            elif kind == "paragraph_close" and not token.hidden:
                parts.append("\n\n")
            elif kind in {"bullet_list_open", "ordered_list_open"}:
                if lists:
                    parts.append("\n")
                lists.append(int(token.attrGet("start") or 1) if kind == "ordered_list_open" else None)
            elif kind in {"bullet_list_close", "ordered_list_close"}:
                lists.pop()
                if not lists:
                    parts.append("\n")
            elif kind == "list_item_open":
                number = lists[-1]
                parts.append("  " * (len(lists) - 1) + ("• " if number is None else f"{number}. "))
                if number is not None:
                    lists[-1] = number + 1
            elif kind == "hr":
                parts.append("────────\n\n")
            elif kind == "link_open":
                href = token.attrGet("href") or ""
                allowed = urlsplit(href).scheme.lower() in {"https", "http", "mailto", "tg"}
                links.append(allowed)
                if allowed:
                    open_tag("a", f'<a href="{escape(href, quote=True)}">')
            elif kind == "link_close":
                if links.pop():
                    close_tag()
            elif kind == "blockquote_open":
                if quote_depth == 0:
                    open_tag("blockquote")
                quote_depth += 1
            elif kind == "blockquote_close":
                quote_depth -= 1
                if quote_depth == 0:
                    close_tag()
                    parts.append("\n\n")

    render(_MARKDOWN.parse(text))
    return "".join(parts).rstrip("\n")


class _HtmlChunks(HTMLParser):
    """Split rendered text without breaking tags, entities, or UTF-16 surrogate pairs."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.chunks: list[str] = []
        self.parts: list[str] = []
        self.tags: list[tuple[str, str]] = []
        self.units = 0

    def handle_starttag(self, tag, attrs):
        opening = self.get_starttag_text()
        self.tags.append((tag, opening))
        self.parts.append(opening)

    def handle_endtag(self, tag):
        self.parts.append(f"</{tag}>")
        self.tags.pop()

    def handle_data(self, data):
        for char in data:
            units = 2 if ord(char) > 0xFFFF else 1
            if self.units + units > TELEGRAM_TEXT_LIMIT:
                closing = "".join(f"</{tag}>" for tag, _ in reversed(self.tags))
                self.chunks.append("".join(self.parts) + closing)
                self.parts = [opening for _, opening in self.tags]
                self.units = 0
            self.parts.append(escape(char, quote=False))
            self.units += units

    def handle_entityref(self, name):
        self.handle_data(unescape(f"&{name};"))

    def handle_charref(self, name):
        self.handle_data(unescape(f"&#{name};"))


def telegram_html_chunks(text: str) -> list[str]:
    parser = _HtmlChunks()
    parser.feed(_render_markdown(text))
    parser.close()
    if parser.units:
        parser.chunks.append("".join(parser.parts))
    return parser.chunks
