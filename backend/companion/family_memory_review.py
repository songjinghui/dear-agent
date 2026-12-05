"""Build and render a durable, local-only source-comparison snapshot."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable


PACKAGE_SCHEMA_VERSION = 1
PACKAGE_ID = "family-memory-review-2026-12-05"
PACKAGE_FILENAME = f"{PACKAGE_ID}.v{PACKAGE_SCHEMA_VERSION}.json"
REPORT_FILENAME = "family-memory-classification-comparison-2026-12-05.md"
SOURCE_ARCHIVE_ID = "gemini-takeout-20261013T133529Z-segmented-002"
SOURCE_SESSION_ID = "e2638a4a-2949-581d-914e-ea9f73c852d4"
ISOLATED_ARCHIVE_ID = "isolated-family-sample-15-v2"
ISOLATED_SESSION_ID = "isolated-family-session-15-v2"
SOURCE_MESSAGE_IDS = (
    "1c1d6135-d169-5384-9980-20b9bff8fa3f",
    "715ba84b-d1a4-54db-98ff-bafa1960d23c",
    "b9e4d4f3-948e-5cab-88bb-1ebf95b078fa",
    "7320f863-8d0c-5e7e-b4ce-df7f73b74559",
    "2daf44be-497c-5bfd-b548-68cd5a183621",
    "771630f4-8153-56d1-862b-a3bd90f55933",
    "92aaeadd-9ca1-56a3-9d7d-b44fd983071f",
    "ad285a4f-332f-517f-9ea2-ddc96f3cb784",
    "b017b567-96c1-5a67-b271-e8f6eb727d25",
    "62e3e708-4958-56eb-b192-46482013d2df",
    "ff10cd29-7887-5a5d-9448-c2a249b0cd5f",
    "4876edd8-621b-522e-8841-69501849c9cd",
    "444d137e-093f-54eb-acae-c6ddadfae352",
    "1002ce16-4862-561f-9a36-a5d0d030a82e",
    "ebfc5f9a-cde4-5f90-bbaa-9fbf9ebe4b1a",
)


def _read_list(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, str):
        try:
            value = json.loads(value or "[]")
        except json.JSONDecodeError:
            return []
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _source_tuple(reference: dict[str, Any]) -> tuple[str, str, str] | None:
    values = tuple(reference.get(name) for name in ("archive_id", "session_id", "message_id"))
    if not all(isinstance(value, str) and value for value in values):
        return None
    return values  # type: ignore[return-value]


def _public_key(key: tuple[str, str, str]) -> dict[str, str]:
    return {"archive_id": key[0], "session_id": key[1], "message_id": key[2]}


def _record_source_keys(record: dict[str, Any], selected: set[tuple[str, str, str]]) -> list[tuple[str, str, str]]:
    return list(dict.fromkeys(
        key for reference in _read_list(record.get("source_refs"))
        if (key := _source_tuple(reference)) in selected
    ))


def _selected_source_refs(record: dict[str, Any], keys: list[tuple[str, str, str]]) -> list[dict[str, Any]]:
    included = set(keys)
    return [
        reference for reference in _read_list(record.get("source_refs"))
        if _source_tuple(reference) in included
    ]


def _read_only_connection(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def _rows_as_dicts(rows: Iterable[sqlite3.Row]) -> list[dict[str, Any]]:
    return [dict(row) for row in rows]


def _memory_record(row: dict[str, Any], keys: list[tuple[str, str, str]]) -> dict[str, Any]:
    row["source_refs"] = _read_list(row.get("source_refs"))
    row["record_id"] = row["id"]
    row.setdefault("job_id", None)
    row["source_keys"] = [_public_key(key) for key in keys]
    row["source_match_status"] = "matched" if keys else "unverifiable"
    return row


def build_review_package(
    main_database: Path,
    rerun_output_path: Path,
    baseline_path: Path,
    *,
    canonical_archive_id: str = SOURCE_ARCHIVE_ID,
    canonical_session_id: str = SOURCE_SESSION_ID,
    isolated_archive_id: str = ISOLATED_ARCHIVE_ID,
    isolated_session_id: str = ISOLATED_SESSION_ID,
    selected_message_ids: Iterable[str] = SOURCE_MESSAGE_IDS,
) -> dict[str, Any]:
    """Create a self-contained snapshot; both input databases are read-only."""
    rerun = json.loads(rerun_output_path.read_text(encoding="utf-8"))
    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    expected_ids = list(selected_message_ids)
    if len(expected_ids) != len(set(expected_ids)):
        raise ValueError("selected source message ids must be unique")

    with closing(_read_only_connection(main_database)) as db:
        selected_sources: list[dict[str, Any]] = []
        key_by_message_id: dict[str, tuple[str, str, str]] = {}
        source_by_message_id: dict[str, dict[str, Any]] = {}
        for message_id in expected_ids:
            row = db.execute(
                "SELECT m.id AS message_id,m.session_id,m.sequence,m.source_timestamp,m.created_at,m.role,m.speaker,m.speaker_label,"
                "s.import_id AS archive_id,s.title AS session_title,s.source_platform "
                "FROM messages m JOIN sessions s ON s.id=m.session_id "
                "WHERE s.import_id=? AND s.id=? AND m.id=? AND s.origin IN ('imported','continued')",
                (canonical_archive_id, canonical_session_id, message_id),
            ).fetchone()
            if not row:
                raise ValueError(f"selected source is missing from the canonical archive: {message_id}")
            source = dict(row)
            key = (source["archive_id"], source["session_id"], source["message_id"])
            key_by_message_id[message_id] = key
            source["timestamp"] = source.pop("source_timestamp") or source.pop("created_at")
            source["source_key"] = _public_key(key)
            selected_sources.append(source)
            source_by_message_id[message_id] = source

        selected_sources.sort(key=lambda source: (source["sequence"], source["message_id"]))
        selected_keys = {(key[0], key[1], key[2]) for key in key_by_message_id.values()}
        source_groups = {
            key: {
                "source_key": _public_key(key),
                "source": source,
                "rerun_candidate_ids": [],
                "old_aggregate_memory_ids": [],
                "old_saved_memory_ids": [],
                "old_prior_candidate_ids": [],
            }
            for source in selected_sources
            for key in [tuple(source["source_key"][field] for field in ("archive_id", "session_id", "message_id"))]
        }

        rerun_candidates: list[dict[str, Any]] = []
        source_aliases: dict[tuple[str, str, str], tuple[str, str, str]] = {}
        for candidate in rerun.get("candidates", []):
            normalized = dict(candidate)
            if (candidate.get("archive_id"), candidate.get("session_id")) != (isolated_archive_id, isolated_session_id):
                raise ValueError("rerun candidate escaped the declared isolated source scope")
            normalized["isolated_archive_id"] = candidate.get("archive_id")
            normalized["isolated_session_id"] = candidate.get("session_id")
            normalized["archive_id"] = canonical_archive_id
            normalized["session_id"] = canonical_session_id
            refs: list[dict[str, Any]] = []
            candidate_keys: list[tuple[str, str, str]] = []
            for reference in _read_list(candidate.get("source_refs")):
                if (reference.get("archive_id"), reference.get("session_id")) != (isolated_archive_id, isolated_session_id):
                    raise ValueError("rerun source reference escaped the declared isolated source scope")
                message_id = reference.get("message_id")
                canonical_key = key_by_message_id.get(message_id)
                if canonical_key is None:
                    raise ValueError(f"rerun candidate refers to an unselected source: {message_id}")
                isolated_key = (isolated_archive_id, isolated_session_id, message_id)
                source_aliases[isolated_key] = canonical_key
                canonical_source = source_by_message_id[message_id]
                canonical_ref = {
                    **reference,
                    **_public_key(canonical_key),
                    "sequence": canonical_source["sequence"],
                    "timestamp": canonical_source["timestamp"],
                    "session_title": canonical_source["session_title"],
                    "source_platform": canonical_source["source_platform"],
                }
                refs.append(canonical_ref)
                candidate_keys.append(canonical_key)
            if not candidate_keys:
                raise ValueError(f"rerun candidate has no verifiable source reference: {candidate.get('id')}")
            normalized["source_refs"] = refs
            normalized["record_id"] = normalized["id"]
            normalized["source_keys"] = [_public_key(key) for key in dict.fromkeys(candidate_keys)]
            normalized["source_match_status"] = "matched"
            rerun_candidates.append(normalized)
            for key in dict.fromkeys(candidate_keys):
                source_groups[key]["rerun_candidate_ids"].append(normalized["id"])

        saved_rows = _rows_as_dicts(db.execute(
            "SELECT id,content,memory_type,importance,source,confirmation,sensitivity,status,created_at,updated_at,expires_at,topic_id,source_refs "
            "FROM memories ORDER BY created_at,id",
        ).fetchall())
        saved_rows_by_id = {row["id"]: row for row in saved_rows}
        saved_memories: list[dict[str, Any]] = []
        unverifiable_old_records: list[dict[str, Any]] = []
        for row in saved_rows:
            keys = _record_source_keys(row, selected_keys)
            if keys:
                normalized = _memory_record(row, keys)
                normalized["source_refs"] = _selected_source_refs(row, keys)
                saved_memories.append(normalized)
                for key in keys:
                    source_groups[key]["old_saved_memory_ids"].append(normalized["id"])

        old_aggregate_memories: list[dict[str, Any]] = []
        missing_baseline_ids: set[str] = set()
        for baseline_record in baseline.get("saved_memories", []):
            if not isinstance(baseline_record, dict) or not isinstance(baseline_record.get("id"), str):
                continue
            record_id = baseline_record["id"]
            current_record = saved_rows_by_id.get(record_id)
            keys = _record_source_keys(current_record, selected_keys) if current_record else []
            normalized = {
                "id": record_id,
                "record_id": record_id,
                "content": baseline_record.get("content", ""),
                "type": baseline_record.get("type", "unknown"),
                "memory_type": baseline_record.get("type", "unknown"),
                "sensitivity": baseline_record.get("sensitivity"),
                "status": baseline_record.get("status", "unknown"),
                "source_refs": _selected_source_refs(current_record, keys) if current_record else [],
                "source_keys": [_public_key(key) for key in keys],
                "source_match_status": "matched" if keys else "unverifiable",
                "job_id": None,
                "record_kind": "old_aggregate_memory",
            }
            old_aggregate_memories.append(normalized)
            if keys:
                for key in keys:
                    source_groups[key]["old_aggregate_memory_ids"].append(record_id)
            else:
                missing_baseline_ids.add(record_id)
                unverifiable_old_records.append(normalized)

        prior_rows = _rows_as_dicts(db.execute(
            "SELECT id,job_id,archive_id,session_id,content,topic,memory_type,evidence_type,importance,sensitivity,rationale,status,memory_id,created_at,source_refs "
            "FROM archive_memory_candidates ORDER BY created_at,id",
        ).fetchall())
        prior_candidates: list[dict[str, Any]] = []
        matched_prior_job_ids: set[str] = set()
        prior_rows_by_id: dict[str, tuple[dict[str, Any], list[tuple[str, str, str]]]] = {}
        for row in prior_rows:
            keys = _record_source_keys(row, selected_keys)
            prior_rows_by_id[row["id"]] = (row, keys)
            if keys:
                matched_prior_job_ids.add(row["job_id"])
        for row, keys in prior_rows_by_id.values():
            if keys:
                normalized = _memory_record(row, keys)
                normalized["source_refs"] = _selected_source_refs(row, keys)
                prior_candidates.append(normalized)
                for key in keys:
                    source_groups[key]["old_prior_candidate_ids"].append(normalized["id"])
            elif row["job_id"] in matched_prior_job_ids and not _read_list(row.get("source_refs")):
                normalized = _memory_record(row, [])
                normalized["record_kind"] = "prior_candidate"
                unverifiable_old_records.append(normalized)

    if len(selected_sources) != len(expected_ids):
        raise ValueError("selected source count changed during package construction")
    if rerun.get("candidate_count") != len(rerun_candidates):
        raise ValueError("rerun candidate count does not match the saved candidate records")

    selected_source_ids = [_public_key(tuple(source["source_key"][name] for name in ("archive_id", "session_id", "message_id"))) for source in selected_sources]
    return {
        "package_id": PACKAGE_ID,
        "schema_version": PACKAGE_SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "selected_source_ids": selected_source_ids,
        "source_aliases": [
            {"isolated_source_key": _public_key(isolated), "source_key": _public_key(canonical)}
            for isolated, canonical in sorted(source_aliases.items())
        ],
        "source_records": list(source_groups.values()),
        "rerun_candidates": rerun_candidates,
        "old_aggregate_memories": old_aggregate_memories,
        "old_saved_memories": saved_memories,
        "old_prior_candidates": prior_candidates,
        "unverifiable_old_records": unverifiable_old_records,
        "unmatched_baseline_record_ids": sorted(missing_baseline_ids),
        "historical_59_candidate_details": {
            "status": "not_saved",
            "message": "59 条历史候选明细未保存，无法比较或复原。",
        },
        "snapshot_counts": {
            "selected_sources": len(selected_source_ids),
            "rerun_candidates": len(rerun_candidates),
            "old_aggregate_memories": len(old_aggregate_memories),
            "old_saved_memories": len(saved_memories),
            "old_prior_candidates": len(prior_candidates),
            "unverifiable_old_records": len(unverifiable_old_records),
        },
        "methodology": [
            "候选来自仅含所选 15 条用户来源消息的隔离数据库；主数据库以只读方式读取旧结果。",
            "本轮 41 条候选是新一轮结果，不是历史提到的 59 条候选的复原。",
            "同源关系只按 archive_id、session_id、message_id 三元组关联；不使用文本相似度补配。",
            "本地审阅包包含旧记忆与候选正文，应留在 Git 忽略的 data/ 目录，不提交或上传。",
        ],
        "scope_notes": [
            "旧聚合记忆、当前保存记忆和较早任务候选是不同类别，不能合并解释。",
            "候选中的跨主题内容按原样保留；审阅界面不按家庭主题二次过滤。",
            "无法通过 source_refs 验证的旧记录不会挂到任何来源下。",
        ],
    }


def render_review_report(package: dict[str, Any]) -> str:
    """Render the human report only from the self-contained review package."""
    if package.get("schema_version") != PACKAGE_SCHEMA_VERSION:
        raise ValueError("unsupported family memory review package schema")
    rerun = {row["id"]: row for row in package["rerun_candidates"]}
    aggregates = {row["id"]: row for row in package["old_aggregate_memories"]}
    saved = {row["id"]: row for row in package["old_saved_memories"]}
    prior = {row["id"]: row for row in package["old_prior_candidates"]}
    lines = [
        "# 15 条家庭主题来源消息：旧分类与新候选对照报告",
        "",
        f"**审阅包：** `{package['package_id']}`（schema v{package['schema_version']}）  ",
        f"**快照时间：** {package['generated_at']}  ",
        f"**范围：** {package['snapshot_counts']['selected_sources']} 条所选来源；主库只读，新候选独立存档。",
        "",
        "## 比较边界",
        "",
        f"- 本轮新候选：{package['snapshot_counts']['rerun_candidates']} 条。",
        f"- 较早旧聚合记忆快照：{package['snapshot_counts']['old_aggregate_memories']} 条。",
        f"- 当前已保存记忆快照：{package['snapshot_counts']['old_saved_memories']} 条。",
        f"- 较早任务中按来源键匹配的候选：{package['snapshot_counts']['old_prior_candidates']} 条。",
        f"- 旧记录中缺少可验证来源的条目：{package['snapshot_counts']['unverifiable_old_records']} 条；这些记录不会按文本猜配。",
        f"- {package['historical_59_candidate_details']['message']}",
        "",
        "## 方法与限制",
        "",
        *[f"- {item}" for item in package["methodology"]],
        *[f"- {item}" for item in package["scope_notes"]],
        "",
    ]
    for group in package["source_records"]:
        source = group["source"]
        lines.extend([
            f"## 来源 #{source['sequence']} — {source['timestamp']}",
            "",
            f"- **来源键：** `{source['archive_id']}` / `{source['session_id']}` / `{source['message_id']}`",
            f"- **会话 / 平台：** {source['session_title']} / {source['source_platform']}",
            "",
        ])
        if group["old_aggregate_memory_ids"]:
            lines.extend(["### 较早旧聚合记忆快照", ""])
            for record_id in group["old_aggregate_memory_ids"]:
                record = aggregates[record_id]
                lines.append(f"- `{record_id}` — {record['memory_type']} / {record['sensitivity']} / {record['status']}: {record['content']}")
            lines.append("")
        lines.extend(["### 当前已保存记忆（按来源键）", ""])
        if group["old_saved_memory_ids"]:
            for record_id in group["old_saved_memory_ids"]:
                record = saved[record_id]
                lines.extend([f"- `{record_id}` — {record['memory_type']} / {record['sensitivity']} / {record['status']}: {record['content']}"])
        else:
            lines.append("- 未找到带可验证 source_refs 的旧保存记忆。")
        lines.extend(["", "### 较早任务候选（按来源键）", ""])
        if group["old_prior_candidate_ids"]:
            for record_id in group["old_prior_candidate_ids"]:
                record = prior[record_id]
                lines.append(
                    f"- `{record_id}`（job `{record['job_id']}`）— {record['memory_type']} / {record['sensitivity']} / {record['status']}: {record['content']}"
                )
        else:
            lines.append("- 未找到带可验证 source_refs 的较早任务候选。")
        lines.extend(["", "### 本轮新候选", ""])
        if group["rerun_candidate_ids"]:
            for record_id in group["rerun_candidate_ids"]:
                record = rerun[record_id]
                lines.extend([
                    f"- `{record_id}` — {record['memory_type']} / {record['evidence_type']} / {record['sensitivity']} / importance {record['importance']}/5",
                    f"  - **候选：** {record['content']}",
                    f"  - **提取说明：** {record['rationale']}",
                ])
        else:
            lines.append("- 本来源没有关联到可验证的新候选。")
        lines.append("")
    if package["unverifiable_old_records"]:
        lines.extend(["## 无法验证同源的旧记录", ""])
        for record in package["unverifiable_old_records"]:
            lines.append(f"- `{record['id']}` — {record['record_kind']} / {record['status']}：无可验证同源。")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"
