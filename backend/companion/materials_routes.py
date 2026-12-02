"""Explicit reading and upload actions for session material cards."""

import asyncio
from pathlib import PurePosixPath
from urllib.parse import quote, urlsplit

from fastapi import HTTPException, Request
from pydantic import BaseModel, Field

from .common import app, connect
from .material_reader import bounded, read_link
from .material_text import MEDIA_SUFFIXES, TEXT_SUFFIXES, subtitle_text
from .material_transcription import MAX_MEDIA_BYTES, transcribe
from .materials_store import get_material, list_materials, require_session, save_material
from .public_fetch import FetchError, fetch_public


class LinkInput(BaseModel):
    url: str = Field(min_length=1, max_length=2048)


class MaterialEnabled(BaseModel):
    enabled: bool


@app.get("/api/sessions/{session_id}/materials")
def materials(session_id: str):
    return {"items": list_materials(session_id)}


@app.post("/api/sessions/{session_id}/materials")
async def add_link(session_id: str, payload: LinkInput):
    require_session(session_id)
    url = payload.url.strip()
    # Do not retain credentials embedded in a failed URL.
    try:
        parts = urlsplit(url)
        if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username is not None or parts.password is not None:
            raise ValueError
    except ValueError as exc:
        raise HTTPException(400, "请提交不含账号密码的公开 HTTP / HTTPS 链接。") from exc
    try:
        result = await asyncio.to_thread(read_link, url)
    except FetchError as exc:
        result = {"title": parts.hostname, "status": "failed", "error": str(exc)}
    return save_material(session_id, url, result)


@app.patch("/api/sessions/{session_id}/materials/{material_id}")
def set_enabled(session_id: str, material_id: str, payload: MaterialEnabled):
    item = get_material(session_id, material_id)
    if payload.enabled and item["status"] == "failed":
        raise HTTPException(400, "这份材料没有读取成功，请重新提交链接或补充文字稿。")
    with connect() as db:
        db.execute("UPDATE external_materials SET enabled=? WHERE id=? AND session_id=?", (payload.enabled, material_id, session_id))
    return get_material(session_id, material_id)


@app.delete("/api/sessions/{session_id}/materials/{material_id}")
def delete_material(session_id: str, material_id: str):
    get_material(session_id, material_id)
    with connect() as db:
        db.execute("DELETE FROM external_materials WHERE id=? AND session_id=?", (material_id, session_id))
    return {"deleted": True}


async def cloud_material(session_id, source, filename, data, title):
    text, model = await transcribe(data, filename)
    return save_material(session_id, source, bounded({"title": title, "content": text, "content_type": "cloud_transcript",
                         "coverage": f"云端音轨转写（{model}），可能存在识别错误；未读取视频画面。", "content_source": source}))


@app.post("/api/sessions/{session_id}/materials/upload")
async def upload_material(session_id: str, request: Request, filename: str = "", source_id: str = ""):
    require_session(session_id)
    name = PurePosixPath(filename.replace("\\", "/")).name[:200]
    suffix = PurePosixPath(name).suffix.lower()
    if suffix not in TEXT_SUFFIXES | MEDIA_SUFFIXES:
        raise HTTPException(400, "支持 TXT/MD/VTT/SRT 文字及 MP3/MP4/M4A/WAV/WEBM/OGG/FLAC/MPEG/MPGA 媒体。")
    parent = get_material(session_id, source_id) if source_id else None
    source = parent["source_url"] if parent else "upload:" + quote(name)
    limit = MAX_MEDIA_BYTES if suffix in MEDIA_SUFFIXES else 1024 * 1024
    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > limit:
            raise HTTPException(413, f"文件超过 {limit // 1024 // 1024} MB 上限。")
    if suffix in MEDIA_SUFFIXES:
        return await cloud_material(session_id, source, name, bytes(data), name)
    try:
        text = bytes(data).decode("utf-8-sig")
        if suffix in {".vtt", ".srt"}:
            text = subtitle_text(text)
        if not text.strip() or "\x00" in text:
            raise FetchError("文字稿为空或包含无效字符。")
    except (UnicodeError, FetchError) as exc:
        raise HTTPException(400, str(exc) if isinstance(exc, FetchError) else "请使用 UTF-8 编码的文字稿。") from exc
    return save_material(session_id, source, bounded({"title": name, "content": text.strip(), "content_type": "user_transcript",
                         "coverage": "用户补充的文字/字幕；不能确认是否覆盖完整原材料。", "content_source": "upload:" + quote(name)}))


@app.post("/api/sessions/{session_id}/materials/{material_id}/transcribe")
async def transcribe_link(session_id: str, material_id: str):
    item = get_material(session_id, material_id)
    if not item["media_url"]:
        raise HTTPException(400, "页面没有可直接读取的媒体文件；请上传字幕、文字稿或媒体。")
    try:
        media = await asyncio.to_thread(fetch_public, item["media_url"], max_bytes=MAX_MEDIA_BYTES)
    except FetchError as exc:
        raise HTTPException(400, str(exc)) from exc
    filename = PurePosixPath(urlsplit(media.url).path).name
    if PurePosixPath(filename).suffix.lower() not in MEDIA_SUFFIXES:
        raise HTTPException(400, "暂不支持此媒体格式或分段播放流；请上传受支持的媒体文件。")
    return await cloud_material(session_id, item["source_url"], filename, media.data, item["title"] + " · 音轨转写")
