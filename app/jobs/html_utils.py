"""HTML parsing and text sanitization utilities using Python standard library."""

import html
from html.parser import HTMLParser


class _HTMLTextExtractor(HTMLParser):
    """Simple, resilient HTML tag stripper using only standard library."""

    def __init__(self) -> None:
        super().__init__()
        self.reset()
        self._pieces: list[str] = []

    def handle_data(self, data: str) -> None:
        self._pieces.append(data)

    def handle_entityref(self, name: str) -> None:
        self._pieces.append(html.unescape(f"&{name};"))

    def handle_charref(self, name: str) -> None:
        self._pieces.append(html.unescape(f"&#{name};"))

    def get_text(self) -> str:
        raw = "".join(self._pieces)
        lines = [line.strip() for line in raw.splitlines()]
        return "\n".join(line for line in lines if line)


def strip_html_tags(html_content: str) -> str:
    """Strip HTML markup and return clean, unescaped plain text."""
    if not html_content:
        return ""
    extractor = _HTMLTextExtractor()
    try:
        extractor.feed(html_content)
        return extractor.get_text()
    except Exception:
        # Fallback if parser fails on malformed snippet
        return html.unescape(html_content)
