"""Automatic lesson drafts: turn the recent action log into a lesson the AI only reviews.

``suggest_lesson`` reads ``tony_actions.jsonl`` since the last saved lesson and builds
an ``action_sequence`` from the steps that worked (screenshots collapsed, look-ups
skipped, failures summarized in ``notes``). It saves NOTHING: the AI checks the
draft, makes it abstract/anonymous, then calls ``record_skill_lesson``.
Parameters in the log are already redacted, so typed text never appears.
"""

from __future__ import annotations

import json
from typing import Any

from tony_mcp import server as srv
from tony_mcp.memory import _read_jsonl

# Tools that only look things up: they do not belong in a lesson's step list.
LOOKUP_TOOLS = frozenset({
    "get_screen_info", "list_skill_lessons", "recall_lessons", "suggest_lesson", "record_skill_lesson",
})
VISION_TOOLS = frozenset({"take_screenshot", "crop_screenshot", "find_text", "get_active_window"})
MAX_ACTIONS = 200
SHOWN_PARAMS = frozenset({"x", "y", "button", "clicks", "monitor_index"})


def _since_last_lesson(actions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    for index in range(len(actions) - 1, -1, -1):
        if actions[index].get("tool") == "record_skill_lesson" and actions[index].get("success"):
            return actions[index + 1 :]
    return actions


def describe(action: dict[str, Any]) -> str:
    """One readable step, e.g. "press_key ['ctrl', 'l']" or "click_at (x=300, y=200)"."""
    tool = str(action.get("tool", "?"))
    params = {k: v for k, v in (action.get("params") or {}).items() if v is not None}
    if tool == "press_key" and "keys" in params:
        return f"press_key {params['keys']}"
    if tool in {"type_text", "paste_text"}:
        return f"{tool} <text>"
    if tool == "wait_seconds":
        return f"wait_seconds {params.get('seconds')}"
    if tool in {"click_text", "find_text"} and "text_query" in params:
        return f"{tool} {json.dumps(params['text_query'], ensure_ascii=False)}"
    if tool == "run_terminal_command":
        return f"run_terminal_command <{params.get('program', 'command')} ...>"
    shown = ", ".join(f"{k}={v}" for k, v in params.items() if k in SHOWN_PARAMS)
    return f"{tool} ({shown})" if shown else tool


def draft(actions: list[dict[str, Any]], task_summary: str = "") -> dict[str, Any]:
    """Build a lesson draft from actions (oldest first). Pure function, no I/O."""
    steps: list[str] = []
    failures: list[str] = []
    for action in _since_last_lesson(actions)[-MAX_ACTIONS:]:
        tool = action.get("tool")
        if tool in LOOKUP_TOOLS:
            continue
        if not action.get("success"):
            failures.append(describe(action))
            continue
        step = f"{tool} to check the screen" if tool in VISION_TOOLS - {"find_text"} else describe(action)
        if steps and steps[-1] == step:
            continue  # collapse repeats (several screenshots in a row = one check)
        steps.append(step)
    notes = f"Failed attempts skipped: {'; '.join(failures[:5])}." if failures else ""
    return {
        "task_summary": task_summary or "<describe the task in one abstract sentence>",
        "action_sequence": steps,
        "success": bool(steps),
        "notes": notes,
    }


@srv.mcp.tool()
def suggest_lesson(task_summary: str = "") -> dict[str, Any]:
    """Draft a lesson from what you did since the last saved lesson — review it, then save it.

    Returns {"draft": {...}} with the steps that worked (screenshots collapsed, failures in notes).
    Nothing is saved. Edit the draft so it is abstract and anonymous (no names, sites, file names),
    then call record_skill_lesson with it. Pass task_summary to fill that field.
    """

    def run() -> dict[str, Any]:
        lesson = draft(_read_jsonl(srv.STORE.actions_path), task_summary)
        if not lesson["action_sequence"]:
            return {"ok": False, "hint": "No successful actions since the last lesson.", "draft": lesson}
        return {"ok": True, "draft": lesson, "next": "Review, then call record_skill_lesson with it."}

    return srv._tracked("suggest_lesson", {"has_summary": bool(task_summary)}, run)
