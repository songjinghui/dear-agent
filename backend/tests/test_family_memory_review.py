import hashlib
import json
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from unittest import TestCase

from companion.family_memory_review import build_review_package, render_review_report


class FamilyMemoryReviewPackageTests(TestCase):
    def test_package_freezes_selected_sources_new_candidates_and_three_old_result_classes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database = root / "main.sqlite3"
            rerun_path = root / "rerun.json"
            baseline_path = root / "baseline.json"
            self._create_database(database)
            selected_ids = [f"source-{index}" for index in range(15)]
            candidates = []
            for index in range(41):
                message_id = selected_ids[index % len(selected_ids)]
                candidates.append({
                    "id": f"new-{index}",
                    "job_id": "isolated-rerun-job",
                    "archive_id": "isolated-archive",
                    "session_id": "isolated-session",
                    "content": f"candidate {index}",
                    "topic": "跨主题也保留",
                    "memory_type": "episodic",
                    "evidence_type": "explicit_fact",
                    "importance": 3,
                    "sensitivity": "sensitive",
                    "rationale": "fixture rationale",
                    "source_refs": json.dumps([{
                        "archive_id": "isolated-archive",
                        "session_id": "isolated-session",
                        "message_id": message_id,
                        "sequence": index % 15 + 1,
                    }]),
                    "status": "pending",
                })
            rerun_path.write_text(json.dumps({
                "source_count": 15,
                "candidate_count": 41,
                "candidates": candidates,
            }), encoding="utf-8")
            baseline_path.write_text(json.dumps({
                "saved_memories": [
                    {"id": "old-memory", "type": "semantic", "sensitivity": "normal", "status": "inactive", "matched_seq": [1], "content": "historical aggregate"},
                    {"id": "unverifiable-memory", "type": "semantic", "sensitivity": "normal", "status": "active", "matched_seq": [2], "content": "candidate 0"},
                ],
            }), encoding="utf-8")
            database_hash = hashlib.sha256(database.read_bytes()).hexdigest()

            package = build_review_package(
                database,
                rerun_path,
                baseline_path,
                canonical_archive_id="canonical-archive",
                canonical_session_id="canonical-session",
                isolated_archive_id="isolated-archive",
                isolated_session_id="isolated-session",
                selected_message_ids=selected_ids,
            )
            self.assertEqual(hashlib.sha256(database.read_bytes()).hexdigest(), database_hash)

        self.assertEqual(package["snapshot_counts"]["selected_sources"], 15)
        self.assertEqual(package["snapshot_counts"]["rerun_candidates"], 41)
        self.assertEqual(package["snapshot_counts"]["old_aggregate_memories"], 2)
        self.assertEqual(package["snapshot_counts"]["old_saved_memories"], 1)
        self.assertEqual(package["snapshot_counts"]["old_prior_candidates"], 1)
        self.assertEqual(package["snapshot_counts"]["unverifiable_old_records"], 2)
        self.assertEqual(package["historical_59_candidate_details"]["status"], "not_saved")
        self.assertEqual(len(package["source_records"]), 15)
        self.assertTrue(all(group["source_key"]["archive_id"] == "canonical-archive" for group in package["source_records"]))
        self.assertEqual(sum(len(group["rerun_candidate_ids"]) for group in package["source_records"]), 41)
        self.assertEqual(sum(len(group["old_aggregate_memory_ids"]) for group in package["source_records"]), 1)
        self.assertEqual(sum(len(group["old_saved_memory_ids"]) for group in package["source_records"]), 1)
        self.assertNotIn("matched_seq", package["old_aggregate_memories"][0])
        self.assertTrue(all(candidate["archive_id"] == "canonical-archive" for candidate in package["rerun_candidates"]))
        self.assertTrue(all(candidate["isolated_archive_id"] == "isolated-archive" for candidate in package["rerun_candidates"]))
        self.assertTrue(all("unverifiable-memory" not in group["old_saved_memory_ids"] for group in package["source_records"]))
        self.assertTrue(all("unverifiable-memory" not in group["old_aggregate_memory_ids"] for group in package["source_records"]))
        selected_keys = {
            (key["archive_id"], key["session_id"], key["message_id"])
            for key in package["selected_source_ids"]
        }
        for collection in (package["old_aggregate_memories"], package["old_saved_memories"], package["old_prior_candidates"]):
            self.assertTrue(all(
                (ref["archive_id"], ref["session_id"], ref["message_id"]) in selected_keys
                for record in collection for ref in record["source_refs"]
            ))
        self.assertTrue(all(
            record["source_match_status"] == "unverifiable" and record["source_keys"] == []
            for record in package["unverifiable_old_records"]
        ))
        report = render_review_report(package)
        self.assertIn("明细未保存，无法比较或复原", report)
        self.assertIn("candidate 0", report)
        self.assertIn("无可验证同源", report)
        self.assertIn("较早旧聚合记忆快照", report)

    @staticmethod
    def _create_database(path: Path) -> None:
        with closing(sqlite3.connect(path)) as db:
            db.executescript("""
                CREATE TABLE sessions (
                    id TEXT PRIMARY KEY, title TEXT, source_platform TEXT, import_id TEXT, origin TEXT
                );
                CREATE TABLE messages (
                    id TEXT PRIMARY KEY, session_id TEXT, sequence INTEGER, source_timestamp TEXT,
                    created_at TEXT, role TEXT, speaker TEXT, speaker_label TEXT
                );
                CREATE TABLE memories (
                    id TEXT PRIMARY KEY, content TEXT, memory_type TEXT, importance INTEGER,
                    source TEXT, confirmation TEXT, sensitivity TEXT, status TEXT, created_at TEXT,
                    updated_at TEXT, expires_at TEXT, topic_id TEXT, source_refs TEXT
                );
                CREATE TABLE archive_memory_candidates (
                    id TEXT PRIMARY KEY, job_id TEXT, archive_id TEXT, session_id TEXT, content TEXT,
                    topic TEXT, memory_type TEXT, evidence_type TEXT, importance INTEGER,
                    sensitivity TEXT, rationale TEXT, status TEXT, memory_id TEXT, created_at TEXT,
                    source_refs TEXT
                );
            """)
            db.execute(
                "INSERT INTO sessions VALUES ('canonical-session','会话','test','canonical-archive','imported')",
            )
            for index in range(15):
                db.execute(
                    "INSERT INTO messages VALUES (?,?,?,?,?,?,?,?)",
                    (f"source-{index}", "canonical-session", index + 1, "2026-01-01T00:00:00Z", "2026-01-01", "user", "user", None),
                )
            refs = [{
                "archive_id": "canonical-archive",
                "session_id": "canonical-session",
                "message_id": "source-0",
            }, {
                "archive_id": "outside-archive",
                "session_id": "outside-session",
                "message_id": "outside-message",
            }]
            db.execute(
                "INSERT INTO memories VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("old-memory", "historical aggregate", "semantic", 3, "archive", "confirmed", "normal", "inactive", "2026-01-01", "2026-01-01", None, "topic", json.dumps(refs)),
            )
            db.execute(
                "INSERT INTO memories VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("unverifiable-memory", "candidate 0", "semantic", 3, "archive", "confirmed", "normal", "active", "2026-01-01", "2026-01-01", None, "topic", "[]"),
            )
            db.execute(
                "INSERT INTO archive_memory_candidates VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("old-prior", "prior-job", "canonical-archive", "canonical-session", "prior content", "topic", "episodic", "explicit_fact", 3, "sensitive", "rationale", "superseded", None, "2026-01-01", json.dumps(refs)),
            )
            db.execute(
                "INSERT INTO archive_memory_candidates VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("unverifiable-prior", "prior-job", "canonical-archive", "canonical-session", "candidate 0", "topic", "episodic", "explicit_fact", 3, "sensitive", "rationale", "rejected", None, "2026-01-01", "[]"),
            )
            db.commit()
