"""Read Bilibili's unauthenticated metadata and available public subtitle track.

No cookies, browser fingerprints, signature emulation or access-control bypass.
Protocol reference: yt-dlp's maintained Bilibili extractor (subtitle API/JSON).
"""

import json
import re
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit

from .public_fetch import FetchError, fetch_public


def video_target(url):
    parts = urlsplit(url)
    if parts.hostname not in {"bilibili.com", "www.bilibili.com", "m.bilibili.com"}:
        return None
    match = re.fullmatch(r"/video/(BV[0-9A-Za-z]{10}|av[0-9]+)/?", parts.path)
    if not match:
        return None
    if parts.scheme not in {"http", "https"} or parts.username is not None or parts.password is not None:
        raise FetchError("请使用不含凭据的公开 B 站链接。")
    try:
        if parts.port not in {None, 443 if parts.scheme == "https" else 80}:
            raise ValueError
        values = parse_qs(parts.query).get("p", ["1"])
        if len(values) != 1 or not values[0].isdigit():
            raise ValueError
        page = int(values[0])
        if not 1 <= page <= 1000:
            raise ValueError
    except ValueError as exc:
        raise FetchError("B 站链接的端口或分 P 参数无效。") from exc
    identity = match[1]
    return identity, page


def canonical_url(url):
    target = video_target(url)
    if target is None:
        return url
    identity, page = target
    return f"https://www.bilibili.com/video/{identity}/" + (f"?p={page}" if page != 1 else "")


def read_json(url):
    resource = fetch_public(url)
    try:
        body = json.loads(resource.text())
    except (ValueError, TypeError) as exc:
        raise FetchError("B 站接口或字幕不是有效的 JSON。") from exc
    if not isinstance(body, dict):
        raise FetchError("B 站接口或字幕格式不兼容。")
    return body, resource.url


def api_data(path, params):
    url = "https://api.bilibili.com" + path + "?" + urlencode(params)
    body, source = read_json(url)
    if body.get("code") != 0 or not isinstance(body.get("data"), dict):
        raise FetchError(f"B 站接口未提供可用内容（code={str(body.get('code'))[:30]}）；可能需要登录或受访问限制。")
    return body["data"], source


def read_bilibili(url):
    identity, page = video_target(url)
    params = {"bvid": identity} if identity.startswith("BV") else {"aid": identity[2:]}
    view, source = api_data("/x/web-interface/view", params)
    pages = view.get("pages")
    if not isinstance(pages, list):
        raise FetchError("B 站未返回视频分 P 信息，无法确认字幕归属。")
    selected = next((part for part in pages if isinstance(part, dict) and part.get("page") == page), None)
    if selected is None or not isinstance(selected.get("cid"), int) or selected["cid"] <= 0:
        raise FetchError("B 站未返回所选分 P，不能用其他分 P 的字幕代替。")
    result = {"title": str(view.get("title", identity))[:500], "content": str(view.get("desc", "")),
              "content_type": "page_metadata", "content_source": source, "media_url": "", "error": "",
              "coverage": f"第 {page} 分 P；仅标题和简介，未取得字幕、音轨或画面，不能总结完整视频。"}
    try:
        player, _ = api_data("/x/player/wbi/v2", {**params, "cid": selected["cid"]})
        if player.get("need_login_subtitle"):
            raise FetchError("B 站要求登录才能取得字幕；未使用登录凭据。请补充字幕、文字稿或媒体。")
        subtitle = player.get("subtitle")
        tracks = subtitle.get("subtitles") if isinstance(subtitle, dict) else None
        if not isinstance(tracks, list):
            tracks = []
        tracks = [track for track in tracks if isinstance(track, dict) and isinstance(track.get("subtitle_url"), str) and track["subtitle_url"]]
        if not tracks:
            raise FetchError("该分 P 没有可读取的公开字幕；可上传字幕、文字稿，或上传媒体后使用已配置的云端转写。")
        tracks.sort(key=lambda track: not str(track.get("lan", "")).startswith(("zh", "ai-zh")))
        track = tracks[0]
        body, caption_source = read_json(urljoin("https://www.bilibili.com/", track["subtitle_url"]))
        cues = body.get("body")
        if not isinstance(cues, list) or not cues or any(not isinstance(cue, dict) or not isinstance(cue.get("content"), str) for cue in cues):
            raise FetchError("字幕正文为空或格式不兼容，未将页面简介当作字幕。")
        text = "\n".join(cue["content"].strip() for cue in cues if cue["content"].strip())
        if not text:
            raise FetchError("字幕正文为空。")
        kind = "自动字幕，可能有识别错误" if str(track.get("lan", "")).startswith("ai-") else "公开字幕"
        result.update(content=text, content_type="public_captions", content_source=caption_source,
                      coverage=f"第 {page} 分 P 的{kind}；仅取得这一条字幕轨，未确认完整性，未读取音轨或视频画面。")
    except FetchError as exc:
        result["error"] = str(exc)
    return result
