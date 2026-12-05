"""Freeze this local 15-source comparison and render its report."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from companion.family_memory_review import (  # noqa: E402
    PACKAGE_FILENAME,
    REPORT_FILENAME,
    SOURCE_MESSAGE_IDS,
    build_review_package,
    render_review_report,
)


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_INPUT_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "Temp" / "opencode" / "family-memory-rerun-20261205-v2"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--main-database", type=Path, default=ROOT / "data" / "companion.sqlite3")
    parser.add_argument("--rerun-output", type=Path, default=DEFAULT_INPUT_DIR / "rerun-output.json")
    parser.add_argument("--baseline", type=Path, default=DEFAULT_INPUT_DIR / "old-review.json")
    parser.add_argument("--output-directory", type=Path, default=ROOT / "data" / "reports")
    args = parser.parse_args()

    package = build_review_package(
        args.main_database,
        args.rerun_output,
        args.baseline,
        selected_message_ids=SOURCE_MESSAGE_IDS,
    )
    counts = package["snapshot_counts"]
    if counts["selected_sources"] != 15 or counts["rerun_candidates"] != 41:
        raise SystemExit(
            "Refusing to publish an unexpected snapshot: "
            f"{counts['selected_sources']} sources, {counts['rerun_candidates']} candidates."
        )

    args.output_directory.mkdir(parents=True, exist_ok=True)
    package_path = args.output_directory / PACKAGE_FILENAME
    report_path = args.output_directory / REPORT_FILENAME
    package_temp = package_path.with_suffix(package_path.suffix + ".tmp")
    report_temp = report_path.with_suffix(report_path.suffix + ".tmp")
    package_temp.write_text(json.dumps(package, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    report_temp.write_text(render_review_report(package), encoding="utf-8")
    package_temp.replace(package_path)
    report_temp.replace(report_path)
    print(f"审阅包：{package_path}")
    print(f"对照报告：{report_path}")
    print(json.dumps(counts, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
