"""Extract visible static HTML and WebVTT / SRT cue text, without executing JS."""

from html import unescape
from html.parser import HTMLParser
import re

from .public_fetch import FetchError

MAX_TEXT_CHARS = 100_000
MEDIA_SUFFIXES = {".mp3", ".mp4", ".mpeg", ".mpga", ".m4a", ".ogg", ".wav", ".webm", ".flac"}
TEXT_SUFFIXES = {".txt", ".md", ".vtt", ".srt"}


def subtitle_text(text: str) -> str:
    cues = []
    timing = re.compile(r"^(?:\d{2,}:)?\d{2}:\d{2}[.,]\d{3}\s+-->\s+(?:\d{2,}:)?\d{2}:\d{2}[.,]\d{3}")
    for block in re.split(r"\n\s*\n", text.replace("\r\n", "\n").lstrip("\ufeff")):
        lines = block.strip().splitlines()
        if not lines or re.match(r"^(WEBVTT|NOTE|STYLE|REGION)(\s|$)", lines[0]):
            continue
        index = next((i for i, line in enumerate(lines[:2]) if timing.match(line)), None)
        if index is not None:
            cue = unescape(re.sub(r"<[^>]*>", "", "\n".join(lines[index + 1:]))).strip()
            if cue:
                cues.append(cue)
    if not cues:
        raise FetchError("没有读到有效字幕；请上传带时间轴的 VTT/SRT 或 UTF-8 文字稿。")
    return "\n".join(cues)


class PageText(HTMLParser):
    ignored = {"script", "style", "nav", "footer", "aside", "noscript", "template", "svg", "form"}
    voids = {"meta", "link", "img", "br", "hr", "input", "source", "track", "base", "wbr", "area", "embed", "param", "col"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.title, self.body, self.article = [], [], []
        self.meta, self.tracks, self.media = {}, [], []
        self.video = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "meta":
            self.meta[(attrs.get("property") or attrs.get("name") or "").lower()] = attrs.get("content") or ""
        if tag in {"video", "audio"}:
            self.video = True
        if tag in {"video", "audio", "source"} and attrs.get("src"):
            self.media.append(attrs["src"])
        if tag == "track" and attrs.get("kind", "subtitles") in {"captions", "subtitles"} and attrs.get("src"):
            self.video = True
            self.tracks.append(attrs["src"])
        hidden = tag in self.ignored or "hidden" in attrs or attrs.get("aria-hidden") == "true" or bool(re.search(r"display\s*:\s*none|visibility\s*:\s*hidden", attrs.get("style", ""), re.I))
        if tag not in self.voids:
            self.stack.append((tag, hidden))
        if tag in {"p", "div", "br", "li", "h1", "h2", "h3"}:
            self.handle_data("\n")

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                break
        if tag in {"p", "div", "li", "h1", "h2", "h3"}:
            self.handle_data("\n")

    def handle_data(self, data):
        tags = {tag for tag, _ in self.stack}
        if "title" in tags:
            self.title.append(data)
        if "head" in tags or "title" in tags or any(hidden for _, hidden in self.stack):
            return
        self.body.append(data)
        if tags & {"article", "main"}:
            self.article.append(data)

    def content(self):
        return "\n".join(line.strip() for line in "".join(self.article or self.body).splitlines() if line.strip())
