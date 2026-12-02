"""Read supported public pages and explicit caption/media URLs."""

from pathlib import PurePosixPath
from urllib.parse import urljoin, urlsplit

from .material_text import MAX_TEXT_CHARS, MEDIA_SUFFIXES, PageText, subtitle_text
from .public_fetch import FetchError, fetch_public
from .bilibili_material import video_target, read_bilibili


def read_link(url: str) -> dict:
    if video_target(url) is not None:
        return bounded(read_bilibili(url))
    suffix = PurePosixPath(urlsplit(url).path).suffix.lower()
    if suffix in MEDIA_SUFFIXES:
        # The user can explicitly send this public media file to their speech service.
        from .public_fetch import public_target
        public_target(url)
        return {"title": PurePosixPath(urlsplit(url).path).name, "content": "", "content_type": "page_metadata", "coverage": "媒体链接，尚未读取音轨或画面。可使用云端转写。", "media_url": url, "content_source": url, "error": ""}
    page = fetch_public(url)
    base = {"title": urlsplit(page.url).hostname, "content_source": page.url, "media_url": "", "error": ""}
    if page.mime in {"text/vtt", "application/x-subrip"} or suffix in {".vtt", ".srt"}:
        return bounded({**base, "content": subtitle_text(page.text()), "content_type": "public_captions", "coverage": "公开字幕文本；无法确认字幕完整性，未读取视频画面。"})
    if page.mime == "text/plain":
        return bounded({**base, "content": page.text(), "content_type": "page_text", "coverage": "公开纯文本文件。"})
    if page.mime not in {"text/html", "application/xhtml+xml"}:
        raise FetchError("暂不支持此页面类型；请提供公开网页、字幕、文字稿或媒体文件。")
    html = PageText()
    html.feed(page.text())
    title = html.meta.get("og:title") or "".join(html.title).strip() or base["title"]
    base.update(title=title[:500], media_url=urljoin(page.url, html.media[0]) if html.media else "")
    host = (urlsplit(page.url).hostname or "").lower()
    video_hosts = ("youtube.com", "youtu.be", "bilibili.com", "b23.tv", "vimeo.com", "douyin.com", "tiktok.com")
    video = html.video or html.meta.get("og:type", "").startswith("video") or any(key.startswith("og:video") for key in html.meta) or any(host == name or host.endswith("." + name) for name in video_hosts)
    if video:
        for track in html.tracks[:3]:
            try:
                captions = fetch_public(urljoin(page.url, track))
                return bounded({**base, "content": subtitle_text(captions.text()), "content_type": "public_captions", "content_source": captions.url, "coverage": "该公开字幕轨的文本；无法确认字幕完整性，未读取视频画面。", "error": ""})
            except FetchError as exc:
                base["error"] = str(exc)
        return bounded({**base, "content": html.meta.get("description") or html.meta.get("og:description", ""), "content_type": "page_metadata", "coverage": "仅页面标题和简介；未取得视频字幕、音轨或画面，不能据此总结完整视频。", "error": base["error"] or "页面没有可直接读取的公开字幕；可补充字幕、文字稿或媒体。"})
    content = html.content()
    if not content:
        raise FetchError("页面没有可提取的正文，可能依赖登录或脚本；请补充文字稿。")
    return bounded({**base, "content": content, "content_type": "page_text", "coverage": "静态页面可提取正文；未执行脚本，无法确认动态内容或分页是否完整。"})


def bounded(result: dict) -> dict:
    if len(result["content"]) > MAX_TEXT_CHARS:
        result["coverage"] += f" 本次仅保留前 {MAX_TEXT_CHARS} 字。"
        result["content"] = result["content"][:MAX_TEXT_CHARS]
    return result
