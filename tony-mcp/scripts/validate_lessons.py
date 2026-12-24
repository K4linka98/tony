"""Validate community lesson files before they are merged (used by CI).

Checks every ``community_lessons/``, ``examples/`` and ``trajectories/`` ``*.jsonl`` file:

1. each non-empty line is a JSON object;
2. it is a lesson (``kind == "lesson"``) that matches the ``SkillLesson`` schema —
   automatic action logs (``kind == "action"``) must never be shared;
3. no sensitive data leaked: running the privacy scrubber over the text must
   change nothing (an e-mail, URL, long number, token or home path would).

Exit code 0 = all good, 1 = at least one problem (each one is printed).
Usage: python scripts/validate_lessons.py [files...]   (default: both folders)
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from pydantic import ValidationError

from tony_mcp.memory import SkillLesson, scrub

DEFAULT_GLOBS = ("community_lessons/*.jsonl", "examples/*.jsonl", "trajectories/*.jsonl")
TEXT_FIELDS = ("task_summary", "notes")


def check_entry(data: object) -> list[str]:
    """Return the problems found in one parsed line (empty list = valid)."""
    if not isinstance(data, dict):
        return ["entry must be a JSON object"]
    if data.get("kind") != "lesson":
        return [f"kind must be 'lesson' (got {data.get('kind')!r}); never share tony_actions.jsonl"]
    try:
        SkillLesson.model_validate(data)
    except ValidationError as exc:
        return [f"schema: {err['loc']} {err['msg']}" for err in exc.errors()]
    texts = [str(data.get(field, "")) for field in TEXT_FIELDS] + list(data["action_sequence"])
    leaks = [text for text in texts if scrub(text) != text]
    return [f"possible sensitive data: {text[:80]!r}" for text in leaks]


def check_file(path: Path) -> list[str]:
    problems: list[str] = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            data = json.loads(line)
        except json.JSONDecodeError as exc:
            problems.append(f"{path}:{number}: invalid JSON - {exc}")
            continue
        problems.extend(f"{path}:{number}: {problem}" for problem in check_entry(data))
    return problems


def main(argv: list[str]) -> int:
    files = [Path(arg) for arg in argv] or sorted(
        path for pattern in DEFAULT_GLOBS for path in Path(".").glob(pattern)
    )
    if not files:
        print("No lesson files to validate.")
        return 0
    problems = [problem for path in files for problem in check_file(path)]
    for problem in problems:
        print(f"ERROR {problem}")
    print(f"Checked {len(files)} file(s): {'FAILED' if problems else 'all valid'}.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
