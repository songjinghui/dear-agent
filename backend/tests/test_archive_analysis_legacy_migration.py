import json
import uuid

from companion import common
from companion.archive_analysis_routes import resume_or_complete_legacy_analysis
from tests.support import ApiFeatureTestCase


class ArchiveAnalysisLegacyMigrationTests(ApiFeatureTestCase):
    def test_exactly_100_candidates_on_new_pipeline_are_not_rescheduled_as_legacy_capped(self) -> None:
        class BackgroundTasks:
            def __init__(self) -> None:
                self.tasks = []

            def add_task(self, function, *args, **kwargs) -> None:
                self.tasks.append((function, args, kwargs))

        job_id = str(uuid.uuid4())
        timestamp = common.now()
        with common.connect() as db:
            columns = {row["name"] for row in db.execute("PRAGMA table_info(archive_analysis_jobs)")}
            if "candidate_extraction_version" not in columns:
                db.execute(
                    "ALTER TABLE archive_analysis_jobs ADD COLUMN candidate_extraction_version INTEGER NOT NULL DEFAULT 0"
                )
            db.execute(
                "INSERT INTO sessions(id,title,created_at,updated_at,origin) VALUES ('session','新流程恰好百条候选',?,?,'imported')",
                (timestamp, timestamp),
            )
            db.execute(
                "INSERT INTO archive_analysis_jobs(id,archive_id,session_id,status,candidate_extraction_version,total_chars,created_at,updated_at) "
                "VALUES (?, 'archive', 'session', 'complete', 1, 200, ?, ?)",
                (job_id, timestamp, timestamp),
            )
            for sequence in range(1, 103):
                db.execute(
                    "INSERT INTO messages(id,session_id,role,content,speaker,created_at,sequence) VALUES (?,?, 'user', ?, 'user', ?, ?)",
                    (f"new-message-{sequence}", "session", f"用户原话 {sequence}", timestamp, sequence),
                )
            for sequence in range(1, 101):
                db.execute(
                    "INSERT INTO archive_memory_candidates(id,job_id,archive_id,session_id,content,memory_type,evidence_type,sensitivity,rationale,source_refs,status,created_at) "
                    "VALUES (?,?,'archive','session',?,'episodic','subjective_experience','sensitive','新提取流程',?,'pending',?)",
                    (
                        f"new-candidate-{sequence}", job_id, f"新流程候选 {sequence}",
                        json.dumps([{"message_id": f"new-message-{sequence}", "sequence": sequence}]), timestamp,
                    ),
                )

        background = BackgroundTasks()
        refreshed = resume_or_complete_legacy_analysis(job_id, background)

        self.assertEqual(refreshed["status"], "complete")
        self.assertEqual(refreshed["supplemented_through_sequence"], 0)
        self.assertEqual(background.tasks, [])
