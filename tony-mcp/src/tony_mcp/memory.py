"""Tony learning memory: local, privacy-first trajectory logs.

Two JSON Lines files live in the ``trajectories/`` folder (git-ignored):

* ``tony_actions.jsonl`` — written automatically after every tool call. Holds
  ONLY structured metadata: tool name, timestamp, success flag, a scrubbed
  error message and redacted parameters. The literal text sent to
  ``type_text`` is NEVER stored: it becomes ``<REDACTED_TEXT: length=N>``.
  Screenshots are never stored either.
* ``tony_lessons.jsonl`` — written when an agent calls ``record_skill_lesson``.
  An abstract summary of a finished task and the steps that worked, run
  through the same scrubber (e-mails, URLs, long numbers, tokens and home
  paths are masked) so the file is safe to review and share voluntarily.

Nothing here talks to the network. Sharing is a manual, opt-in Pull Request.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, field_validator

LOGGER = logging.getLogger("tony_mcp.memory")

SCHEMA_VERSION = 1
ACTIONS_FILE = "tony_actions.jsonl"
LESSONS_FILE = "tony_lessons.jsonl"
ENV_DIR = "TONY_MCP_TRAJECTORIES"

MAX_SUMMARY = 500
MAX_STEP = 300
MAX_STEPS = 100
MAX_NOTES = 2000
MAX_ERROR = 300

# Parameters whose literal value must never reach the disk.
SECRET_PARAMS = frozenset({"text", "password", "secret", "token"})

# Order matters: URLs and e-mails first, so their pieces are not half-masked later.
_SCRUBBERS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"https?://\S+"), "<URL>"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "<EMAIL>"),
    (re.compile(r"(?:/home|/Users)/[^/\s]+"), "~"),
    (re.compile(r"[A-Za-z]:\\Users\\[^\\\s]+", re.IGNORECASE), "~"),
    (re.compile(r"\b[A-Za-z0-9_\-]{32,}\b"), "<TOKEN>"),
    (re.compile(r"\b\d[\d .\-]{5,}\d\b"), "<NUMBER>"),
)


def scrub(text: str) -> str:
    """Return ``text`` with personal data masked (URLs, e-mails, home paths, tokens, long numbers)."""
    cleaned = text
    for pattern, replacement in _SCRUBBERS:
        cleaned = pattern.sub(replacement, cleaned)
    return cleaned


def redact_text(text: str) -> str:
    """Placeholder that keeps only the length of a typed string."""
    return f"<REDACTED_TEXT: length={len(text)}>"


def redact_params(params: dict[str, Any]) -> dict[str, Any]:
    """Return a NEW dict safe to log: secrets redacted, other strings scrubbed."""

    def _safe(key: str, value: Any) -> Any:
        if key in SECRET_PARAMS and isinstance(value, str):
            return redact_text(value)
        if isinstance(value, str):
            return scrub(value)[:MAX_STEP]
        if isinstance(value, (list, tuple)):
            return [_safe(key, item) for item in value]
        return value

    return {key: _safe(key, value) for key, value in params.items()}


# Words too common to tell tasks apart (Portuguese + English).
STOPWORDS = frozenset(
    "a o as os um uma de do da dos das e em no na nos nas para por com como que se "
    "the an of to in on for and or with how is it this that my".split()
)
SUMMARY_WEIGHT = 3  # a match in the task summary counts more than in notes/steps


def _fold(text: str) -> str:
    """Lowercase without accents: 'Câmera' -> 'camera'."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def keywords(text: str) -> set[str]:
    """Meaningful words of ``text`` (folded, no stopwords, 2+ letters)."""
    return {word for word in re.findall(r"[a-z0-9]{2,}", _fold(text)) if word not in STOPWORDS}


def score_lesson(query_words: set[str], lesson: dict[str, Any]) -> int:
    """Relevance of one lesson for the query (0 = unrelated)."""
    summary = keywords(str(lesson.get("task_summary", "")))
    extra = keywords(" ".join([str(lesson.get("notes", "")), *map(str, lesson.get("action_sequence", []))]))
    return SUMMARY_WEIGHT * len(query_words & summary) + len(query_words & (extra - summary))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _repo_root() -> Path | None:
    """The source checkout (folder with pyproject.toml), or None when installed elsewhere."""
    root = Path(__file__).resolve().parents[2]
    return root if (root / "pyproject.toml").is_file() else None


def default_seed_files() -> list[Path]:
    """Read-only shared knowledge searched by ``recall``: bundled examples + community lessons."""
    root = _repo_root()
    if root is None:
        return []
    return sorted([*root.glob("examples/*.jsonl"), *root.glob("community_lessons/*.jsonl")])


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    """Every JSON object in a .jsonl file (malformed lines are skipped and logged)."""
    if not path.is_file():
        return []
    entries: list[dict[str, Any]] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        if not raw.strip():
            continue
        try:
            entry = json.loads(raw)
        except json.JSONDecodeError:
            LOGGER.warning("skipping malformed line in %s", path.name)
            continue
        if isinstance(entry, dict):
            entries.append(entry)
    return entries


def default_trajectories_dir() -> Path:
    """Where logs go: $TONY_MCP_TRAJECTORIES, else <repo>/trajectories, else ~/.tony-mcp/trajectories."""
    override = os.environ.get(ENV_DIR)
    if override:
        return Path(override).expanduser()
    repo_root = _repo_root()
    if repo_root is not None:
        return repo_root / "trajectories"
    return Path.home() / ".tony-mcp" / "trajectories"


class ActionRecord(BaseModel):
    """One automatic log line. Metadata only."""

    schema_version: int = SCHEMA_VERSION
    kind: str = "action"
    timestamp: str = Field(default_factory=_now)
    tool: str
    success: bool
    params: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None
    duration_ms: int | None = None


class SkillLesson(BaseModel):
    """A reviewed, anonymized summary of a finished task (what worked, in order)."""

    schema_version: int = SCHEMA_VERSION
    kind: str = "lesson"
    timestamp: str = Field(default_factory=_now)
    task_summary: str = Field(min_length=3, max_length=MAX_SUMMARY)
    action_sequence: list[str] = Field(min_length=1, max_length=MAX_STEPS)
    success: bool
    notes: str = Field(default="", max_length=MAX_NOTES)

    @field_validator("task_summary", "notes")
    @classmethod
    def _scrub_text(cls, value: str) -> str:
        return scrub(value.strip())

    @field_validator("action_sequence")
    @classmethod
    def _scrub_steps(cls, steps: list[str]) -> list[str]:
        cleaned = [scrub(step.strip())[:MAX_STEP] for step in steps if step.strip()]
        if not cleaned:
            raise ValueError("action_sequence needs at least one non-empty step")
        return cleaned


class TrajectoryStore:
    """Append-only, thread-safe JSONL writer confined to one local folder.

    ``seed_files`` are read-only lesson files also searched by ``recall`` (examples and
    community lessons). Default: the repo's ones when ``directory`` is not given, else none.
    """

    def __init__(self, directory: Path | None = None, seed_files: list[Path] | None = None) -> None:
        self.directory = (directory or default_trajectories_dir()).resolve()
        if seed_files is None:
            seed_files = default_seed_files() if directory is None else []
        self.seed_files = tuple(seed_files)
        self._lock = threading.Lock()

    @property
    def actions_path(self) -> Path:
        return self.directory / ACTIONS_FILE

    @property
    def lessons_path(self) -> Path:
        return self.directory / LESSONS_FILE

    def _append(self, path: Path, record: BaseModel) -> None:
        line = json.dumps(record.model_dump(), ensure_ascii=False)
        with self._lock:
            self.directory.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")

    def log_action(
        self,
        tool: str,
        params: dict[str, Any],
        success: bool,
        error: str | None = None,
        duration_ms: int | None = None,
    ) -> ActionRecord:
        """Record one tool call. Never raises: a logging failure must not break the action."""
        record = ActionRecord(
            tool=tool,
            success=success,
            params=redact_params(params),
            error=scrub(error)[:MAX_ERROR] if error else None,
            duration_ms=duration_ms,
        )
        try:
            self._append(self.actions_path, record)
        except OSError as exc:
            LOGGER.warning("could not write action log %s: %s", self.actions_path, exc)
        return record

    def record_lesson(
        self, task_summary: str, action_sequence: list[str], success: bool, notes: str = ""
    ) -> SkillLesson:
        """Validate, scrub and append a lesson. Raises ValueError/OSError on bad input or disk errors."""
        lesson = SkillLesson(
            task_summary=task_summary,
            action_sequence=action_sequence,
            success=success,
            notes=notes,
        )
        self._append(self.lessons_path, lesson)
        return lesson

    def read_lessons(self, limit: int = 20) -> list[dict[str, Any]]:
        """Return the last ``limit`` lessons (skips malformed lines)."""
        if limit <= 0:
            return []
        return _read_jsonl(self.lessons_path)[-limit:]

    def _all_lessons(self) -> list[dict[str, Any]]:
        """Shared seed lessons first, then this user's own (so own lessons win score ties)."""
        tagged: list[dict[str, Any]] = []
        for path in self.seed_files:
            tagged.extend({**entry, "source": path.name} for entry in _read_jsonl(path))
        tagged.extend({**entry, "source": "local"} for entry in _read_jsonl(self.lessons_path))
        return [entry for entry in tagged if entry.get("kind", "lesson") == "lesson"]

    def recall(self, query: str, limit: int = 5, include_failures: bool = False) -> list[dict[str, Any]]:
        """Lessons most similar to ``query`` (keyword match), best first, newest wins ties.

        Searches the user's own lessons plus the read-only seed files (examples, community).
        Only successful lessons unless ``include_failures`` (failures teach what NOT to do).
        Each result gets ``score`` and ``source``; unrelated lessons (score 0) are left out.
        """
        query_words = keywords(query)
        if not query_words or limit <= 0:
            return []
        scored = [
            (score_lesson(query_words, lesson), index, lesson)
            for index, lesson in enumerate(self._all_lessons())
            if include_failures or lesson.get("success") is True
        ]
        ranked = sorted((item for item in scored if item[0] > 0), key=lambda item: (-item[0], -item[1]))
        return [{**lesson, "score": score} for score, _index, lesson in ranked[:limit]]
