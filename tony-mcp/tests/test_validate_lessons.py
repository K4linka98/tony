import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import validate_lessons  # noqa: E402

GOOD = {
    "schema_version": 1,
    "kind": "lesson",
    "timestamp": "2026-12-09T14:00:00+00:00",
    "task_summary": "Open the browser and search the web",
    "action_sequence": ["press_key ['ctrl', 'l']", "type_text <query>"],
    "success": True,
    "notes": "",
}


def _write(tmp_path, *entries):
    path = tmp_path / "lessons.jsonl"
    path.write_text("\n".join(e if isinstance(e, str) else json.dumps(e) for e in entries) + "\n")
    return path


def test_valid_file_passes(tmp_path):
    assert validate_lessons.main([str(_write(tmp_path, GOOD))]) == 0


def test_invalid_json_fails(tmp_path):
    assert validate_lessons.main([str(_write(tmp_path, "{not json"))]) == 1


def test_action_logs_are_rejected(tmp_path):
    assert validate_lessons.check_entry({"kind": "action", "tool": "click_at"})


def test_leaked_email_is_rejected(tmp_path):
    leaked = {**GOOD, "notes": "send to ana@example.com"}
    assert any("sensitive" in p for p in validate_lessons.check_entry(leaked))


def test_schema_errors_are_reported():
    assert validate_lessons.check_entry({**GOOD, "action_sequence": []})


def test_no_files_is_ok(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert validate_lessons.main([]) == 0
