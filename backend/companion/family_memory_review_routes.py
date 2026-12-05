"""Read-only API for the durable local family-memory comparison package."""

import json

from . import common as app_state
from .family_memory_review import PACKAGE_FILENAME, PACKAGE_SCHEMA_VERSION


@app_state.app.get("/api/archive-memory-reviews/family-2026-12-05")
def get_family_memory_review_package() -> dict:
    package_path = app_state.DATA_DIR / "reports" / PACKAGE_FILENAME
    try:
        package = json.loads(package_path.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise app_state.HTTPException(404, "本机尚未生成这份档案比较审阅包。") from error
    except (OSError, json.JSONDecodeError) as error:
        raise app_state.HTTPException(503, "本机档案比较审阅包无法读取。") from error
    if package.get("schema_version") != PACKAGE_SCHEMA_VERSION:
        raise app_state.HTTPException(503, "本机档案比较审阅包版本不受支持。")
    return package
