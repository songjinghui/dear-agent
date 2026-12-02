"""Explicit cloud speech requests with a separately configured compatible endpoint."""

import hashlib
import time
from urllib.parse import urlsplit

import httpx
import keyring
from fastapi import HTTPException
from pydantic import BaseModel, Field

from .common import app, connect, KEYRING_SERVICE
from .model_call_logs import record_model_call, finish_model_call

MAX_MEDIA_BYTES = 24 * 1024 * 1024


class TranscriptionConfig(BaseModel):
    endpoint: str = Field(max_length=1000)
    model: str = Field(max_length=200)
    api_key: str | None = Field(default=None, max_length=4096)


def key_account(endpoint):
    return "material-transcription:" + hashlib.sha256(endpoint.encode()).hexdigest()


@app.get("/api/materials/transcription-settings")
def get_config():
    with connect() as db:
        values = dict(db.execute("SELECT key,value FROM settings WHERE key IN ('transcription_endpoint','transcription_model')").fetchall())
    endpoint = values.get("transcription_endpoint", "")
    try:
        has_key = bool(endpoint and keyring.get_password(KEYRING_SERVICE, key_account(endpoint)))
    except Exception as exc:
        raise HTTPException(500, "无法读取转写服务凭据。") from exc
    return {"endpoint": endpoint, "model": values.get("transcription_model", ""), "has_api_key": has_key}


@app.put("/api/materials/transcription-settings")
def save_config(payload: TranscriptionConfig):
    endpoint, model = payload.endpoint.strip(), payload.model.strip()
    parts = urlsplit(endpoint)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment or not model:
        raise HTTPException(400, "请填写 HTTPS 转写接口完整地址和转写模型；地址不能包含凭据、查询参数或片段。")
    if payload.api_key:
        try:
            keyring.set_password(KEYRING_SERVICE, key_account(endpoint), payload.api_key)
        except Exception as exc:
            raise HTTPException(500, "无法保存转写密钥；配置未修改。") from exc
    with connect() as db:
        for key, value in {"transcription_endpoint": endpoint, "transcription_model": model}.items():
            db.execute("INSERT INTO settings(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
    return get_config()


@app.delete("/api/materials/transcription-settings/api-key")
def remove_key():
    config = get_config()
    if config["has_api_key"]:
        try:
            keyring.delete_password(KEYRING_SERVICE, key_account(config["endpoint"]))
        except Exception as exc:
            raise HTTPException(500, "无法删除转写密钥。") from exc
    return get_config()


async def transcribe(data: bytes, filename: str) -> tuple[str, str]:
    config = get_config()
    if not config["endpoint"] or not config["model"] or not config["has_api_key"]:
        raise HTTPException(400, "请先配置云端转写服务的接口、模型和密钥；聊天模型配置不会自动用于转写。")
    if not data or len(data) > MAX_MEDIA_BYTES:
        raise HTTPException(400, "媒体文件必须非空且不超过 24 MB。")
    log_id = record_model_call(provider=config["endpoint"], model=config["model"], purpose="外部材料音轨转写",
                               request={"filename": filename, "byte_size": len(data), "model": config["model"], "response_format": "json"})
    started = time.monotonic()
    try:
        text = await _send_transcription(config, data, filename)
    except HTTPException as exc:
        finish_model_call(log_id, status="failed", error=str(exc.detail), duration_ms=int((time.monotonic() - started) * 1000))
        raise
    finish_model_call(log_id, status="complete", response_preview=text[:1000], duration_ms=int((time.monotonic() - started) * 1000))
    return text, config["model"]


async def _send_transcription(config: dict, data: bytes, filename: str) -> str:
    try:
        # Keys are bound to a destination. No redirects or environment proxy credentials.
        key = keyring.get_password(KEYRING_SERVICE, key_account(config["endpoint"]))
    except Exception as exc:
        raise HTTPException(500, "无法读取转写服务凭据。") from exc
    try:
        async with httpx.AsyncClient(timeout=180, trust_env=False) as client:
            response = await client.post(config["endpoint"], headers={"Authorization": f"Bearer {key}"},
                                         data={"model": config["model"], "response_format": "json"},
                                         files={"file": (filename, data, "application/octet-stream")}, follow_redirects=False)
        if response.status_code != 200:
            raise HTTPException(502, f"云端转写失败（HTTP {response.status_code}）；请检查服务权限、额度及支持的文件格式。")
        body = response.json()
        text = body.get("text") if isinstance(body, dict) else None
        if not isinstance(text, str) or not text.strip():
            raise HTTPException(502, "转写服务没有返回有效文字；请检查音轨或改用文字稿。")
        return text.strip()
    except httpx.HTTPError as exc:
        raise HTTPException(502, "云端转写连接失败或超时；可重试或补充文字稿。") from exc
    except ValueError as exc:
        raise HTTPException(502, "转写服务返回格式不兼容；需要 JSON text 字段。") from exc
